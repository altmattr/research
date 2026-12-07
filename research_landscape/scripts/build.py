#!/usr/bin/env python3
"""Build the static research landscape site."""

from __future__ import annotations

import argparse
import os
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

from common import (
    PROJECT_ROOT,
    ensure_dir,
    iter_topic_dirs,
    load_papers,
    load_site_config,
    load_topic,
    now_iso,
    paper_id,
    paper_status,
    render_markdown,
    venue_shortener,
)
import todo
from sources import find_pdf

try:
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    from markupsafe import Markup
except Exception as exc:  # pragma: no cover - environment guard
    raise SystemExit("Jinja2 is required. Install with: pip install jinja2") from exc


def pretty_time(value: str) -> str:
    if not value:
        return ""
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return parsed.strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return str(value)


def publish_pdf(topic_id: str, topic_dir: Path, paper: Dict[str, Any], output_dir: Path) -> str:
    """Hard-link the paper's PDF (library or cache) into site/pdfs/<topic>/.

    Falls back to a copy when a hard link is impossible (e.g. another filesystem).
    site/pdfs is cleared on every build, so links never go stale.
    """
    source = find_pdf(topic_dir, paper)
    if not source:
        return ""
    destination = output_dir / "pdfs" / topic_id / f"{paper_id(paper)}.pdf"
    ensure_dir(destination.parent)
    if destination.exists():
        destination.unlink()
    try:
        os.link(source, destination)
    except OSError:
        shutil.copy2(source, destination)
    return destination.relative_to(output_dir).as_posix()


def narrative_section(topic_dir: Path, filename: str) -> Dict[str, Any]:
    """A curated file in narrative/ wins; otherwise the agent's draft."""
    curated_path = topic_dir / "narrative" / filename
    curated = curated_path.read_text(encoding="utf-8").strip() if curated_path.exists() else ""
    draft_path = topic_dir / "narrative" / "drafts" / filename
    draft = draft_path.read_text(encoding="utf-8").strip() if draft_path.exists() else ""
    if curated:
        return {"source": "curated", "primary": Markup(render_markdown(curated)), "badge": "Curated"}
    if draft:
        return {"source": "ai-draft", "primary": Markup(render_markdown(draft)), "badge": "AI draft, not human reviewed"}
    return {"source": "empty", "primary": Markup("<p>No narrative yet.</p>"), "badge": None}


def inventory_date(paper: Dict[str, Any]) -> tuple[str, str]:
    published = str(paper.get("published_date") or "").strip()
    if published:
        return published, published
    year = str(paper.get("year") or "").strip()
    if year:
        return year, f"{year}-01-01"
    return "not reported", ""


def inventory_status(status: Dict[str, Any]) -> tuple[str, str]:
    review = status["review"]
    if status["decision"] == "desk_rejected":
        return ("Desk rejected (abstract)" if review["stage"] == "abstract" else "Desk rejected (full text)"), "rejected"
    if status["decision"] == "accepted_for_human_review":
        return "Accepted", "accepted"
    if status["needs_source"]:
        return "Needs source", "needs-source"
    if status["decision"] == "screen_passed":
        return "Screen passed", "pending"
    return "Awaiting review", "pending"


def inventory_row(paper: Dict[str, Any], status: Dict[str, Any], short) -> Dict[str, str]:
    date_text, sort_date = inventory_date(paper)
    label, status_class = inventory_status(status)
    url = str(paper.get("url") or "")
    if not url and paper.get("doi"):
        url = f"https://doi.org/{paper.get('doi')}"
    return {
        "date": date_text,
        "sort_date": sort_date,
        "title": str(paper.get("title") or paper.get("key") or "Untitled"),
        "url": url,
        "venue": short(str(paper.get("venue") or ""), str(paper.get("venue_id") or "")),
        "venue_full": str(paper.get("venue") or ""),
        "status": label,
        "status_class": status_class,
    }


def sort_inventory_rows(rows: List[Dict[str, str]]) -> List[Dict[str, str]]:
    return sorted(
        rows,
        key=lambda row: (row.get("sort_date", ""), row.get("title", "").lower()),
        reverse=True,
    )


