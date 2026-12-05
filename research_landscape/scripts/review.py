#!/usr/bin/env python3
"""Review queued papers with the opencode paper-reviewer agent."""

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
    PROJECT_ROOT,
    atomic_write_json,
    atomic_write_text,
    ensure_dir,
    extract_json_object,
    get_topic_dir,
    head_tail_text,
    iter_topic_dirs,
    load_global_config,
    load_json,
    load_site_config,
    load_topic,
    now_iso,
    paper_label,
    slugify,
    stable_id,
    substitute,
    write_log,
)
from todo import add_task, render_file, resolve_matching

REVIEWABLE = {"new", "needs_source", "error"}


def load_queue(topic_dir: Path) -> List[Dict[str, Any]]:
    data = load_json(topic_dir / "queue.json", [])
    return data if isinstance(data, list) else []


def save_queue(topic_dir: Path, queue: List[Dict[str, Any]]) -> None:
    atomic_write_json(topic_dir / "queue.json", queue)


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


def build_filters(topic: Dict[str, Any], global_cfg: Dict[str, Any]) -> List[Dict[str, str]]:
    topic_name = str(topic.get("title") or topic.get("id"))
    filters: List[Dict[str, str]] = []
    for item in global_cfg.get("filters", []) or []:
        filters.append(
            {
                "id": str(item.get("id")),
                "question": substitute(str(item.get("question") or ""), topic=topic_name),
                "instruction": str(item.get("instruction") or ""),
            }
        )
    for item in topic.get("topic_filters", []) or []:
        filters.append(
            {
                "id": str(item.get("id")),
                "question": substitute(str(item.get("question") or ""), topic=topic_name),
                "instruction": str(item.get("instruction") or ""),
            }
        )
    return filters


def abstract_hash(text: str) -> str:
    return stable_id(text, length=16)


def build_screen_payload(topic: Dict[str, Any], global_cfg: Dict[str, Any], paper: Dict[str, Any], abstract: str) -> Dict[str, Any]:
    topic_name = str(topic.get("title") or topic.get("id"))
    return {
        "stage": "abstract_screen",
        "topic": {
            "id": topic.get("id"),
            "title": topic_name,
            "description": topic.get("description", ""),
        },
        "filters": build_filters(topic, global_cfg),
        "paper": {
            "title": paper.get("title"),
            "authors": paper.get("authors"),
            "year": paper.get("year"),
            "venue": paper.get("venue"),
            "doi": paper.get("doi"),
            "url": paper.get("url"),
            "abstract": abstract,
        },
    }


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
            "abstract": paper.get("abstract"),
            "text": truncated,
            "text_truncated": len(text) > max_chars,
        },
    }


def run_opencode(agent: str, prompt: str, timeout: int = 600, files: Optional[List[Path]] = None, model: str = "") -> str:
    command = [
        "opencode",
        "run",
        "--agent",
        agent,
        "--format",
        "json",
        "--dir",
        str(PROJECT_ROOT),
    ]
    if model:
        command.extend(["--model", model])
    command.append(prompt)
    for path in files or []:
        command.extend(["-f", str(path)])
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip() or f"opencode exited with {result.returncode}")
    texts: List[str] = []
    for line in result.stdout.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if event.get("type") == "text":
            text = (event.get("part") or {}).get("text")
            if text:
                texts.append(str(text))
    if not texts:
        raise RuntimeError("opencode returned no text output")
    return "\n".join(texts)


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


def validate_screen(raw: Dict[str, Any], filters: List[Dict[str, str]]) -> Dict[str, Any]:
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
    failed_filters = [item["id"] for item in normalized_filters if item["answer"] == "no"]
    confidence = str(raw.get("confidence") or "low").lower()
    if confidence not in {"high", "medium", "low"}:
        confidence = "low"
    return {
        "stage": "abstract",
        "decision": "desk_rejected" if failed_filters else "passed",
        "model_decision": raw.get("decision", ""),
        "confidence": confidence,
        "filters": normalized_filters,
        "failed_filters": failed_filters,
        "uncertain_filters": [item["id"] for item in normalized_filters if item["answer"] == "uncertain"],
        "screened_at": now_iso(),
    }


