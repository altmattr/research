#!/usr/bin/env python3
"""Migrate the legacy monolithic queue into paper, review, and queue records."""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Dict, List

from common import (
    canonical_key,
    enqueue,
    get_topic_dir,
    iter_topic_dirs,
    load_queue,
    now_iso,
    paper_id,
    parse_review_document,
    review_path,
    save_paper,
    save_queue,
    save_screen_cache,
    write_review_record,
)

LEGACY_FIELDS = {
    "status",
    "review",
    "review_file",
    "review_stage",
    "human",
    "abstract_screen",
}


def legacy_review_human(topic_dir: Path, record: Dict[str, Any]) -> str:
    value = str(record.get("review_file") or "")
    if not value:
        return ""
    path = Path(value)
    if not path.is_absolute():
        path = topic_dir / path
    if not path.exists():
        return ""
    doc = parse_review_document(path.read_text(encoding="utf-8", errors="replace"))
    return str(doc.get("human") or "")


def migrate_topic(topic_dir: Path, *, dry_run: bool = False) -> Dict[str, int]:
    records = load_queue(topic_dir)
    counts = {"papers": 0, "reviews": 0, "queued": 0, "already_migrated": 0}
    if not records:
        return counts

    queue: List[Dict[str, Any]] = []

    for record in records:
        if record.get("paper_id") and record.get("action") and not record.get("title"):
            counts["already_migrated"] += 1
            queue.append(dict(record))
            counts["queued"] += 1
            continue

        key = str(record.get("key") or canonical_key(record))
        paper = {field: value for field, value in record.items() if field not in LEGACY_FIELDS}
        paper["key"] = key
        paper["paper_id"] = paper_id(key)
        paper.setdefault("discovered_at", now_iso())
        paper.setdefault("updated_at", paper.get("discovered_at") or now_iso())

        review = record.get("review") if isinstance(record.get("review"), dict) else {}
        decision = str(record.get("status") or review.get("decision") or "")
        if review and decision not in {"accepted_for_human_review", "desk_rejected"}:
            decision = str(review.get("decision") or decision)

        old_human = legacy_review_human(topic_dir, record)
        old_review_path = topic_dir / str(record.get("review_file") or "") if record.get("review_file") else None

        if not dry_run:
            save_paper(topic_dir, paper)
        counts["papers"] += 1

        if review and decision in {"accepted_for_human_review", "desk_rejected"}:
            review = dict(review)
            review.setdefault("model", "unknown")
            if not dry_run:
                write_review_record(
                    topic_dir,
                    paper,
                    review,
                    model=str(review.get("model") or "unknown"),
                    human_override=old_human or None,
                )
            counts["reviews"] += 1
            if old_review_path and old_review_path.exists() and old_review_path != review_path(topic_dir, paper):
                if not dry_run:
                    old_review_path.unlink()

        screen = record.get("abstract_screen")
        if isinstance(screen, dict) and screen and not dry_run:
            screen = dict(screen)
            screen.setdefault("model", "unknown")
            save_screen_cache(topic_dir, paper, screen)

        if decision in {"accepted_for_human_review", "desk_rejected"}:
            continue
        if decision == "needs_source":
            enqueue(queue, paper, action="fetch_source", reason="needs_source")
        elif decision == "error":
            enqueue(queue, paper, action="review", reason="error", error=str(record.get("notes") or ""))
        else:
            enqueue(queue, paper, action="review", reason="new")
        counts["queued"] += 1

    if not dry_run:
        save_queue(topic_dir, queue)
    return counts


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate legacy queue storage.")
    parser.add_argument("--topic", help="Only migrate this topic id")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    topic_dirs = [get_topic_dir(args.topic)] if args.topic else iter_topic_dirs()
    for topic_dir in topic_dirs:
        counts = migrate_topic(topic_dir, dry_run=args.dry_run)
        verb = "would migrate" if args.dry_run else "migrated"
        print(
            f"{topic_dir.name}: {verb} papers={counts['papers']} reviews={counts['reviews']} "
            f"queued={counts['queued']} already_migrated={counts['already_migrated']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
