#!/usr/bin/env python3
"""Build the static research landscape site."""

from __future__ import annotations

import argparse
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from common import (
    PROJECT_ROOT,
    ensure_dir,
    iter_topic_dirs,
    load_global_config,
    load_papers,
    load_queue,
    load_review_record,
    load_site_config,
    load_topic,
    load_yaml,
    now_iso,
    paper_label,
    render_markdown,
    stable_id,
    write_log,
)
from todo import grouped_open_tasks, open_tasks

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


def field_labels(global_cfg: Dict[str, Any]) -> Dict[str, str]:
    return {str(item.get("id")): str(item.get("label") or item.get("id")) for item in global_cfg.get("fields", []) or []}


def humanize_filter_id(value: str) -> str:
    words = str(value or "").replace("_", " ").split()
    labels = []
    for index, word in enumerate(words):
        if word.lower() in {"ai", "doi"}:
            labels.append(word.upper())
        elif index == 0:
            labels.append(word.capitalize())
        else:
            labels.append(word.lower())
    return " ".join(labels)


def review_filter_labels(global_cfg: Dict[str, Any], topic: Dict[str, Any]) -> Dict[str, str]:
    labels: Dict[str, str] = {}
    filters = list(global_cfg.get("filters", []) or [])
    filters.extend(topic.get("filters", []) or [])
    filters.extend(topic.get("topic_filters", []) or [])
    for item in filters:
        filter_id = str(item.get("id") or "")
        if filter_id:
            labels[filter_id] = str(item.get("label") or humanize_filter_id(filter_id))
    return labels


def project_review_path(topic_id: str, review: Dict[str, Any]) -> str:
    value = str(review.get("review_file") or "").strip()
    if not value:
        return ""
    return f"topics/{topic_id}/{value}"


