#!/usr/bin/env python3
"""Review support for an agent working in-session. No model calls.

The agent writes review files directly (format in scripts/review.md); this
script lists the work and keeps everything derived from those files in step.

  worklist  Print the topic's criteria (filters, fields, indexes) and the next
            N papers to review: abstracts to screen inline, or the path of the
            fetched full text. Pending means no final review file yet;
            papers with no retrievable text are marked needs source.
  sync      Check every review file and rebuild the topic's index files
            (e.g. patterns.yaml). Decisions are computed from the filter
            answers. Idempotent; exits 1 if any review file has problems.
  status    Counts per topic.
"""

from __future__ import annotations

import argparse
import signal
import sys
import textwrap
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml

from common import (
    ANSWERS,
    FRONT_MATTER_RE,
    atomic_write_text,
    build_fields,
    build_filters,
    find_paper,
    get_topic_dir,
    head_tail_text,
    iter_topic_dirs,
    load_global_config,
    load_papers,
    load_review_record,
    load_site_config,
    load_topic,
    load_yaml,
    paper_id,
    paper_status,
    rel,
    text_path,
    topic_indexes,
    top_level_sections,
)
from sources import fetch_text, process_inbox

INSTRUCTIONS = Path(__file__).resolve().parent / "review.md"
CONFIDENCE = {"high", "medium", "low"}
STAGES = {"abstract", "full_text"}


# ---------------------------------------------------------------- worklist


