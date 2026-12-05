"""Manual and BibTeX discovery provider."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Dict, List

from common import PROJECT_ROOT, load_json
from providers import clean_text, venue_matches


def _parse_bib(text: str) -> List[Dict[str, Any]]:
    entries: List[Dict[str, Any]] = []
    for match in re.finditer(r"@(\w+)\s*\{\s*([^,]+),", text):
        entry_type = match.group(1).lower()
        key = match.group(2).strip()
        start = match.end()
        depth = 1
        index = start
        while index < len(text) and depth:
            if text[index] == "{":
                depth += 1
            elif text[index] == "}":
                depth -= 1
            index += 1
        body = text[start : index - 1]
        fields: Dict[str, str] = {}
        for field_match in re.finditer(r"(\w+)\s*=\s*", body):
            name = field_match.group(1).lower()
            pos = field_match.end()
            if pos >= len(body):
                continue
            if body[pos] == "{":
                level = 1
                cursor = pos + 1
                while cursor < len(body) and level:
                    if body[cursor] == "{":
                        level += 1
                    elif body[cursor] == "}":
                        level -= 1
                    cursor += 1
                value = body[pos + 1 : cursor - 1]
            elif body[pos] == '"':
                cursor = body.find('"', pos + 1)
                if cursor < 0:
                    continue
                value = body[pos + 1 : cursor]
            else:
                cursor = body.find(",", pos)
                cursor = len(body) if cursor < 0 else cursor
                value = body[pos:cursor]
            fields[name] = clean_text(value)
        authors = [
            part.strip()
            for part in re.split(r"\s+and\s+", fields.get("author", ""))
            if part.strip()
        ]
        year = fields.get("year") or fields.get("date", "")[:4]
        try:
            year_value: int | None = int(year) if year else None
        except ValueError:
            year_value = None
        entries.append(
            {
                "source": "manual",
                "source_id": key,
                "title": fields.get("title", ""),
                "authors": authors,
                "year": year_value,
                "published_date": fields.get("date", ""),
                "venue": fields.get("journal") or fields.get("booktitle") or fields.get("publisher", ""),
                "doi": fields.get("doi", ""),
                "url": fields.get("url", ""),
                "pdf_url": fields.get("pdf", ""),
                "abstract": fields.get("abstract", ""),
                "entry_type": entry_type,
                "is_oa": bool(fields.get("pdf")),
            }
        )
    return entries


def search(
    topic: Dict[str, Any],
    cfg: Dict[str, Any],
    since_date: date,
    warnings: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    topic_dir = PROJECT_ROOT / "topics" / str(topic.get("id"))
    candidates: List[Dict[str, Any]] = []

    json_path = topic_dir / "manual_papers.json"
    data = load_json(json_path, [])
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("title"):
                paper = dict(item)
                paper.setdefault("source", "manual")
                paper.setdefault("source_id", paper.get("doi") or paper.get("url") or paper["title"])
                candidates.append(paper)

    for bib_path in sorted(topic_dir.glob("*.bib")):
        candidates.extend(_parse_bib(bib_path.read_text(encoding="utf-8", errors="replace")))

    preferred = list(topic.get("preferred_venues") or [])
    year_from = int(topic.get("year_from") or since_date.year)
    out: List[Dict[str, Any]] = []
    for paper in candidates:
        if preferred and paper.get("venue") and not venue_matches(paper["venue"], preferred):
            continue
        year = paper.get("year")
        if year and int(year) < year_from:
            continue
        out.append(paper)
    return out
