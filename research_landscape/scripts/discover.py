#!/usr/bin/env python3
"""Find papers on OpenAlex for each topic.

Every run searches the topic's whole date range (see openalex.py). New papers
are saved to topics/<topic>/papers/; known ones only gain missing fields, so
repeated runs are harmless. Nothing is downloaded here: `review.py worklist`
fetches full text for a paper when its review needs it.
"""

from __future__ import annotations

import argparse
import sys
from typing import Any, Dict

from common import (
    canonical_key,
    get_topic_dir,
    iter_topic_dirs,
    load_papers,
    load_site_config,
    load_topic,
    now_iso,
    paper_id,
    save_paper,
)
import openalex
from sources import process_inbox

KEEP = {"paper_id", "key", "discovered_at"}


def merge(existing: Dict[str, Any], candidate: Dict[str, Any]) -> bool:
    """Fill fields the existing record lacks (and a longer abstract). Returns whether it changed."""
    changed = False
    for field, value in candidate.items():
        if field in KEEP or value in (None, "", [], {}):
            continue
        current = existing.get(field)
        if current in (None, "", [], {}) or (field == "abstract" and len(str(value)) > len(str(current))):
            existing[field] = value
            changed = True
    return changed


def discover_topic(topic_dir, site_cfg: Dict[str, Any], dry_run: bool = False) -> Dict[str, Any]:
    topic = load_topic(topic_dir)
    by_key = {str(p.get("key")): p for p in load_papers(topic_dir)}
    found = openalex.search(topic, site_cfg["discovery"], site_cfg["site"].get("contact_email") or "")
    added = updated = 0
    for candidate in found:
        key = canonical_key(candidate)
        if key in by_key:
            if merge(by_key[key], candidate):
                updated += 1
                if not dry_run:
                    save_paper(topic_dir, by_key[key])
            continue
        paper = {**candidate, "key": key, "paper_id": paper_id(key), "discovered_at": now_iso()}
        by_key[key] = paper
        added += 1
        if not dry_run:
            save_paper(topic_dir, paper)
    return {"topic": str(topic["id"]), "found": len(found), "added": added, "updated": updated}


def main() -> int:
    parser = argparse.ArgumentParser(description="Discover papers on OpenAlex.")
    parser.add_argument("--topic", help="Only this topic id")
    parser.add_argument("--dry-run", action="store_true", help="Search, but write nothing")
    args = parser.parse_args()

    site_cfg = load_site_config()
    topic_dirs = [get_topic_dir(args.topic)] if args.topic else iter_topic_dirs()
    if not args.dry_run:
        filed = process_inbox()
        if filed["filed"] or filed["unmatched"]:
            print(f"inbox: filed={filed['filed']} unmatched={filed['unmatched']}")

    failures = 0
    for topic_dir in topic_dirs:
        try:
            result = discover_topic(topic_dir, site_cfg, args.dry_run)
            line = f"{result['topic']}: found={result['found']} added={result['added']} updated={result['updated']}"
            print(line)
        except openalex.OpenAlexError as exc:
            failures += 1
            print(f"{topic_dir.name}: OpenAlex search failed: {exc}", file=sys.stderr)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