def screen_as_review(screen: Dict[str, Any]) -> Dict[str, Any]:
    review = dict(screen)
    review["decision"] = "desk_rejected"
    review["fields"] = {}
    review["summary"] = ""
    review["reviewed_at"] = screen.get("screened_at") or now_iso()
    return review


def write_review_card(topic_dir: Path, paper: Dict[str, Any]) -> Path:
    review = paper.get("review") or {}
    slug = slugify(str(paper.get("title") or paper.get("key") or "paper"))[:80]
    path = topic_dir / "reviews" / f"{slug}-{stable_id(paper.get('key', ''), length=8)}.md"
    lines = [
        f"# {paper.get('title') or 'Untitled'}",
        "",
        f"- **Decision:** {review.get('decision', '')}",
        f"- **Stage:** {review.get('stage') or 'full_text'}",
        f"- **Confidence:** {review.get('confidence', '')}",
        f"- **Year:** {paper.get('year', '')}",
        f"- **Venue:** {paper.get('venue', '')}",
        f"- **DOI:** {paper.get('doi', '')}",
        f"- **URL:** {paper.get('url', '')}",
        f"- **Reviewed:** {review.get('reviewed_at', '')}",
        "",
        "## Summary",
        "",
        str(review.get("summary") or "(none)"),
        "",
        "## Filters",
        "",
    ]
    for item in review.get("filters", []) or []:
        lines.append(f"- **{item.get('answer', '').upper()}** {item.get('question', '')}")
        if item.get("rationale"):
            lines.append(f"  {item['rationale']}")
    lines += ["", "## Extracted fields", ""]
    for key, value in (review.get("fields") or {}).items():
        lines.append(f"- **{key}:** {value}")
    atomic_write_text(path, "\n".join(lines) + "\n")
    return path


