#!/usr/bin/env python3
"""Narrative drafting support for an agent working in-session. No model calls.

The agent writes the three draft files directly (rules in scripts/summarise.md);
this script lists the work and records what the drafts were built from.

  worklist  For each topic whose accepted papers changed since the last draft
            (or every topic with --force), print the draft files to write and
            the accepted papers' review files to read.
  sync      Check the draft files and record which papers they cover in
            narrative/drafts/metadata.json. Refuses drafts older than any
            accepted review. Exits 1 on problems.
  status    Whether each topic's drafts are current, stale or missing.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any, Dict, List

from common import (
    atomic_write_json,
    get_topic_dir,
    iter_topic_dirs,
    load_json,
    load_papers,
    load_review_record,
    load_site_config,
    load_topic,
    now_iso,
    rel,
    review_path,
)

INSTRUCTIONS = Path(__file__).resolve().parent / "summarise.md"
SECTIONS = {
    "history": "history.md",
    "known_results": "known-results.md",
    "current_questions": "current-questions.md",
}


def drafts_dir(topic_dir: Path) -> Path:
    return topic_dir / "narrative" / "drafts"


def metadata_path(topic_dir: Path) -> Path:
    return drafts_dir(topic_dir) / "metadata.json"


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
                "review_file": review_path(topic_dir, paper),
                "summary": human or review.get("summary", ""),
                "review_source": "human" if human else "auto",
                "auto_summary": review.get("summary", ""),
                "auto_review": review.get("review", ""),
                "fields": review.get("fields", {}),
                "filters": review.get("filters", []),
            }
        )
    records.sort(key=lambda item: (str(item.get("year") or ""), str(item.get("title") or "")))
    return records[-limit:]


def source_signature(records: List[Dict[str, Any]]) -> Dict[str, Any]:
    hashable = [{k: v for k, v in item.items() if k != "review_file"} for item in records]
    return {
        "source_keys": [str(item.get("key")) for item in records],
        "source_hash": hashlib.sha1(json.dumps(hashable, sort_keys=True, ensure_ascii=False, default=str).encode("utf-8")).hexdigest()[:16],
    }


def topic_state(topic_dir: Path, site_cfg: Dict[str, Any]) -> Dict[str, Any]:
    limit = int(site_cfg["narrative"].get("max_papers", 30))
    records = accepted_records(topic_dir, limit)
    signature = source_signature(records)
    paths = {section: drafts_dir(topic_dir) / name for section, name in SECTIONS.items()}
    missing = [section for section, path in paths.items() if not path.exists()]
    metadata = load_metadata(topic_dir)
    if not records:
        state = "no_papers"
    elif missing:
        state = "missing"
    elif all(metadata.get(key) == value for key, value in signature.items()):
        state = "current"
    else:
        state = "stale"
    return {"records": records, "signature": signature, "paths": paths, "missing": missing, "state": state}


# ---------------------------------------------------------------- commands


def worklist_topic(topic_dir: Path, site_cfg: Dict[str, Any], force: bool) -> bool:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    info = topic_state(topic_dir, site_cfg)
    records = info["records"]
    if info["state"] == "no_papers":
        print(f"== {topic_id}: no accepted papers, nothing to draft")
        return False
    if info["state"] == "current" and not force:
        print(f"== {topic_id}: narrative drafts are current ({len(records)} papers)")
        return False

    print(f"== {topic_id}: draft narrative ({info['state']}) from {len(records)} accepted papers")
    print(f"Topic: {topic.get('title')}")
    if topic.get("description"):
        print(f"  {str(topic['description']).strip()}")
    guidance = topic_dir / "guidance.md"
    if guidance.exists():
        print(f"Guidance: {rel(guidance)}")
    subquestions = topic.get("subquestions") or []
    if subquestions:
        print("Subquestions:")
        for question in subquestions:
            print(f"  - {question}")
    print("Write:")
    for section, path in info["paths"].items():
        print(f"  {section:18} {rel(path)}")
    print("Accepted papers (read each review file; human notes take precedence):")
    for i, item in enumerate(records, 1):
        venue = item.get("venue") or "venue not reported"
        mark = "  [human notes]" if item["review_source"] == "human" else ""
        print(f"  {i}. {item.get('year') or 'n.d.'}  {item.get('title')} ({venue}){mark}")
        print(f"     {rel(item['review_file'])}")
    print(f"then: python3 scripts/summarise.py sync --topic {topic_id} --model <your model id>")
    print()
    return True


def sync_topic(topic_dir: Path, site_cfg: Dict[str, Any], model: str) -> bool:
    """Record the drafts' sources. Returns True if there was a problem."""
    topic_id = str(load_topic(topic_dir)["id"])
    info = topic_state(topic_dir, site_cfg)
    records = info["records"]
    if info["state"] == "no_papers":
        print(f"== {topic_id}: no accepted papers")
        return False
    if info["state"] == "current":
        print(f"== {topic_id}: narrative drafts are current")
        return False
    if len(info["missing"]) == len(SECTIONS) and not drafts_dir(topic_dir).exists():
        print(f"== {topic_id}: no drafts written yet ({info['state']})")
        return False

    problems = [f"missing {rel(info['paths'][s])}" for s in info["missing"]]
    for section, path in info["paths"].items():
        if path.exists() and not path.read_text(encoding="utf-8").strip():
            problems.append(f"empty {rel(path)}")
    if not problems:
        oldest_draft = min(path.stat().st_mtime for path in info["paths"].values())
        newer = [item for item in records if item["review_file"].exists() and item["review_file"].stat().st_mtime > oldest_draft]
        for item in newer:
            problems.append(f"{rel(item['review_file'])} changed after the drafts were written")
    if problems:
        print(f"== {topic_id}: drafts not recorded")
        for problem in problems:
            print(f"  - {problem}")
        return True

    atomic_write_json(
        metadata_path(topic_dir),
        {
            "generated_at": now_iso(),
            **info["signature"],
            "paper_count": len(records),
            "model": model,
        },
    )
    print(f"== {topic_id}: recorded drafts from {len(records)} papers")
    return False


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Narrative drafting support for an in-session agent (no model calls).")
    parser.add_argument("command", choices=["worklist", "sync", "status"])
    parser.add_argument("--topic", help="Only this topic id")
    parser.add_argument("--force", action="store_true", help="worklist: list topics even if their drafts are current")
    parser.add_argument("--model", help="sync: your model id, recorded in metadata.json (required)")
    args = parser.parse_args(argv)

    site_cfg = load_site_config()
    topic_dirs = [get_topic_dir(args.topic)] if args.topic else iter_topic_dirs()
    errors = 0
    listed = False
    for topic_dir in topic_dirs:
        if args.command == "worklist":
            listed |= worklist_topic(topic_dir, site_cfg, args.force)
        elif args.command == "sync":
            if not args.model:
                parser.error("sync needs --model")
            errors += int(sync_topic(topic_dir, site_cfg, args.model))
        else:
            info = topic_state(topic_dir, site_cfg)
            print(f"== {load_topic(topic_dir)['id']}: {info['state']} ({len(info['records'])} accepted papers)")
    if listed:
        print(f"Instructions: {rel(INSTRUCTIONS)}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