def load_index(topic_dir: Path, index: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    data = load_yaml(topic_dir / index["file"], {}) or {}
    out: Dict[str, Dict[str, Any]] = {}
    if isinstance(data, dict):
        for key, value in data.items():
            if isinstance(value, dict):
                out[str(key)] = {
                    "description": str(value.get("description") or ""),
                    "papers": value.get("papers") if isinstance(value.get("papers"), dict) else {},
                }
    return out


def criteria_text(topic_dir: Path, topic: Dict[str, Any], global_cfg: Dict[str, Any]) -> str:
    wrap = lambda text, indent: textwrap.fill(text, 100, initial_indent=indent, subsequent_indent=indent)  # noqa: E731
    lines = ["Filters (answer all, both stages):"]
    for item in build_filters(topic, global_cfg):
        lines.append(f"  {item['id']}: {item['question']}")
        if item.get("instruction"):
            lines.append(wrap(item["instruction"], "      "))
    lines.append("Fields (full text only):")
    for item in build_fields(topic, global_cfg):
        lines.append(f"  {item['id']}: {item['instruction']}")
    for index in topic_indexes(topic):
        entries = load_index(topic_dir, index)
        lines.append(f"Index `{index['id']}` (full text only; {index['file']}): {index['question']}")
        lines.append(f"  values: {' | '.join(index['values'])}")
        if entries:
            for key, entry in sorted(entries.items()):
                lines.append(f"  - {key} ({len(entry['papers'])} papers): {entry['description']}")
        else:
            lines.append("  (no keys yet: define new ones under new_index_keys)")
    return "\n".join(lines)


def worklist_topic(topic_dir: Path, site_cfg: Dict[str, Any], global_cfg: Dict[str, Any], args: argparse.Namespace) -> Dict[str, int]:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    papers = load_papers(topic_dir)
    limit = args.limit or int(site_cfg["review"]["max_papers_per_run"])
    max_abstract = int(site_cfg["review"]["max_abstract_chars"])
    counts = {"pending": 0, "screen": 0, "full_text": 0, "missing": 0}
    items: List[str] = []

    if args.paper:
        paper = find_paper(papers, args.paper)
        if not paper:
            print(f"paper not found: {args.paper}", file=sys.stderr)
            return {"errors": 1}
        selected = [(paper, {"needs_text": True})]
    else:
        selected = [(paper, status) for paper in papers if (status := paper_status(topic_dir, paper, site_cfg))["pending"]]
    counts["pending"] = len(selected)

    for paper, status in selected:
        if counts["screen"] + counts["full_text"] >= limit:
            break
        pid = paper_id(paper)
        heading = f"{paper.get('title') or paper.get('key')} ({paper.get('year') or 'n.d.'}, {paper.get('venue') or 'venue not reported'})"
        if not status["needs_text"] and not args.full_text:
            counts["screen"] += 1
            items.append(
                f"[screen] {pid}  {heading}\n"
                + textwrap.fill(head_tail_text(str(paper.get("abstract") or "").strip(), max_abstract), 100, initial_indent="    ", subsequent_indent="    ")
            )
            continue
        path = text_path(topic_dir, paper)
        tried = status.get("needs_source") and not args.paper  # failed before: wait for a human download
        if not path.exists() and (args.dry_run or tried or not fetch_text(topic_dir, paper, site_cfg)):
            counts["missing"] += 1
            items.append(f"[needs source] {pid}  {heading}")
            continue
        counts["full_text"] += 1
        items.append(f"[full text] {pid}  {heading}\n    text: {rel(path)} ({path.stat().st_size:,} bytes)")

    print(f"== {topic_id}: {counts['pending']} pending; showing {counts['screen']} to screen, "
          f"{counts['full_text']} for full text, {counts['missing']} without source")
    if not items:
        return counts
    guidance = topic_dir / "guidance.md"
    print(f"Instructions: {rel(INSTRUCTIONS)}" + (f"   Guidance: {rel(guidance)}" if guidance.exists() else ""))
    print(f"Write: {rel(topic_dir / 'reviews')}/<paper_id>.md   then: python3 scripts/review.py sync --topic {topic_id}\n")
    print(criteria_text(topic_dir, topic, global_cfg))
    print()
    for number, item in enumerate(items, 1):
        print(f"{number}. {item}\n")
    return counts


# ---------------------------------------------------------------- checking


def read_front_matter(path: Path) -> Tuple[Optional[Dict[str, Any]], str, str]:
    """(meta or None, body, error)."""
    text = path.read_text(encoding="utf-8", errors="replace")
    match = FRONT_MATTER_RE.match(text)
    if not match:
        return None, text, "no YAML front matter (--- ... ---)"
    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError as exc:
        return None, match.group(2), f"front matter is not valid YAML: {str(exc).splitlines()[0]}"
    if not isinstance(meta, dict):
        return None, match.group(2), "front matter is not a mapping"
    return meta, match.group(2), ""


def check_review(
    path: Path,
    meta: Dict[str, Any],
    body: str,
    paper: Optional[Dict[str, Any]],
    filters: List[Dict[str, str]],
    fields: List[Dict[str, str]],
    indexes: List[Dict[str, Any]],
    known_keys: Dict[str, set],
) -> List[str]:
    problems: List[str] = []
    name = path.stem
    if paper is None:
        problems.append(f"no paper with id {name} in papers/")
    if str(meta.get("paper_id") or name) != name:
        problems.append(f"paper_id {meta.get('paper_id')!r} does not match the file name")
    stage = str(meta.get("stage") or "")
    if stage not in STAGES:
        problems.append(f"stage must be one of {sorted(STAGES)}")
    if not str(meta.get("model") or "").strip():
        problems.append("model is missing")

    raw_filters = meta.get("filters")
    if not isinstance(raw_filters, dict):
        problems.append("filters must be a mapping of filter id -> {answer, rationale}")
        raw_filters = {}
    expected = [item["id"] for item in filters]
    for filter_id in expected:
        entry = raw_filters.get(filter_id)
        if not isinstance(entry, dict):
            problems.append(f"filter {filter_id} is missing")
            continue
        if str(entry.get("answer", "")).lower() not in ANSWERS:
            problems.append(f"filter {filter_id}: answer must be yes, no or uncertain")
        if not str(entry.get("rationale") or "").strip():
            problems.append(f"filter {filter_id}: rationale is empty")
    for extra in sorted(set(raw_filters) - set(expected)):
        problems.append(f"unknown filter {extra}")

    sections = top_level_sections(body)
    if "human review" not in sections:
        problems.append("missing '# Human Review' section")
    if stage != "full_text":
        return problems

    if str(meta.get("confidence") or "").lower() not in CONFIDENCE:
        problems.append("confidence must be high, medium or low")
    raw_fields = meta.get("fields")
    if not isinstance(raw_fields, dict):
        problems.append("fields must be a mapping of field id -> text")
        raw_fields = {}
    expected_fields = [item["id"] for item in fields]
    for field_id in expected_fields:
        if field_id not in raw_fields:
            problems.append(f"field {field_id} is missing")
    for extra in sorted(set(raw_fields) - set(expected_fields)):
        problems.append(f"unknown field {extra}")
    for section in ("summary", "review"):
        if not sections.get(section):
            problems.append(f"'# {section.capitalize()}' section is missing or empty")

    raw_indexes = meta.get("indexes") if isinstance(meta.get("indexes"), dict) else {}
    new_keys = meta.get("new_index_keys") if isinstance(meta.get("new_index_keys"), dict) else {}
    declared = {index["id"]: index for index in indexes}
    for index_id, index in declared.items():
        entries = raw_indexes.get(index_id)
        if not isinstance(entries, dict):
            problems.append(f"index {index_id} is missing (use {{}} if nothing applies)")
            continue
        for key, value in entries.items():
            if index["values"] and str(value) not in index["values"]:
                problems.append(f"index {index_id}.{key}: value must be one of {index['values']}")
            if key not in known_keys.get(index_id, set()) and not str((new_keys.get(index_id) or {}).get(key) or "").strip():
                problems.append(f"index {index_id}.{key}: unknown key; describe it under new_index_keys.{index_id}")
    for index_id in sorted(set(raw_indexes) - set(declared)):
        problems.append(f"unknown index {index_id}")
    return problems


# ---------------------------------------------------------------- sync


def rebuild_index(
    topic_dir: Path,
    index: Dict[str, Any],
    reviews: List[Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]],
) -> int:
    """Rewrite one index file: keep every description, rebuild every papers map."""
    entries = load_index(topic_dir, index)
    for _, meta, _ in reviews:
        new_keys = meta.get("new_index_keys") if isinstance(meta.get("new_index_keys"), dict) else {}
        for key, description in (new_keys.get(index["id"]) or {}).items():
            entries.setdefault(str(key), {"description": str(description).strip(), "papers": {}})
            if not entries[str(key)]["description"]:
                entries[str(key)]["description"] = str(description).strip()
    for entry in entries.values():
        entry["papers"] = {}
    for paper, meta, record in reviews:
        if record["decision"] != "accepted_for_human_review":
            continue
        for key, value in ((meta.get("indexes") or {}).get(index["id"]) or {}).items():
            if str(key) in entries:
                entries[str(key)]["papers"][paper_id(paper)] = {
                    "value": str(value),
                    "paper": f"{paper.get('title')} ({paper.get('year') or 'n.d.'})",
                }
    data = {key: {"description": entries[key]["description"], "papers": dict(sorted(entries[key]["papers"].items()))} for key in sorted(entries)}
    header = (
        f"# {index['id']}: {index['question']}\n"
        "# Generated by `review.py sync` from accepted reviews. Descriptions may be edited;\n"
        "# each key's `papers` map is rebuilt on every sync.\n"
    )
    atomic_write_text(topic_dir / index["file"], header + yaml.safe_dump(data, allow_unicode=True, sort_keys=False, width=100))
    return len(data)