def build_topic(topic_dir: Path, site_cfg: Dict[str, Any], env: Environment, output_dir: Path) -> Dict[str, Any]:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    papers = load_papers(topic_dir)
    short = venue_shortener(topic["preferred_venues"])
    counts = {"accepted": 0, "rejected": 0, "needs_source": 0, "pending": 0, "total": len(papers)}
    accepted_rows: List[Dict[str, str]] = []
    rejected_rows: List[Dict[str, str]] = []
    timestamps = []
    for paper in papers:
        status = paper_status(topic_dir, paper, site_cfg)
        row = inventory_row(paper, status, short)
        published = publish_pdf(topic_id, topic_dir, paper, output_dir)
        row["pdf_url"] = f"../{published}" if published else ""
        counts["pending"] += status["pending"]
        counts["needs_source"] += status["needs_source"]
        if status["decision"] == "desk_rejected":
            counts["rejected"] += 1
            rejected_rows.append(row)
        else:
            counts["accepted"] += status["decision"] == "accepted_for_human_review"
            accepted_rows.append(row)
        timestamps.append(str(paper.get("discovered_at") or ""))
        if status["review"]:
            timestamps.append(str(status["review"].get("reviewed_at") or ""))
    last_updated = pretty_time(max([value for value in timestamps if value] or [""]))

    context = {
        "topic": topic,
        "narrative": {
            "history": narrative_section(topic_dir, "history.md"),
            "known_results": narrative_section(topic_dir, "known-results.md"),
            "current_questions": narrative_section(topic_dir, "current-questions.md"),
        },
        "guidance_html": Markup(render_markdown(topic["guidance"])) if topic["guidance"] else None,
        "venues": [{"name": str(v.get("name") or ""), "short": str(v.get("short") or v.get("name") or "")} for v in topic["preferred_venues"]],
        "accepted_table_rows": sort_inventory_rows(accepted_rows),
        "rejected_table_rows": sort_inventory_rows(rejected_rows),
        "counts": counts,
        "last_updated": last_updated,
        "site": site_cfg["site"],
        "todo_count": todo.count(todo.collect()),
    }
    out_path = output_dir / "topics" / f"{topic_id}.html"
    ensure_dir(out_path.parent)
    out_path.write_text(env.get_template("topic.html").render(**context), encoding="utf-8")
    return {
        "id": topic_id,
        "title": topic["title"],
        "description": topic.get("description", ""),
        "counts": counts,
        "last_updated": last_updated,
        "url": f"topics/{topic_id}.html",
    }


def build_todo_page(output_dir: Path, env: Environment, site_cfg: Dict[str, Any]) -> int:
    topics = todo.collect()
    html = env.get_template("todo.html").render(
        site=site_cfg["site"],
        topics=topics,
        task_count=todo.count(topics),
        generated_at=pretty_time(now_iso()),
    )
    (output_dir / "TODO.html").write_text(html, encoding="utf-8")
    return todo.count(topics)


def build_site() -> Path:
    site_cfg = load_site_config()
    output_dir = Path(site_cfg["site"].get("output_dir") or "site")
    if not output_dir.is_absolute():
        output_dir = PROJECT_ROOT / output_dir
    ensure_dir(output_dir)
    shutil.rmtree(output_dir / "pdfs", ignore_errors=True)

    env = Environment(
        loader=FileSystemLoader(str(PROJECT_ROOT / "templates")),
        autoescape=select_autoescape(["html", "xml"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["markdown"] = lambda value: Markup(render_markdown(str(value)))

    topics = []
    for topic_dir in iter_topic_dirs():
        topics.append(build_topic(topic_dir, site_cfg, env, output_dir))
    topics.sort(key=lambda item: str(item["title"]).lower())

    todo_count = build_todo_page(output_dir, env, site_cfg)

    static_src = PROJECT_ROOT / "static"
    static_dst = output_dir / "assets"
    ensure_dir(static_dst)
    for path in static_src.rglob("*"):
        if path.is_file():
            relative = path.relative_to(static_src)
            destination = static_dst / relative
            ensure_dir(destination.parent)
            shutil.copy2(path, destination)

    index_html = env.get_template("index.html").render(
        site=site_cfg["site"],
        topics=topics,
        todo_count=todo_count,
        generated_at=now_iso(),
    )
    (output_dir / "index.html").write_text(index_html, encoding="utf-8")
    return output_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the static research landscape site.")
    parser.parse_args()
    output_dir = build_site()
    print(f"Built site at {output_dir / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