def review_topic(topic_dir: Path, site_cfg: Dict[str, Any], global_cfg: Dict[str, Any], args: argparse.Namespace) -> Dict[str, int]:
    topic = load_topic(topic_dir)
    topic_id = str(topic["id"])
    queue = load_queue(topic_dir)
    max_papers = args.limit or int(site_cfg["review"].get("max_papers_per_run", 10))
    delay = float(site_cfg["review"].get("delay_seconds", 1))
    max_chars = int(site_cfg["review"].get("max_text_chars", 30000))
    timeout = int(site_cfg["review"].get("timeout_seconds", 600))
    agent = str(site_cfg["review"].get("agent") or "research-paper-reviewer")
    model = str(site_cfg["review"].get("model") or "")
    screen_cfg = site_cfg["review"].get("abstract_screen") or {}
    screen_enabled = bool(screen_cfg.get("enabled", True))
    screen_agent = str(screen_cfg.get("agent") or "research-paper-screener")
    screen_model = str(screen_cfg.get("model") or model)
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

    for paper in queue:
        status = str(paper.get("status") or "new")
        if status in {"accepted_for_human_review", "desk_rejected"}:
            key = str(paper.get("key") or "")
            resolve_matching(paper=key, kind="review_failed")
            resolve_matching(paper=key, kind="missing_source")

    candidates = []
    for paper in queue:
        status = str(paper.get("status") or "new")
        if args.paper and paper.get("key") != args.paper:
            continue
        if status in REVIEWABLE or (args.force and status in {"accepted_for_human_review", "desk_rejected"}):
            candidates.append(paper)
    candidates = candidates[:max_papers]

    for paper in candidates:
        key = str(paper.get("key") or "")
        abstract_raw = str(paper.get("abstract") or "").strip()
        abstract_text = head_tail_text(abstract_raw, max_abstract_chars) if abstract_raw else ""
        screen = None
        if screen_enabled and len(abstract_text) >= min_abstract_chars:
            cached = paper.get("abstract_screen") if isinstance(paper.get("abstract_screen"), dict) else {}
            if not args.force and cached.get("abstract_hash") == abstract_hash(abstract_raw):
                screen = cached
            else:
                payload = build_screen_payload(topic, global_cfg, paper, abstract_text)
                instructions = (
                    "Screen the paper abstract in the JSON payload below. Return only the JSON object "
                    "described in your system prompt. Include every filter id exactly once. "
                    "Do not use any tools.\n\n"
                    + json.dumps(payload, ensure_ascii=False)
                )
                if args.dry_run:
                    print(f"[dry-run] would abstract-screen {key} ({len(abstract_text)} chars)")
                else:
                    try:
                        output = run_opencode(screen_agent, instructions, timeout=timeout, model=screen_model)
                        raw = extract_json_object(output)
                        screen = validate_screen(raw, payload["filters"])
                        screen["abstract_hash"] = abstract_hash(abstract_raw)
                        paper["abstract_screen"] = screen
                        paper["updated_at"] = now_iso()
                        counts["abstract_screened"] += 1
                        write_log("review", f"abstract screen for {key} in {topic_id}: {screen['decision']}")
                    except Exception as exc:  # noqa: BLE001 - external process boundary
                        write_log("review", f"abstract screen failed for {key} in {topic_id}: {str(exc)[:1000]}")
            if screen and screen.get("decision") == "desk_rejected":
                paper["status"] = "desk_rejected"
                paper["source_state"] = "abstract"
                paper["review"] = screen_as_review(screen)
                paper["review_stage"] = "abstract"
                paper["updated_at"] = now_iso()
                paper.setdefault("human", {"status": "unreviewed", "commentary": ""})
                resolve_matching(paper=key)
                path = write_review_card(topic_dir, paper)
                paper["review_file"] = str(path.relative_to(topic_dir))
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
        if not text and topic.get("allow_abstract_review") and paper.get("abstract"):
            text = str(paper.get("abstract"))
            source_state = "abstract"
        if not text:
            paper["status"] = "needs_source"
            paper["updated_at"] = now_iso()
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
        instructions = (
            "Review the paper in the JSON payload below. Return only the JSON object "
            "described in your system prompt. Include every filter id exactly once and "
            "every field id exactly once. Do not use any tools.\n\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        if args.dry_run:
            print(f"[dry-run] would review {key} ({len(text)} chars, source={source_state})")
            counts["reviewed"] += 1
            continue
        try:
            output = run_opencode(agent, instructions, timeout=timeout, model=model)
            raw = extract_json_object(output)
            review = validate_review(raw, filters, fields)
        except Exception as exc:  # noqa: BLE001 - external process boundary
            paper["status"] = "error"
            paper["updated_at"] = now_iso()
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

        paper["review"] = review
        paper["review_stage"] = review["stage"]
        paper["status"] = review["decision"]
        paper["updated_at"] = now_iso()
        paper.setdefault("human", {"status": "unreviewed", "commentary": ""})
        resolve_matching(paper=key)
        path = write_review_card(topic_dir, paper)
        paper["review_file"] = str(path.relative_to(topic_dir))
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
    parser.add_argument("--paper", help="Only review this paper key")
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
        render_file()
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
        counts = review_topic(topic_dir, site_cfg, global_cfg, args)
        for key, value in counts.items():
            totals[key] += value
        print(
            f"{topic_dir.name}: reviewed={counts['reviewed']} accepted={counts['accepted']} "
            f"rejected={counts['rejected']} abstract_rejected={counts['abstract_rejected']} "
            f"skipped={counts['skipped']} failed={counts['failed']}"
        )
    if not args.dry_run:
        render_file()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