def sync_topic(topic_dir: Path, site_cfg: Dict[str, Any], global_cfg: Dict[str, Any], args: argparse.Namespace) -> Dict[str, int]:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    papers = load_papers(topic_dir)
    by_id = {paper_id(paper): paper for paper in papers}
    filters = build_filters(topic, global_cfg)
    fields = build_fields(topic, global_cfg)
    indexes = topic_indexes(topic)
    known_keys = {index["id"]: set(load_index(topic_dir, index)) for index in indexes}
    counts = {"accepted": 0, "rejected": 0, "screen_passed": 0, "invalid": 0, "errors": 0}
    valid: List[Tuple[Dict[str, Any], Dict[str, Any], Dict[str, Any]]] = []

    review_dir = topic_dir / "reviews"
    for path in sorted(review_dir.glob("*.md")) if review_dir.exists() else []:
        meta, body, error = read_front_matter(path)
        paper = by_id.get(path.stem)
        problems = [error] if error else check_review(path, meta or {}, body, paper, filters, fields, indexes, known_keys)
        if problems:
            counts["invalid"] += 1
            print(f"  PROBLEM {rel(path)}")
            for problem in problems:
                print(f"     - {problem}")
            continue
        record = load_review_record(topic_dir, paper)
        assert record is not None and paper is not None
        valid.append((paper, meta or {}, record))
        counts[{"accepted_for_human_review": "accepted", "desk_rejected": "rejected"}.get(record["decision"], "screen_passed")] += 1

    if args.dry_run:
        print(f"== {topic_id}: [dry-run] {counts}")
        return counts

    index_sizes = {index["id"]: rebuild_index(topic_dir, index, valid) for index in indexes}
    counts["errors"] = counts["invalid"]
    summary = (f"== {topic_id}: accepted={counts['accepted']} rejected={counts['rejected']} "
               f"screen_passed={counts['screen_passed']} invalid={counts['invalid']} "
               f"pending={len(papers) - counts['accepted'] - counts['rejected']}")
    if index_sizes:
        summary += " indexes: " + ", ".join(f"{key}={size} keys" for key, size in index_sizes.items())
    print(summary)
    return counts