def valid_pdf(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(5) == b"%PDF-"
    except OSError:
        return False


def cached_pdf_path(topic_dir: Path, paper: Dict[str, Any]) -> Optional[Path]:
    value = str(paper.get("pdf_path") or "")
    candidates: List[Path] = []
    if value:
        path = Path(value)
        candidates.append(path if path.is_absolute() else topic_dir / path)
    key = str(paper.get("key") or "")
    if key:
        candidates.append(topic_dir / "cache" / f"{stable_id(key, length=16)}.pdf")
    for path in candidates:
        if path.is_file() and valid_pdf(path):
            return path
    return None


def publish_pdf(topic_id: str, topic_dir: Path, paper: Dict[str, Any], output_dir: Path) -> str:
    source = cached_pdf_path(topic_dir, paper)
    if not source:
        return ""
    key = str(paper.get("key") or "")
    filename = f"{stable_id(key, length=16)}.pdf" if key else source.name
    destination = output_dir / "pdfs" / topic_id / filename
    ensure_dir(destination.parent)
    if not destination.exists() or destination.stat().st_size != source.stat().st_size:
        shutil.copy2(source, destination)
    return destination.relative_to(output_dir).as_posix()


def _annotations(topic_dir: Path) -> Dict[str, Any]:
    data = load_yaml(topic_dir / "narrative" / "annotations.yaml", {}) or {}
    return data if isinstance(data, dict) else {}


def _annotation(annotations: Dict[str, Any], section: str) -> Dict[str, str]:
    entry = annotations.get(section)
    if entry is None:
        entry = annotations.get(section.replace("_", "-"))
    if not isinstance(entry, dict):
        return {}
    return {key: str(value).strip() for key, value in entry.items() if value}


def narrative_section(topic_dir: Path, topic: Dict[str, Any], annotations: Dict[str, Any], section: str, filename: str) -> Dict[str, Any]:
    annotation = _annotation(annotations, section)
    override = annotation.get("override", "")
    commentary = annotation.get("commentary", "")
    curated_path = topic_dir / "narrative" / filename
    curated = curated_path.read_text(encoding="utf-8").strip() if curated_path.exists() else ""
    draft_path = topic_dir / "narrative" / "drafts" / filename
    draft = draft_path.read_text(encoding="utf-8").strip() if draft_path.exists() else ""

    if override:
        return {"source": "human-override", "primary": Markup(render_markdown(override)), "draft": None, "badge": None}
    if commentary:
        return {
            "source": "human-commentary",
            "primary": Markup(render_markdown(commentary)),
            "draft": Markup(render_markdown(draft)) if draft else None,
            "badge": "Human commentary",
        }
    if curated:
        return {"source": "curated", "primary": Markup(render_markdown(curated)), "draft": None, "badge": "Curated"}
    if draft:
        return {"source": "ai-draft", "primary": Markup(render_markdown(draft)), "draft": None, "badge": "AI draft, not human reviewed"}
    return {"source": "empty", "primary": Markup("<p>No narrative yet.</p>"), "draft": None, "badge": None}


def specific_guidance_context(topic: Dict[str, Any], annotations: Dict[str, Any]) -> Dict[str, Any]:
    topic_annotations = _annotation(annotations, "specific_guidance")
    if not topic_annotations:
        topic_annotations = _annotation(annotations, "important_questions")
    override = topic_annotations.get("override") or ""
    value = topic.get("specific_guidance", []) or []
    if isinstance(value, str):
        html = Markup(render_markdown(value)) if value.strip() else None
        items: List[str] = []
    else:
        html = None
        items = [str(item) for item in value if str(item).strip()]
    return {
        "specific_guidance_override": Markup(render_markdown(override)) if override else None,
        "specific_guidance_html": html,
        "specific_guidance_items": items,
    }


def paper_cells(paper: Dict[str, Any], display_fields: List[str], labels: Dict[str, str], review_fields: Dict[str, str]) -> List[Dict[str, Any]]:
    values: Dict[str, Any] = dict(review_fields)
    for key in ("title", "authors", "year", "venue", "doi", "url", "abstract"):
        if paper.get(key) not in (None, "", []):
            values[key] = paper.get(key)
    if isinstance(values.get("authors"), list):
        values["authors"] = "; ".join(str(author) for author in values["authors"])
    cells = []
    for field in display_fields:
        value = values.get(field, "")
        text = "" if value is None else str(value)
        link = ""
        if field == "doi" and text:
            link = f"https://doi.org/{text}"
        elif field == "url" and text:
            link = text
        elif field == "title" and paper.get("url"):
            link = str(paper.get("url"))
        cells.append({"id": field, "label": labels.get(field, field), "text": text or "not reported", "link": link})
    return cells


def rejected_row(
    paper: Dict[str, Any],
    pdf_url: str = "",
    filter_labels: Optional[Dict[str, str]] = None,
    review_file: str = "",
) -> Dict[str, Any]:
    review = paper.get("review") or {}
    labels = filter_labels or {}
    failed = []
    for item in review.get("filters", []) or []:
        if item.get("answer") == "no":
            entry = dict(item)
            filter_id = str(item.get("id") or "")
            entry["label"] = labels.get(filter_id) or humanize_filter_id(filter_id)
            failed.append(entry)
    failed_summary = ""
    if failed:
        failed_summary = f"{len(failed)} failed: " + ", ".join(str(item["label"]) for item in failed)
    stage = review.get("stage") or paper.get("review_stage") or "full_text"
    return {
        "title": paper.get("title") or paper.get("key") or "Untitled",
        "url": paper.get("url") or "",
        "year": paper.get("year") or "",
        "venue": paper.get("venue") or "",
        "stage": "Abstract" if stage == "abstract" else "Full text",
        "pdf_url": pdf_url,
        "failed": failed,
        "failed_summary": failed_summary,
        "summary": review.get("summary") or "",
        "review_file": review_file,
        "reviewed_at": pretty_time(review.get("reviewed_at") or paper.get("updated_at") or ""),
    }


def inventory_date(paper: Dict[str, Any]) -> tuple[str, str]:
    published = str(paper.get("published_date") or "").strip()
    if published:
        return published, published
    year = str(paper.get("year") or "").strip()
    if year:
        return year, f"{year}-01-01"
    return "not reported", ""


def inventory_status(
    paper: Dict[str, Any],
    review: Optional[Dict[str, Any]],
    queue_item: Optional[Dict[str, Any]],
) -> tuple[str, str]:
    if review:
        decision = str(review.get("decision") or "")
        stage = str(review.get("stage") or paper.get("review_stage") or "full_text")
        if decision == "desk_rejected":
            label = "Desk rejected (abstract)" if stage == "abstract" else "Desk rejected (full text)"
            return label, "rejected"
        if decision == "accepted_for_human_review":
            return "Accepted", "accepted"
        label = decision.replace("_", " ").strip().capitalize() or "Reviewed"
        return label, "reviewed"

    if queue_item:
        reason = str(queue_item.get("reason") or "")
        action = str(queue_item.get("action") or "")
        if reason == "needs_source" or action == "fetch_source":
            return "Needs source", "needs-source"
        if reason == "error":
            return "Error", "error"
        if action == "review":
            return "Awaiting review", "pending"
        label = reason.replace("_", " ").strip().capitalize() or "Queued"
        return label, "pending"

    return "Discovered", "discovered"


def inventory_row(
    paper: Dict[str, Any],
    review: Optional[Dict[str, Any]],
    queue_item: Optional[Dict[str, Any]],
) -> Dict[str, str]:
    date_text, sort_date = inventory_date(paper)
    status, status_class = inventory_status(paper, review, queue_item)
    title = str(paper.get("title") or paper.get("key") or "Untitled")
    url = str(paper.get("url") or "")
    if not url and paper.get("doi"):
        url = f"https://doi.org/{paper.get('doi')}"
    return {
        "date": date_text,
        "sort_date": sort_date,
        "title": title,
        "url": url,
        "venue": str(paper.get("venue") or ""),
        "status": status,
        "status_class": status_class,
    }


def sort_inventory_rows(rows: List[Dict[str, str]]) -> List[Dict[str, str]]:
    return sorted(
        rows,
        key=lambda row: (row.get("sort_date", ""), row.get("title", "").lower()),
        reverse=True,
    )


def build_topic(topic_dir: Path, site_cfg: Dict[str, Any], global_cfg: Dict[str, Any], env: Environment, output_dir: Path) -> Dict[str, Any]:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    papers = load_papers(topic_dir)
    queue = load_queue(topic_dir)
    annotations = _annotations(topic_dir)
    guidance_context = specific_guidance_context(topic, annotations)

    accepted: List[tuple[Dict[str, Any], Dict[str, Any]]] = []
    rejected: List[tuple[Dict[str, Any], Dict[str, Any]]] = []
    accepted_table_rows: List[Dict[str, str]] = []
    rejected_table_rows: List[Dict[str, str]] = []
    queue_by_paper = {str(item.get("paper_id") or ""): item for item in queue}
    for paper in papers:
        review = load_review_record(topic_dir, paper)
        queue_item = queue_by_paper.get(str(paper.get("paper_id") or ""))
        row = inventory_row(paper, review, queue_item)
        if review and review.get("decision") == "desk_rejected":
            rejected.append((paper, review))
            rejected_table_rows.append(row)
        else:
            accepted_table_rows.append(row)
            if review and review.get("decision") == "accepted_for_human_review":
                accepted.append((paper, review))

    accepted_table_rows = sort_inventory_rows(accepted_table_rows)
    rejected_table_rows = sort_inventory_rows(rejected_table_rows)
    needs_source = [entry for entry in queue if entry.get("reason") == "needs_source" or entry.get("action") == "fetch_source"]
    errors = [entry for entry in queue if entry.get("reason") == "error"]

    narrative = {
        "history": narrative_section(topic_dir, topic, annotations, "history", "history.md"),
        "known_results": narrative_section(topic_dir, topic, annotations, "known_results", "known-results.md"),
        "current_questions": narrative_section(topic_dir, topic, annotations, "current_questions", "current-questions.md"),
    }

    timestamps = [str(paper.get("updated_at") or paper.get("discovered_at") or "") for paper in papers]
    timestamps.extend(str(review.get("reviewed_at") or "") for _, review in accepted + rejected)
    timestamps.extend(str(entry.get("updated_at") or entry.get("added_at") or "") for entry in queue)
    last_updated = max([value for value in timestamps if value] or [""])
    context = {
        "topic": topic,
        "narrative": narrative,
        **guidance_context,
        "accepted_table_rows": accepted_table_rows,
        "rejected_table_rows": rejected_table_rows,
        "counts": {
            "accepted": len(accepted),
            "rejected": len(rejected),
            "needs_source": len(needs_source),
            "errors": len(errors),
            "pending": len(queue),
            "total": len(papers),
        },
        "last_updated": pretty_time(last_updated),
        "site": site_cfg["site"],
        "todo_count": len(open_tasks()),
    }
    html = env.get_template("topic.html").render(**context)
    out_path = output_dir / "topics" / f"{topic['id']}.html"
    ensure_dir(out_path.parent)
    out_path.write_text(html, encoding="utf-8")
    return {
        "id": topic["id"],
        "title": topic["title"],
        "description": topic.get("description", ""),
        "counts": context["counts"],
        "last_updated": pretty_time(last_updated),
        "url": f"topics/{topic['id']}.html",
    }


def task_lookups() -> tuple[Dict[str, Dict[str, Any]], Dict[str, Dict[str, Any]]]:
    topics: Dict[str, Dict[str, Any]] = {}
    papers: Dict[str, Dict[str, Any]] = {}
    for topic_dir in iter_topic_dirs():
        topic = load_topic(topic_dir)
        topic_id = str(topic.get("id") or topic_dir.name)
        topics[topic_id] = topic
        for paper in load_papers(topic_dir):
            key = str(paper.get("key") or "")
            if key:
                papers[key] = {
                    "title": str(paper.get("title") or key),
                    "paper": paper,
                    "topic_dir": topic_dir,
                    "topic_id": topic_id,
                }
    return topics, papers


def enrich_tasks(
    tasks: List[Dict[str, Any]],
    topics: Dict[str, Dict[str, Any]],
    papers: Dict[str, Dict[str, Any]],
    output_dir: Path,
) -> List[Dict[str, Any]]:
    enriched = []
    for task in tasks:
        item = dict(task)
        topic_id = str(item.get("topic") or "")
        paper_key = str(item.get("paper") or "")
        paper_info = papers.get(paper_key) or {}
        paper = paper_info.get("paper") or {}
        local_pdf = ""
        if paper_info:
            local_pdf = publish_pdf(
                str(paper_info.get("topic_id") or ""),
                paper_info["topic_dir"],
                paper,
                output_dir,
            )
        item["topic_title"] = str((topics.get(topic_id) or {}).get("title") or topic_id)
        item["topic_url"] = f"topics/{topic_id}.html" if topic_id else ""
        item["paper_title"] = str(paper_info.get("title") or paper_key)
        item["paper_pdf_url"] = local_pdf or str(paper.get("pdf_url") or "")
        source_url = str(paper.get("url") or "")
        if not source_url:
            doi = str(paper.get("doi") or "").strip()
            source_url = f"https://doi.org/{doi}" if doi else ""
        item["paper_source_url"] = "" if item["paper_pdf_url"] else source_url
        item["created_label"] = pretty_time(str(item.get("created_at") or ""))
        item["updated_label"] = pretty_time(str(item.get("updated_at") or ""))
        item["resolve_command"] = f"python3 scripts/todo.py resolve --id {item.get('id', '')}"
        enriched.append(item)
    return enriched


def build_todo_page(output_dir: Path, env: Environment, site_cfg: Dict[str, Any]) -> None:
    topics, papers = task_lookups()
    tasks = enrich_tasks(open_tasks(), topics, papers, output_dir)
    groups = grouped_open_tasks(tasks)
    html = env.get_template("todo.html").render(
        site=site_cfg["site"],
        groups=groups,
        task_count=len(tasks),
        generated_at=pretty_time(now_iso()),
    )
    (output_dir / "TODO.html").write_text(html, encoding="utf-8")


def build_site() -> Path:
    site_cfg = load_site_config()
    global_cfg = load_global_config()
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
    env.filters["paper_label"] = paper_label

    topics = []
    for topic_dir in iter_topic_dirs():
        topics.append(build_topic(topic_dir, site_cfg, global_cfg, env, output_dir))
    topics.sort(key=lambda item: str(item["title"]).lower())

    build_todo_page(output_dir, env, site_cfg)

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
        todo_count=len(open_tasks()),
        generated_at=now_iso(),
    )
    (output_dir / "index.html").write_text(index_html, encoding="utf-8")
    write_log("build", f"built {len(topics)} topic page(s) in {output_dir}")
    return output_dir


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the static research landscape site.")
    parser.add_argument("--open", action="store_true", help="Print the index path after building")
    args = parser.parse_args()
    output_dir = build_site()
    print(f"Built site at {output_dir / 'index.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
