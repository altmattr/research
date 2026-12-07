#!/usr/bin/env python3
"""Abstract screening for queued papers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import llm
from common import (
    build_filters,
    extract_json_object,
    head_tail_text,
    load_screen_cache,
    now_iso,
    save_screen_cache,
    stable_id,
    write_log,
)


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


def screen_paper(
    topic_dir: Path,
    topic: Dict[str, Any],
    global_cfg: Dict[str, Any],
    paper: Dict[str, Any],
    *,
    agent: str = "",
    model: str = "",
    profile: Optional[Dict[str, Any]] = None,
    timeout: int,
    force: bool = False,
    dry_run: bool = False,
    min_abstract_chars: int = 200,
    max_abstract_chars: int = 5000,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    key = str(paper.get("key") or "")
    topic_id = str(topic["id"])
    abstract_raw = str(paper.get("abstract") or "").strip()
    abstract_text = head_tail_text(abstract_raw, max_abstract_chars) if abstract_raw else ""
    if len(abstract_text) < min_abstract_chars:
        return None, False

    cached = load_screen_cache(topic_dir, paper)
    if not force and cached.get("abstract_hash") == abstract_hash(abstract_raw):
        return cached, False

    payload = build_screen_payload(topic, global_cfg, paper, abstract_text)
    if dry_run:
        print(f"[dry-run] would abstract-screen {key} ({len(abstract_text)} chars)")
        return None, False

    try:
        output = llm.run_agent("screen", agent, payload, timeout=timeout, model=model, profile=profile, guidance_text=topic.get("specific_guidance", ""))
        raw = extract_json_object(output)
        screen = validate_screen(raw, payload["filters"])
        screen["abstract_hash"] = abstract_hash(abstract_raw)
        screen["model"] = model or "unknown"
        if profile:
            screen["profile"] = profile.get("name") or ""
        save_screen_cache(topic_dir, paper, screen)
        write_log("review", f"abstract screen for {key} in {topic_id}: {screen['decision']}")
        return screen, True
    except Exception as exc:  # noqa: BLE001 - external process boundary
        write_log("review", f"abstract screen failed for {key} in {topic_id}: {str(exc)[:1000]}")
        return None, False