# ---------------------------------------------------------------- status


def status_topic(topic_dir: Path, site_cfg: Dict[str, Any], global_cfg: Dict[str, Any], args: argparse.Namespace) -> Dict[str, int]:
    topic_id = str(load_topic(topic_dir)["id"])
    decisions: Dict[str, int] = {}
    pending = needs_source = 0
    for paper in load_papers(topic_dir):
        status = paper_status(topic_dir, paper, site_cfg)
        pending += status["pending"]
        needs_source += status["needs_source"]
        if status["decision"]:
            decisions[status["decision"]] = decisions.get(status["decision"], 0) + 1
    reviewed = ", ".join(f"{key}={value}" for key, value in sorted(decisions.items())) or "none"
    print(f"== {topic_id}: pending {pending} ({needs_source} need source); reviews: {reviewed}")
    return {}


COMMANDS = {"worklist": worklist_topic, "sync": sync_topic, "status": status_topic}


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Review support for an in-session agent (no model calls).")
    parser.add_argument("command", choices=sorted(COMMANDS))
    parser.add_argument("--topic", help="Only this topic id")
    parser.add_argument("--paper", help="worklist: just this paper key or id (also for re-reviewing)")
    parser.add_argument("--limit", type=int, help="worklist: papers per topic (default review.max_papers_per_run)")
    parser.add_argument("--full-text", action="store_true", help="worklist: skip abstract screening")
    parser.add_argument("--dry-run", action="store_true", help="do not download or write anything")
    args = parser.parse_args(argv)
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)  # quiet exit when piped into head

    site_cfg = load_site_config()
    global_cfg = load_global_config()
    topic_dirs = [get_topic_dir(args.topic)] if args.topic else iter_topic_dirs()
    if not topic_dirs:
        print("No topics found", file=sys.stderr)
        return 1
    if args.command == "worklist" and not args.dry_run:
        process_inbox()
    errors = 0
    for topic_dir in topic_dirs:
        errors += int(COMMANDS[args.command](topic_dir, site_cfg, global_cfg, args).get("errors", 0))
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
