#!/usr/bin/env python3
"""Shared helpers for the research landscape generator.

Storage, per topic (`topics/<topic>/`):

  topic.yaml           search terms, venues, filters, fields
  guidance.md          the researcher's guidance
  papers/<id>.json     paper metadata from discovery
  reviews/<id>.md      the agent's review: the source of truth for decisions
  cache/<id>.txt|pdf   fetched full text (git-ignored, disposable)
  cache/<id>.missing   the last automatic fetch found no full text

Everything else is derived: a paper is pending until it has a final review,
and it needs a source (a human download) when it needs full text, none is
cached, and an automatic fetch has already failed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[1]
LIBRARY = PROJECT_ROOT / "library"

DEFAULT_SITE_CONFIG = {
    "site": {
        "title": "Research Landscape",
        "description": "Living research landscapes, one page per research question.",
        "output_dir": "site",
        "contact_email": "",
    },
    "discovery": {
        "timeout_seconds": 30,
        "retries": 2,
        "max_results_per_term": 200,
    },
    "review": {
        "max_papers_per_run": 10,
        "min_abstract_chars": 200,
        "max_abstract_chars": 5000,
    },
    "narrative": {
        "max_papers": 30,
    },
}


class ConfigError(RuntimeError):
    """Raised when a project configuration file is invalid."""


# ---------------------------------------------------------------- files


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def load_yaml(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return default if data is None else data


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    text = path.read_text(encoding="utf-8")
    return json.loads(text) if text.strip() else default


def atomic_write_text(path: Path, text: str) -> None:
    ensure_dir(path.parent)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def atomic_write_json(path: Path, data: Any) -> None:
    atomic_write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def rel(path: Path) -> str:
    """Path relative to the project root when possible, for printing."""
    try:
        return path.resolve().relative_to(PROJECT_ROOT).as_posix()
    except ValueError:
        return str(path)


# ---------------------------------------------------------------- config


def _deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        out[key] = _deep_merge(out[key], value) if isinstance(value, dict) and isinstance(out.get(key), dict) else value
    return out


def load_site_config() -> Dict[str, Any]:
    return _deep_merge(DEFAULT_SITE_CONFIG, load_yaml(PROJECT_ROOT / "config" / "site.yaml", {}) or {})


def load_global_config() -> Dict[str, Any]:
    data = load_yaml(PROJECT_ROOT / "config" / "global.yaml", {}) or {}
    for key in ("fields", "filters"):
        if not isinstance(data.get(key), list):
            raise ConfigError(f"config/global.yaml must contain a '{key}' list")
    return data


def iter_topic_dirs() -> List[Path]:
    root = PROJECT_ROOT / "topics"
    return sorted(p for p in root.iterdir() if (p / "topic.yaml").exists()) if root.exists() else []


def get_topic_dir(topic_id: str) -> Path:
    path = PROJECT_ROOT / "topics" / topic_id
    if not (path / "topic.yaml").exists():
        raise ConfigError(f"Unknown topic: {topic_id}")
    return path


def load_topic(topic_dir: Path) -> Dict[str, Any]:
    data = load_yaml(topic_dir / "topic.yaml", None)
    if not isinstance(data, dict):
        raise ConfigError(f"{topic_dir / 'topic.yaml'} must contain a mapping")
    data.setdefault("id", topic_dir.name)
    data.setdefault("title", data["id"].replace("-", " ").title())
    for key in ("search_terms", "preferred_venues", "topic_filters", "topic_fields", "subquestions"):
        data[key] = data.get(key) or []
    guidance = topic_dir / "guidance.md"
    data["guidance"] = guidance.read_text(encoding="utf-8").strip() if guidance.exists() else ""
    return data


def _substitute(text: str, **values: Any) -> str:
    return re.sub(r"\{\{\s*(\w+)\s*\}\}", lambda m: str(values.get(m.group(1), m.group(0))), text)


def build_filters(topic: Dict[str, Any], global_cfg: Dict[str, Any]) -> List[Dict[str, str]]:
    """Global filters followed by the topic's own `topic_filters`."""
    name = str(topic.get("title") or topic.get("id"))
    return [
        {
            "id": str(item.get("id")),
            "question": _substitute(str(item.get("question") or ""), topic=name),
            "instruction": str(item.get("instruction") or ""),
        }
        for item in list(global_cfg.get("filters") or []) + list(topic["topic_filters"])
    ]


