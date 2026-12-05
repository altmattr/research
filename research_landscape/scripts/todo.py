#!/usr/bin/env python3
"""Manage the human-in-the-loop TODO list."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

from common import (
    PROJECT_ROOT,
    atomic_write_json,
    atomic_write_text,
    ensure_dir,
    load_json,
    now_iso,
    stable_id,
)

TODO_START = "<!-- BEGIN AUTO-TODOS -->"
TODO_END = "<!-- END AUTO-TODOS -->"
STATE_PATH = PROJECT_ROOT / "state" / "todo.json"
TODO_PATH = PROJECT_ROOT / "TODO.md"

KIND_LABELS = {
    "discovery_failed": "Discovery failed",
    "missing_source": "Missing full text or source",
    "unknown_venue": "Unknown venue mapping",
    "review_uncertain": "Review needs human judgement",
    "review_failed": "Review failed",
    "summarise_failed": "Narrative drafting failed",
    "draft_review": "AI draft needs commentary",
    "config": "Configuration gap",
    "model": "Model or agent unavailable",
    "other": "Other",
}

KIND_DESCRIPTIONS = {
    "discovery_failed": "Search providers returned no usable candidates.",
    "missing_source": "Papers that need a PDF URL, manual text, or abstract review.",
    "unknown_venue": "Venues that need mapping to a canonical name.",
    "review_uncertain": "Reviews where at least one filter needs a human decision.",
    "review_failed": "Review runs that errored before producing a valid result.",
    "summarise_failed": "Narrative drafting runs that errored.",
    "draft_review": "AI narrative drafts waiting for human commentary or an override.",
    "config": "Topic or site configuration that needs confirmation.",
    "model": "opencode or the configured model/agent is unavailable.",
    "other": "Other generated tasks.",
}


def load_tasks() -> List[Dict[str, Any]]:
    data = load_json(STATE_PATH, [])
    return data if isinstance(data, list) else []


def save_tasks(tasks: List[Dict[str, Any]]) -> None:
    ensure_dir(STATE_PATH.parent)
    atomic_write_json(STATE_PATH, tasks)


def add_task(
    kind: str,
    message: str,
    *,
    topic: Optional[str] = None,
    paper: Optional[str] = None,
    action: Optional[str] = None,
) -> Dict[str, Any]:
    tasks = load_tasks()
    task_id = stable_id(kind, topic or "", paper or "", message, length=10)
    existing = next((task for task in tasks if task.get("id") == task_id), None)
    if existing:
        existing["message"] = message
        existing["action"] = action or existing.get("action", "")
        existing["updated_at"] = now_iso()
        save_tasks(tasks)
        return existing
    task = {
        "id": task_id,
        "kind": kind,
        "topic": topic or "",
        "paper": paper or "",
        "message": message,
        "action": action or "",
        "status": "open",
        "created_at": now_iso(),
        "updated_at": now_iso(),
    }
    tasks.append(task)
    save_tasks(tasks)
    return task


def resolve_task(task_id: str) -> bool:
    tasks = load_tasks()
    changed = False
    for task in tasks:
        if task.get("id") == task_id and task.get("status") == "open":
            task["status"] = "done"
            task["updated_at"] = now_iso()
            changed = True
    if changed:
        save_tasks(tasks)
    return changed


def resolve_matching(**criteria: Any) -> int:
    tasks = load_tasks()
    changed = 0
    for task in tasks:
        if task.get("status") != "open":
            continue
        if all(task.get(key) == value for key, value in criteria.items()):
            task["status"] = "done"
            task["updated_at"] = now_iso()
            changed += 1
    if changed:
        save_tasks(tasks)
    return changed


def open_tasks() -> List[Dict[str, Any]]:
    return [task for task in load_tasks() if task.get("status") == "open"]


def grouped_open_tasks(tasks: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    tasks = open_tasks() if tasks is None else tasks
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for task in tasks:
        grouped.setdefault(str(task.get("kind") or "other"), []).append(task)
    groups = []
    for kind in sorted(grouped, key=lambda value: KIND_LABELS.get(value, value)):
        groups.append(
            {
                "kind": kind,
                "label": KIND_LABELS.get(kind, kind),
                "description": KIND_DESCRIPTIONS.get(kind, ""),
                "count": len(grouped[kind]),
                "tasks": sorted(grouped[kind], key=lambda item: item.get("created_at", "")),
            }
        )
    return groups


def render_markdown(tasks: Optional[List[Dict[str, Any]]] = None) -> str:
    tasks = open_tasks() if tasks is None else tasks
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for task in tasks:
        grouped.setdefault(task.get("kind", "other"), []).append(task)

    lines: List[str] = [TODO_START, ""]
    if not tasks:
        lines.append("No outstanding human tasks.")
    else:
        lines.append(f"{len(tasks)} outstanding item(s) need human attention.")
        lines.append("")
        for kind in sorted(grouped, key=lambda value: KIND_LABELS.get(value, value)):
            lines.append(f"### {KIND_LABELS.get(kind, kind)}")
            lines.append("")
            for task in sorted(grouped[kind], key=lambda item: item.get("created_at", "")):
                bits = [f"- [ ] `{task.get('id')}` {task.get('message', '')}"]
                context = []
                if task.get("topic"):
                    context.append(f"topic: {task['topic']}")
                if task.get("paper"):
                    context.append(f"paper: {task['paper']}")
                if context:
                    bits.append(f"  ({'; '.join(context)})")
                if task.get("action"):
                    bits.append(f"  Action: {task['action']}")
                lines.append("".join(bits))
            lines.append("")
    lines.append(TODO_END)
    return "\n".join(lines).rstrip() + "\n"


def _merge_with_existing(text: str) -> str:
    existing = ""
    if TODO_PATH.exists():
        existing = TODO_PATH.read_text(encoding="utf-8")
    if TODO_START in existing and TODO_END in existing:
        before = existing.split(TODO_START, 1)[0].rstrip()
        after = existing.split(TODO_END, 1)[1].lstrip()
        parts = [part for part in (before, text.rstrip(), after) if part.strip()]
        return "\n\n".join(parts) + "\n"
    header = "# Human-in-the-loop TODO\n\n"
    return header + text


def render_file() -> Path:
    ensure_dir(TODO_PATH.parent)
    atomic_write_text(TODO_PATH, _merge_with_existing(render_markdown()))
    return TODO_PATH


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage research landscape TODO items.")
    sub = parser.add_subparsers(dest="command", required=True)

    add = sub.add_parser("add", help="Add or refresh a task")
    add.add_argument("--kind", required=True, choices=sorted(KIND_LABELS))
    add.add_argument("--message", required=True)
    add.add_argument("--topic", default="")
    add.add_argument("--paper", default="")
    add.add_argument("--action", default="")

    resolve = sub.add_parser("resolve", help="Resolve a task by id")
    resolve.add_argument("--id", required=True)

    sub.add_parser("render", help="Regenerate TODO.md")
    sub.add_parser("list", help="List open tasks")
    sub.add_parser("json", help="Print open tasks as JSON")

    args = parser.parse_args()
    if args.command == "add":
        task = add_task(
            args.kind,
            args.message,
            topic=args.topic or None,
            paper=args.paper or None,
            action=args.action or None,
        )
        render_file()
        print(json.dumps(task, ensure_ascii=False))
        return 0
    if args.command == "resolve":
        if not resolve_task(args.id):
            print(f"No open task with id {args.id}", file=sys.stderr)
            return 1
        render_file()
        print(f"Resolved {args.id}")
        return 0
    if args.command == "render":
        print(render_file())
        return 0
    if args.command == "list":
        for task in open_tasks():
            print(f"{task['id']} [{task['kind']}] {task['message']}")
        return 0
    if args.command == "json":
        print(json.dumps(open_tasks(), indent=2, ensure_ascii=False))
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
