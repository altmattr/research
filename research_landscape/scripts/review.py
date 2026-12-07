#!/usr/bin/env python3
"""Review queued papers with the opencode reviewer agent."""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from common import (
    atomic_write_text,
    build_filters,
    dequeue,
    enqueue,
    ensure_dir,
    extract_json_object,
    find_paper,
    get_topic_dir,
    head_tail_text,
    iter_topic_dirs,
    load_global_config,
    load_papers,
    load_queue,
    load_site_config,
    load_topic,
    now_iso,
    paper_id,
    paper_label,
    review_path,
    save_paper,
    save_queue,
    stable_id,
    write_log,
    write_review_record,
)
import llm
from screen import screen_as_review, screen_paper
from todo import add_task, resolve_matching



def _text_path(topic_dir: Path, paper: Dict[str, Any]) -> Path:
    value = str(paper.get("text_path") or "")
    if value:
        path = Path(value)
        return path if path.is_absolute() else topic_dir / path
    return topic_dir / "cache" / f"{stable_id(paper.get('key', ''), length=16)}.txt"


def _strip_html(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</p>", "\n\n", raw)
    text = re.sub(r"(?s)<[^>]+>", " ", raw)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def fetch_source_text(topic_dir: Path, paper: Dict[str, Any], timeout: int = 30) -> Tuple[str, Optional[Path], str]:
    """Try to obtain readable full text for a paper."""
    text_path = _text_path(topic_dir, paper)
    if text_path.exists() and text_path.stat().st_size > 200:
        return text_path.read_text(encoding="utf-8", errors="replace"), text_path, "cached"

    import requests

    headers = {"User-Agent": "research-landscape-generator/1.0"}
    candidates = [str(paper.get("pdf_url") or ""), str(paper.get("url") or "")]
    cache_dir = ensure_dir(topic_dir / "cache")
    for candidate in [value for value in candidates if value]:
        try:
            response = requests.get(candidate, headers=headers, timeout=timeout, allow_redirects=True)
            response.raise_for_status()
        except Exception:
            continue
        content_type = response.headers.get("content-type", "").lower()
        is_pdf = "pdf" in content_type or candidate.lower().endswith(".pdf")
        if is_pdf:
            pdf_path = cache_dir / f"{stable_id(paper.get('key', ''), length=16)}.pdf"
            pdf_path.write_bytes(response.content)
            pdftotext = shutil.which("pdftotext")
            if pdftotext:
                result = subprocess.run(
                    [pdftotext, str(pdf_path), str(text_path)],
                    capture_output=True,
                    text=True,
                )
                if result.returncode == 0 and text_path.exists():
                    text = text_path.read_text(encoding="utf-8", errors="replace")
                    if len(text.strip()) > 200:
                        return text, text_path, "pdf"
        else:
            text = _strip_html(response.text)
            if len(text) > 1500:
                atomic_write_text(text_path, text)
                return text, text_path, "html"
    return "", None, "missing"


def build_payload(topic: Dict[str, Any], global_cfg: Dict[str, Any], paper: Dict[str, Any], text: str, max_chars: int) -> Dict[str, Any]:
    topic_name = str(topic.get("title") or topic.get("id"))
    filters = build_filters(topic, global_cfg)
    fields = [
        {
            "id": str(item.get("id")),
            "label": str(item.get("label") or item.get("id")),
            "instruction": str(item.get("instruction") or ""),
        }
        for item in global_cfg.get("fields", []) or []
    ]
    truncated = head_tail_text(text, max_chars)
    return {
        "topic": {
            "id": topic.get("id"),
            "title": topic_name,
            "description": topic.get("description", ""),
        },
        "filters": filters,
        "fields": fields,
        "paper": {
            "title": paper.get("title"),
            "authors": paper.get("authors"),
            "year": paper.get("year"),
            "venue": paper.get("venue"),
            "doi": paper.get("doi"),
            "url": paper.get("url"),
            "text": truncated,
            "text_truncated": len(text) > max_chars,
        },
    }


def validate_review(raw: Dict[str, Any], filters: List[Dict[str, str]], fields: List[Dict[str, str]]) -> Dict[str, Any]:
    answers = {str(item.get("id")): item for item in raw.get("filters", []) or [] if isinstance(item, dict)}
    normalized_filters: List[Dict[str, str]] = []
    for item in filters:
        answer = answers.get(item["id"], {})
        value = str(answer.get("answer", "uncertain")).lower()
        if value not in {"yes", "no", "uncertain"}:
            value = "uncertain"
        normalized_filters.append(
            {
                "id": item["id"],
                "question": item["question"],
                "answer": value,
                "rationale": str(answer.get("rationale") or "").strip(),
            }
        )
    extracted = raw.get("fields") if isinstance(raw.get("fields"), dict) else {}
    normalized_fields = {}
    for item in fields:
        value = extracted.get(item["id"], "")
        if isinstance(value, (dict, list)):
            value = json.dumps(value, ensure_ascii=False)
        normalized_fields[item["id"]] = "" if value is None else str(value)
    if any(item["answer"] == "no" for item in normalized_filters):
        decision = "desk_rejected"
    else:
        decision = "accepted_for_human_review"
    confidence = str(raw.get("confidence") or "low").lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "low"
    return {
        "stage": "full_text",
        "decision": decision,
        "model_decision": raw.get("decision", ""),
        "confidence": confidence,
        "filters": normalized_filters,
        "failed_filters": [item["id"] for item in normalized_filters if item["answer"] == "no"],
        "uncertain_filters": [item["id"] for item in normalized_filters if item["answer"] == "uncertain"],
        "fields": normalized_fields,
        "summary": str(raw.get("summary") or "").strip(),
        "reviewed_at": now_iso(),
    }


def write_review_card(topic_dir: Path, paper: Dict[str, Any], review: Dict[str, Any], model: str = "") -> Path:
    return write_review_record(topic_dir, paper, review, model=model)


def review_topic(topic_dir: Path, site_cfg: Dict[str, Any], global_cfg: Dict[str, Any], args: argparse.Namespace) -> Dict[str, int]:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    papers = load_papers(topic_dir)
    queue = load_queue(topic_dir)
    by_id = {paper_id(paper): paper for paper in papers}
    max_papers = args.limit or int(site_cfg["review"].get("max_papers_per_run", 10))
    delay = float(site_cfg["review"].get("delay_seconds", 1))
    max_chars = int(site_cfg["review"].get("max_text_chars", 30000))
    timeout = int(site_cfg["review"].get("timeout_seconds", 600))
    profiles = llm.load_profiles()
    review_profile = llm.resolve_profile(site_cfg["review"], profiles, role="review")
    llm.validate_profile(review_profile)
    agent = str(review_profile.get("agent") or "review")
    model = str(review_profile.get("model") or "")
    screen_cfg = site_cfg["review"].get("abstract_screen") or {}
    screen_enabled = bool(screen_cfg.get("enabled", True))
    screen_profile = llm.resolve_profile(screen_cfg, profiles, fallback=review_profile, role="screen")
    if screen_enabled:
        llm.validate_profile(screen_profile)
    screen_agent = str(screen_profile.get("agent") or "screen")
    screen_model = str(screen_profile.get("model") or "")
    min_abstract_chars = int(screen_cfg.get("min_abstract_chars", 200))
    max_abstract_chars = int(screen_cfg.get("max_abstract_chars", 5000))
    counts = {
        "reviewed": 0,
        "accepted": 0,
        "rejected": 0,
        "skipped": 0,
        "failed": 0,
        "abstract_screened": 0,
        "abstract_rejected": 0,
    }

    for paper in papers:
        if review_path(topic_dir, paper).exists():
            key = str(paper.get("key") or "")
            resolve_matching(paper=key, kind="review_failed")
            resolve_matching(paper=key, kind="missing_source")

    candidates: List[Tuple[Dict[str, Any], Optional[Dict[str, Any]]]] = []
    if args.paper:
        paper = find_paper(papers, args.paper)
        if paper and (args.force or not review_path(topic_dir, paper).exists()):
            candidates.append((paper, next((item for item in queue if item.get("paper_id") == paper_id(paper)), None)))
    elif args.force:
        candidates = [(paper, next((item for item in queue if item.get("paper_id") == paper_id(paper)), None)) for paper in papers]
    else:
        for entry in queue:
            paper = by_id.get(str(entry.get("paper_id") or ""))
            if paper:
                candidates.append((paper, entry))
    candidates = candidates[:max_papers]

    for paper, entry in candidates:
        key = str(paper.get("key") or "")
        screen = None
        if screen_enabled:
            screen, screened = screen_paper(
                topic_dir,
                topic,
                global_cfg,
                paper,
                agent=screen_agent,
                model=screen_model,
                profile=screen_profile,
                timeout=timeout,
                force=args.force,
                dry_run=args.dry_run,
                min_abstract_chars=min_abstract_chars,
                max_abstract_chars=max_abstract_chars,
            )
            if screened:
                counts["abstract_screened"] += 1
            if screen and screen.get("decision") == "desk_rejected":
                review = screen_as_review(screen)
                review["model"] = str(screen.get("model") or screen_model or "unknown")
                review["agent_profile"] = str(screen.get("profile") or screen_profile.get("name") or "")
                paper["source_state"] = "abstract"
                paper["updated_at"] = now_iso()
                if not args.dry_run:
                    save_paper(topic_dir, paper)
                    write_review_card(topic_dir, paper, review, model=review["model"])
                    dequeue(queue, paper)
                    save_queue(topic_dir, queue)
                    resolve_matching(paper=key)
                counts["reviewed"] += 1
                counts["rejected"] += 1
                counts["abstract_rejected"] += 1
                write_log("review", f"{key} in {topic_id}: desk_rejected at abstract screen")
                if delay:
                    time.sleep(delay)
                continue

        text, text_path, source_state = fetch_source_text(
            topic_dir,
            paper,
            timeout=int(site_cfg["discovery"].get("timeout_seconds", 30)),
        )
        if not text:
            paper["source_state"] = "missing"
            paper["updated_at"] = now_iso()
            if not args.dry_run:
                save_paper(topic_dir, paper)
                failed_entry = enqueue(queue, paper, action="fetch_source", reason="needs_source")
                failed_entry["attempts"] = int(failed_entry.get("attempts") or 0) + 1
                save_queue(topic_dir, queue)
            counts["skipped"] += 1
            add_task(
                "missing_source",
                f"Could not obtain full text for {paper_label(paper)}",
                topic=topic_id,
                paper=key,
                action="Add a PDF URL or manual full text, then run review again.",
            )
            write_log("review", f"missing source for {key} in {topic_id}")
            continue

        if text_path:
            paper["text_path"] = str(text_path.relative_to(topic_dir))
        paper["source_state"] = source_state
        paper["updated_at"] = now_iso()
        payload = build_payload(topic, global_cfg, paper, text, max_chars)
        filters = payload["filters"]
        fields = payload["fields"]
        if args.dry_run:
            print(f"[dry-run] would review {key} ({len(text)} chars, source={source_state})")
            counts["reviewed"] += 1
            continue
        try:
            output = llm.run_agent("review", agent, payload, timeout=timeout, model=model, profile=review_profile, guidance_text=topic.get("specific_guidance", ""))
            raw = extract_json_object(output)
            review = validate_review(raw, filters, fields)
        except Exception as exc:  # noqa: BLE001 - external process boundary
            paper["updated_at"] = now_iso()
            if not args.dry_run:
                save_paper(topic_dir, paper)
                failed_entry = enqueue(
                    queue,
                    paper,
                    action="review",
                    reason="error",
                    error=str(exc)[:1000],
                )
                failed_entry["attempts"] = int(failed_entry.get("attempts") or 0) + 1
                save_queue(topic_dir, queue)
            counts["failed"] += 1
            add_task(
                "review_failed",
                f"Review failed for {paper_label(paper)}: {str(exc)[:300]}",
                topic=topic_id,
                paper=key,
                action="Run review again, or review the paper manually.",
            )
            write_log("review", f"review failed for {key} in {topic_id}: {str(exc)[:1000]}")
            continue

        review["model"] = model or "unknown"
        review["agent_profile"] = review_profile.get("name") or ""
        paper["updated_at"] = now_iso()
        if not args.dry_run:
            save_paper(topic_dir, paper)
            write_review_card(topic_dir, paper, review, model=model)
            dequeue(queue, paper)
            save_queue(topic_dir, queue)
            resolve_matching(paper=key)
        counts["reviewed"] += 1
        if review["decision"] == "accepted_for_human_review":
            counts["accepted"] += 1
        else:
            counts["rejected"] += 1
        if review.get("uncertain_filters"):
            add_task(
                "review_uncertain",
                f"Review is uncertain for {paper_label(paper)}",
                topic=topic_id,
                paper=key,
                action="Check these filters: " + ", ".join(review["uncertain_filters"]),
            )
        if review.get("confidence") == "low":
            add_task(
                "review_uncertain",
                f"Low-confidence review for {paper_label(paper)}",
                topic=topic_id,
                paper=key,
                action="Check the extracted fields and filter answers.",
            )
        write_log(
            "review",
            f"{key} in {topic_id}: {review['decision']} ({review['confidence']})",
        )
        if delay:
            time.sleep(delay)

    if not args.dry_run:
        save_queue(topic_dir, queue)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Review queued papers.")
    parser.add_argument("--topic", help="Only review this topic id")
    parser.add_argument("--paper", help="Only review this paper key or paper id")
    parser.add_argument("--limit", type=int, help="Maximum papers to review per topic")
    parser.add_argument("--force", action="store_true", help="Re-review already reviewed papers")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    site_cfg = load_site_config()
    global_cfg = load_global_config()
    if not shutil.which("opencode"):
        add_task(
            "model",
            "The opencode executable is not available on PATH",
            action="Install opencode or fix PATH before running review.",
        )
        print("opencode not found", file=sys.stderr)
        return 2

    topic_dirs = [get_topic_dir(args.topic)] if args.topic else iter_topic_dirs()
    if not topic_dirs:
        print("No topics found", file=sys.stderr)
        return 1
    totals = {
        "reviewed": 0,
        "accepted": 0,
        "rejected": 0,
        "skipped": 0,
        "failed": 0,
        "abstract_screened": 0,
        "abstract_rejected": 0,
    }
    for topic_dir in topic_dirs:
        try:
            counts = review_topic(topic_dir, site_cfg, global_cfg, args)
        except llm.AgentConfigError as exc:
            add_task(
                "model",
                str(exc),
                action="Check config/agents.yaml, config/site.yaml, and .env credentials.",
            )
            print(str(exc), file=sys.stderr)
            return 2
        for key, value in counts.items():
            totals[key] += value
        print(
            f"{topic_dir.name}: reviewed={counts['reviewed']} accepted={counts['accepted']} "
            f"rejected={counts['rejected']} abstract_rejected={counts['abstract_rejected']} "
            f"skipped={counts['skipped']} failed={counts['failed']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