def build_fields(topic: Dict[str, Any], global_cfg: Dict[str, Any]) -> List[Dict[str, str]]:
    """Global core fields followed by the topic's own `topic_fields`."""
    out: List[Dict[str, str]] = []
    seen = set()
    for item in list(global_cfg.get("fields") or []) + list(topic["topic_fields"]):
        field_id = str(item.get("id") or "").strip()
        if field_id and field_id not in seen:
            seen.add(field_id)
            out.append({"id": field_id, "label": str(item.get("label") or field_id), "instruction": str(item.get("instruction") or "")})
    return out


def topic_indexes(topic: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Index declarations from topic.yaml (`indexes:`); empty for most topics."""
    return [
        {
            "id": str(item["id"]),
            "file": str(item.get("file") or f"{item['id']}.yaml"),
            "question": str(item.get("question") or ""),
            "values": [str(value) for value in item.get("values") or []],
        }
        for item in topic.get("indexes") or []
        if item.get("id")
    ]


# ---------------------------------------------------------------- papers


def normalize_title(value: str) -> str:
    value = re.sub(r"[^a-z0-9\s]", " ", (value or "").lower())
    return re.sub(r"\s+", " ", value).strip()


def canonical_key(paper: Dict[str, Any]) -> str:
    doi = str(paper.get("doi") or "").strip().lower()
    if doi:
        return f"doi:{doi}"
    for field in ("source_id", "openalex_id"):
        value = str(paper.get(field) or "").strip()
        if value:
            return f"{field}:{value.lower()}"
    return f"title:{normalize_title(str(paper.get('title') or ''))}|year:{paper.get('year') or 'unknown'}"


def paper_id(value: Any) -> str:
    if isinstance(value, dict):
        if value.get("paper_id"):
            return str(value["paper_id"])
        value = value.get("key") or canonical_key(value)
    return hashlib.sha1(str(value or "").encode("utf-8")).hexdigest()[:12]


def paper_path(topic_dir: Path, value: Any) -> Path:
    return topic_dir / "papers" / f"{paper_id(value)}.json"


def review_path(topic_dir: Path, value: Any) -> Path:
    return topic_dir / "reviews" / f"{paper_id(value)}.md"


def text_path(topic_dir: Path, value: Any) -> Path:
    return topic_dir / "cache" / f"{paper_id(value)}.txt"


def cached_pdf_path(topic_dir: Path, value: Any) -> Path:
    return topic_dir / "cache" / f"{paper_id(value)}.pdf"


def missing_marker(topic_dir: Path, value: Any) -> Path:
    return topic_dir / "cache" / f"{paper_id(value)}.missing"


def library_pdf_path(value: Any) -> Path:
    """A PDF downloaded by hand: kept in git, shared by every topic."""
    return LIBRARY / f"{paper_id(value)}.pdf"


def has_text(topic_dir: Path, value: Any) -> bool:
    path = text_path(topic_dir, value)
    return path.exists() and path.stat().st_size > 200


def load_papers(topic_dir: Path) -> List[Dict[str, Any]]:
    """Every paper in the topic, oldest discovery first."""
    papers = []
    for path in sorted((topic_dir / "papers").glob("*.json")):
        data = load_json(path, None)
        if isinstance(data, dict):
            data.setdefault("paper_id", path.stem)
            papers.append(data)
    papers.sort(key=lambda paper: str(paper.get("discovered_at") or ""))
    return papers


def save_paper(topic_dir: Path, paper: Dict[str, Any]) -> None:
    paper["paper_id"] = paper_id(paper)
    atomic_write_json(paper_path(topic_dir, paper), paper)


def find_paper(papers: List[Dict[str, Any]], value: str) -> Optional[Dict[str, Any]]:
    return next((p for p in papers if value in {str(p.get("paper_id") or ""), str(p.get("key") or "")}), None)


def venue_shortener(venues: List[Dict[str, Any]]):
    """Short display name for a paper's venue: the topic's configured `short`
    (matched by OpenAlex source id, then by name), else an acronym in trailing
    brackets, else the name itself."""
    by_name = {normalize_title(str(v.get("name") or "")): str(v["short"]) for v in venues if v.get("short")}
    by_id = {str(i): str(v["short"]) for v in venues if v.get("short") for i in v.get("openalex_ids") or []}

    def short(venue: str, venue_id: str = "") -> str:
        venue = str(venue or "").strip()
        found = by_id.get(str(venue_id or "")) or by_name.get(normalize_title(venue))
        if found:
            return found
        bracket = re.search(r"\(([A-Za-z][A-Za-z0-9&.+\- ]{1,15})\)\s*$", venue)
        return bracket.group(1) if bracket else venue

    return short


# ---------------------------------------------------------------- reviews

REVIEW_SCHEMA = 3
FINAL_DECISIONS = {"accepted_for_human_review", "desk_rejected"}
ANSWERS = {"yes", "no", "uncertain"}
FRONT_MATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)
SECTION_RE = re.compile(r"(?m)^#[ \t]+(.+?)[ \t]*$")


def derive_decision(stage: str, filters: Dict[str, Any]) -> str:
    """Any "no" desk-rejects. An abstract-stage review with no "no" has only
    passed screening and still needs a full-text review. A file with a missing
    or malformed answer is "invalid": the paper stays pending until it is fixed."""
    answers = [str(item.get("answer", "")).lower() if isinstance(item, dict) else "" for item in filters.values()]
    if not answers or any(answer not in ANSWERS for answer in answers):
        return "invalid"
    if "no" in answers:
        return "desk_rejected"
    return "screen_passed" if stage == "abstract" else "accepted_for_human_review"


def top_level_sections(body: str) -> Dict[str, str]:
    """Split Markdown into `# Heading` sections (lower-cased heading -> text)."""
    matches = list(SECTION_RE.finditer(body or ""))
    return {
        match.group(1).strip().lower(): body[match.end() : matches[i + 1].start() if i + 1 < len(matches) else len(body)].strip()
        for i, match in enumerate(matches)
    }


def strip_comments(text: str) -> str:
    return re.sub(r"(?s)<!--.*?-->", "", text or "").strip()


def load_review_record(topic_dir: Path, value: Any) -> Optional[Dict[str, Any]]:
    """The parsed review file (see scripts/review.md), or None."""
    path = review_path(topic_dir, value)
    if not path.exists():
        return None
    match = FRONT_MATTER_RE.match(path.read_text(encoding="utf-8", errors="replace"))
    if not match:
        return None
    try:
        meta = yaml.safe_load(match.group(1))
    except yaml.YAMLError:
        return None
    if not isinstance(meta, dict) or not isinstance(meta.get("filters"), dict):
        return None
    sections = top_level_sections(match.group(2))
    stage = str(meta.get("stage") or "full_text")
    fields = meta.get("fields") if isinstance(meta.get("fields"), dict) else {}
    record = dict(meta)
    record.update(
        {
            "stage": stage,
            "decision": derive_decision(stage, meta["filters"]),
            "filters": [
                {
                    "id": str(key),
                    "answer": str(item.get("answer", "")).lower() if isinstance(item, dict) else "",
                    "rationale": str(item.get("rationale", "")).strip() if isinstance(item, dict) else "",
                }
                for key, item in meta["filters"].items()
            ],
            "fields": {str(k): "" if v is None else str(v).strip() for k, v in fields.items()},
            "indexes": meta.get("indexes") if isinstance(meta.get("indexes"), dict) else {},
            "summary": sections.get("summary", ""),
            "review": sections.get("review", ""),
            "human": strip_comments(sections.get("human review", "")),
            "review_file": path.relative_to(topic_dir).as_posix(),
        }
    )
    return record


# ---------------------------------------------------------------- derived status


def needs_full_text(paper: Dict[str, Any], review: Optional[Dict[str, Any]], site_cfg: Dict[str, Any]) -> bool:
    """A pending paper needs full text once its abstract has passed screening,
    or straight away if there is no usable abstract to screen."""
    if review is not None:
        return review["decision"] == "screen_passed" or review["stage"] == "full_text"
    return len(str(paper.get("abstract") or "").strip()) < int(site_cfg["review"]["min_abstract_chars"])


def paper_status(topic_dir: Path, paper: Dict[str, Any], site_cfg: Dict[str, Any]) -> Dict[str, Any]:
    """{review, decision, pending, needs_text, needs_source} for one paper.
    needs_source means a human download: the worklist tried and failed."""
    review = load_review_record(topic_dir, paper)
    decision = review["decision"] if review else ""
    pending = decision not in FINAL_DECISIONS
    needs_text = pending and needs_full_text(paper, review, site_cfg)
    return {
        "review": review,
        "decision": decision,
        "pending": pending,
        "needs_text": needs_text,
        "needs_source": needs_text and missing_marker(topic_dir, paper).exists()
        and not has_text(topic_dir, paper) and not library_pdf_path(paper).is_file(),
    }


# ---------------------------------------------------------------- rendering


def render_markdown(text: str) -> str:
    import markdown

    text = strip_comments(text)
    return markdown.markdown(text, extensions=["fenced_code", "tables", "sane_lists"], output_format="html5") if text else ""


def head_tail_text(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    head = max(1, int(max_chars * 0.65))
    return text[:head] + "\n\n[... middle omitted ...]\n\n" + text[-max(1, max_chars - head):]
