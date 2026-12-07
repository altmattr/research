#!/usr/bin/env python3
"""Draft research landscape narrative sections from accepted papers."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path
from typing import Any, Dict, List

from common import (
    atomic_write_json,
    atomic_write_text,
    ensure_dir,
    extract_json_object,
    get_topic_dir,
    iter_topic_dirs,
    load_json,
    load_papers,
    load_review_record,
    load_site_config,
    load_topic,
    load_yaml,
    now_iso,
    paper_label,
    stable_id,
    write_log,
)
import llm
from todo import add_task

SECTIONS = {
    "history": "history.md",
    "known_results": "known-results.md",
    "current_questions": "current-questions.md",
}
SECTION_LABELS = {
    "history": "history",
    "known_results": "known results",
    "current_questions": "current questions",
}


def metadata_path(topic_dir: Path) -> Path:
    return topic_dir / "narrative" / "drafts" / "metadata.json"


def load_metadata(topic_dir: Path) -> Dict[str, Any]:
    data = load_json(metadata_path(topic_dir), {})
    return data if isinstance(data, dict) else {}


def accepted_records(topic_dir: Path, limit: int) -> List[Dict[str, Any]]:
    records = []
    for paper in load_papers(topic_dir):
        review = load_review_record(topic_dir, paper)
        if not review or review.get("decision") != "accepted_for_human_review":
            continue
        human = str(review.get("human") or "").strip()
        records.append(
            {
                "key": paper.get("key"),
                "title": paper.get("title"),
                "authors": paper.get("authors"),
                "year": paper.get("year"),
                "venue": paper.get("venue"),
                "doi": paper.get("doi"),
                "summary": human or review.get("summary", ""),
                "review_source": "human" if human else "auto",
                "auto_summary": review.get("summary", ""),
                "fields": review.get("fields", {}),
                "filters": review.get("filters", []),
            }
        )
    records.sort(key=lambda item: (str(item.get("year") or ""), str(item.get("title") or "")))
    return records[-limit:]


def has_human_input(topic_dir: Path, section: str) -> bool:
    annotations = load_yaml(topic_dir / "narrative" / "annotations.yaml", {}) or {}
    if not isinstance(annotations, dict):
        return False
    entry = annotations.get(section) or {}
    if isinstance(entry, dict) and (entry.get("override") or entry.get("commentary")):
        return True
    curated = topic_dir / "narrative" / SECTIONS.get(section, "")
    return bool(curated.exists() and curated.read_text(encoding="utf-8").strip())


def build_payload(topic: Dict[str, Any], records: List[Dict[str, Any]]) -> Dict[str, Any]:
    return {
        "topic": {
            "id": topic.get("id"),
            "title": topic.get("title"),
            "description": topic.get("description", ""),
        },
        "specific_guidance": topic.get("specific_guidance", []),
        "subquestions": topic.get("subquestions", []),
        "papers": records,
    }


def validate_draft(raw: Dict[str, Any]) -> Dict[str, str]:
    out = {}
    for section in SECTIONS:
        value = raw.get(section, "")
        out[section] = str(value).strip()
    return out


def write_drafts(topic_dir: Path, drafts: Dict[str, str], records: List[Dict[str, Any]]) -> None:
    draft_dir = ensure_dir(topic_dir / "narrative" / "drafts")
    for section, filename in SECTIONS.items():
        text = drafts.get(section, "")
        atomic_write_text(draft_dir / filename, text + "\n")


def summarise_topic(topic_dir: Path, site_cfg: Dict[str, Any], args: argparse.Namespace) -> Dict[str, Any]:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    limit = int(site_cfg["narrative"].get("max_papers", 30))
    records = accepted_records(topic_dir, limit)
    if not records:
        print(f"{topic_id}: no accepted papers, skipping narrative drafts")
        return {"topic": topic_id, "drafted": False, "reason": "no accepted papers"}

    source_keys = [str(item.get("key")) for item in records]
    source_hash = stable_id(json.dumps(records, sort_keys=True, ensure_ascii=False), length=16)
    metadata = load_metadata(topic_dir)
    if (
        not args.force
        and metadata.get("source_keys") == source_keys
        and metadata.get("source_hash") == source_hash
    ):
        missing = [
            section
            for section, filename in SECTIONS.items()
            if not (topic_dir / "narrative" / "drafts" / filename).exists()
        ]
        if not missing:
            print(f"{topic_id}: narrative drafts are current")
            return {"topic": topic_id, "drafted": False, "reason": "current"}

    payload = build_payload(topic, records)
    if args.dry_run:
        print(f"[dry-run] would draft narrative for {topic_id} from {len(records)} papers")
        return {"topic": topic_id, "drafted": False, "reason": "dry-run"}

    try:
        profiles = llm.load_profiles()
        profile = llm.resolve_profile(site_cfg["narrative"], profiles, role="narrative")
        llm.validate_profile(profile)
        agent = str(profile.get("agent") or "summarise")
        model = str(profile.get("model") or "")
        output = llm.run_agent("summarise", agent, payload, timeout=args.timeout, model=model, profile=profile, guidance_text=topic.get("specific_guidance", ""))
        raw = extract_json_object(output)
        drafts = validate_draft(raw)
    except Exception as exc:  # noqa: BLE001 - external process boundary
        add_task(
            "summarise_failed",
            f"Narrative drafting failed for {topic_id}: {exc}",
            topic=topic_id,
            action="Run summarise again, or write the narrative sections manually.",
        )
        write_log("summarise", f"draft failed for {topic_id}: {exc}")
        print(f"{topic_id}: draft failed: {exc}", file=sys.stderr)
        return {"topic": topic_id, "drafted": False, "reason": str(exc)}

    write_drafts(topic_dir, drafts, records)
    atomic_write_json(
        metadata_path(topic_dir),
        {
            "generated_at": now_iso(),
            "source_keys": source_keys,
            "source_hash": source_hash,
            "paper_count": len(records),
            "agent": agent,
            "model": model,
            "agent_profile": profile.get("name") or "",
        },
    )
    for section in SECTIONS:
        if drafts.get(section) and not has_human_input(topic_dir, section):
            add_task(
                "draft_review",
                f"AI draft for {SECTION_LABELS[section]} needs human commentary in {topic_id}",
                topic=topic_id,
                action=f"Review narrative/drafts/{SECTIONS[section]} and add commentary or an override to narrative/annotations.yaml.",
            )
    write_log("summarise", f"drafted narrative for {topic_id} from {len(records)} papers")
    print(f"{topic_id}: drafted narrative from {len(records)} papers")
    return {"topic": topic_id, "drafted": True, "papers": len(records)}


def main() -> int:
    parser = argparse.ArgumentParser(description="Draft narrative sections from accepted papers.")
    parser.add_argument("--topic", help="Only summarise this topic id")
    parser.add_argument("--force", action="store_true", help="Draft even if accepted papers are unchanged")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()

    if not shutil.which("opencode"):
        add_task(
            "model",
            "The opencode executable is not available on PATH",
            action="Install opencode or fix PATH before running summarise.",
        )
        print("opencode not found", file=sys.stderr)
        return 2

    site_cfg = load_site_config()
    topic_dirs = [get_topic_dir(args.topic)] if args.topic else iter_topic_dirs()
    for topic_dir in topic_dirs:
        summarise_topic(topic_dir, site_cfg, args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
