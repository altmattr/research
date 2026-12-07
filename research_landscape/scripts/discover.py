#!/usr/bin/env python3
"""Discover new papers and add them to a topic queue."""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from common import (
    PROJECT_ROOT,
    atomic_write_json,
    canonical_key,
    enqueue,
    eprint,
    get_topic_dir,
    iter_topic_dirs,
    load_global_config,
    load_json,
    load_papers,
    load_queue,
    load_site_config,
    load_topic,
    now_iso,
    paper_id,
    queue_entry,
    review_path,
    save_paper,
    save_queue,
    write_log,
)
from providers import get_provider
from todo import add_task

STATE_PATH = PROJECT_ROOT / "state" / "last_run.json"


def load_state() -> Dict[str, Any]:
    data = load_json(STATE_PATH, {})
    if not isinstance(data, dict):
        data = {}
    data.setdefault("topics", {})
    return data


def save_state(state: Dict[str, Any]) -> None:
    atomic_write_json(STATE_PATH, state)


def merge_candidate(existing: Dict[str, Any], candidate: Dict[str, Any]) -> None:
    for field, value in candidate.items():
        if field in ("paper_id", "key", "discovered_at", "updated_at", "notes", "text_path", "source_state", "pdf_path"):
            continue
        current = existing.get(field)
        if current in (None, "", [], {}) and value not in (None, "", [], {}):
            existing[field] = value
        elif field == "abstract" and len(str(value or "")) > len(str(current or "")):
            existing[field] = value
    existing["updated_at"] = now_iso()


def discover_topic(
    topic_dir,
    site_cfg: Dict[str, Any],
    global_cfg: Dict[str, Any],
    state: Dict[str, Any],
    *,
    provider_override: Optional[str] = None,
    all_providers: bool = False,
    dry_run: bool = False,
) -> Dict[str, Any]:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    queue = load_queue(topic_dir)
    papers = load_papers(topic_dir)
    by_key = {str(item.get("key")): item for item in papers if item.get("key")}
    topic_state = state["topics"].get(topic_id, {})
    last_run = topic_state.get("last_run")
    if last_run:
        try:
            last_dt = datetime.fromisoformat(last_run)
            if last_dt.tzinfo is None:
                last_dt = last_dt.replace(tzinfo=timezone.utc)
            overlap = int(site_cfg["discovery"].get("overlap_days", 14))
            since = (last_dt - timedelta(days=overlap)).date()
        except ValueError:
            since = date(int(topic.get("year_from") or 2020), 1, 1)
    else:
        since = date(int(topic.get("year_from") or 2020), 1, 1)

    configured = list(topic.get("providers") or []) or list(site_cfg["discovery"]["providers"])
    providers = [provider_override] if provider_override else configured
    warnings: List[Dict[str, str]] = []
    errors: List[str] = []
    found: List[Dict[str, Any]] = []
    used_provider: Optional[str] = None

    for name in providers:
        try:
            module = get_provider(name)
            candidates = module.search(topic, site_cfg["discovery"], since, warnings)
        except Exception as exc:  # noqa: BLE001 - provider boundary
            message = f"{name} failed for {topic_id}: {exc}"
            errors.append(message)
            eprint(message)
            write_log("discover", message)
            continue
        write_log("discover", f"{name} returned {len(candidates)} candidate(s) for {topic_id}")
        if candidates:
            found = candidates
            used_provider = name
            if not all_providers:
                break
        elif all_providers:
            continue

    for warning in warnings:
        add_task(
            warning.get("kind", "other"),
            warning.get("message", "Discovery warning"),
            topic=topic_id,
            action=warning.get("action", ""),
        )

    if not found and errors and len(errors) == len(providers):
        add_task(
            "discovery_failed",
            f"All discovery providers failed for {topic_id}",
            topic=topic_id,
            action="Check network access, provider credentials, and search terms, then run discover again.",
        )
    elif not found and not errors:
        write_log("discover", f"No new candidates for {topic_id}")

    added = 0
    updated = 0
    for candidate in found:
        key = canonical_key(candidate)
        candidate["key"] = key
        if key in by_key:
            paper = by_key[key]
            merge_candidate(paper, candidate)
            if not review_path(topic_dir, paper).exists() and not queue_entry(queue, paper):
                enqueue(queue, paper, action="review", reason="new")
            if not dry_run:
                save_paper(topic_dir, paper)
            updated += 1
            continue
        paper = dict(candidate)
        paper.setdefault("source", used_provider or "unknown")
        paper["key"] = key
        paper["paper_id"] = paper_id(key)
        paper["discovered_at"] = now_iso()
        paper["updated_at"] = now_iso()
        paper["source_query"] = " | ".join(str(term) for term in topic.get("search_terms") or [])
        enqueue(queue, paper, action="review", reason="new")
        by_key[key] = paper
        if not dry_run:
            save_paper(topic_dir, paper)
        added += 1

    if not dry_run:
        save_queue(topic_dir, queue)
        state["topics"][topic_id] = {
            "last_run": now_iso(),
            "since": since.isoformat(),
            "provider": used_provider or "",
            "found": len(found),
            "added": added,
            "updated": updated,
        }
        save_state(state)

    return {
        "topic": topic_id,
        "provider": used_provider,
        "found": len(found),
        "added": added,
        "updated": updated,
        "errors": errors,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Discover new papers for research topics.")
    parser.add_argument("--topic", help="Only run this topic id")
    parser.add_argument("--provider", help="Only use this provider")
    parser.add_argument("--all-providers", action="store_true", help="Query every provider and merge results")
    parser.add_argument("--dry-run", action="store_true", help="Do not write queue or state")
    args = parser.parse_args()

    site_cfg = load_site_config()
    global_cfg = load_global_config()
    if not site_cfg["site"].get("contact_email"):
        add_task(
            "config",
            "No contact email is configured for polite API access",
            action="Set site.contact_email and provider mailto values in config/site.yaml.",
        )
    state = load_state()
    topic_dirs = [get_topic_dir(args.topic)] if args.topic else iter_topic_dirs()
    if not topic_dirs:
        eprint("No topics found")
        return 1

    results = []
    for topic_dir in topic_dirs:
        result = discover_topic(
            topic_dir,
            site_cfg,
            global_cfg,
            state,
            provider_override=args.provider,
            all_providers=args.all_providers,
            dry_run=args.dry_run,
        )
        results.append(result)
        print(
            f"{result['topic']}: provider={result['provider'] or '-'} "
            f"found={result['found']} added={result['added']} updated={result['updated']}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
