#!/usr/bin/env python3
"""Shared helpers for the research landscape generator."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

try:
    import yaml  # type: ignore
except Exception as exc:  # pragma: no cover - environment guard
    raise SystemExit("PyYAML is required. Install with: pip install pyyaml") from exc

PROJECT_ROOT = Path(__file__).resolve().parents[1]

DEFAULT_SITE_CONFIG = {
    "site": {
        "title": "Research Landscape",
        "description": "Living research landscapes, one page per research question.",
        "output_dir": "site",
        "contact_email": "",
    },
    "discovery": {
        "providers": ["openalex", "semantic_scholar", "crossref"],
        "timeout_seconds": 30,
        "retries": 2,
        "overlap_days": 14,
        "max_results_per_topic": 50,
        "user_agent": "research-landscape-generator/1.0",
    },
    "review": {
        "agent": "research-paper-reviewer",
        "max_papers_per_run": 10,
        "delay_seconds": 1,
        "prompt_version": "1",
        "max_text_chars": 15000,
        "timeout_seconds": 600,
        "model": "opencode/deepseek-v4.1-flash-free",
        "abstract_screen": {
            "enabled": True,
            "agent": "research-paper-screener",
            "model": "",
            "min_abstract_chars": 200,
            "max_abstract_chars": 5000,
        },
    },
    "narrative": {
        "agent": "research-landscape-writer",
        "model": "opencode/deepseek-v4.1-flash-free",
        "max_papers": 30,
        "stale_days": 30,
    },
}


class ConfigError(RuntimeError):
    """Raised when a project configuration file is invalid."""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def today_iso() -> str:
    return date.today().isoformat()


def ensure_dir(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    return path


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = deep_merge(out[key], value)
        else:
            out[key] = value
    return out


def load_yaml(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return default
    data = yaml.safe_load(text)
    return default if data is None else data


def load_json(path: Path, default: Any = None) -> Any:
    if not path.exists():
        return default
    text = path.read_text(encoding="utf-8")
    if not text.strip():
        return default
    return json.loads(text)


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


def atomic_write_yaml(path: Path, data: Any) -> None:
    atomic_write_text(path, yaml.safe_dump(data, allow_unicode=True, sort_keys=False))


def load_site_config() -> Dict[str, Any]:
    raw = load_yaml(PROJECT_ROOT / "config" / "site.yaml", {}) or {}
    return deep_merge(DEFAULT_SITE_CONFIG, raw)


def load_global_config() -> Dict[str, Any]:
    data = load_yaml(PROJECT_ROOT / "config" / "global.yaml", {}) or {}
    if not isinstance(data.get("fields"), list):
        raise ConfigError("config/global.yaml must contain a 'fields' list")
    if not isinstance(data.get("filters"), list):
        raise ConfigError("config/global.yaml must contain a 'filters' list")
    return data


def load_venues() -> Dict[str, Any]:
    data = load_yaml(PROJECT_ROOT / "config" / "venues.yaml", {}) or {}
    return data if isinstance(data, dict) else {}


def topics_dir() -> Path:
    return PROJECT_ROOT / "topics"


def iter_topic_dirs() -> List[Path]:
    root = topics_dir()
    if not root.exists():
        return []
    return sorted([p for p in root.iterdir() if p.is_dir() and (p / "topic.yaml").exists()])


def load_topic(topic_dir: Path) -> Dict[str, Any]:
    data = load_yaml(topic_dir / "topic.yaml", None)
    if not isinstance(data, dict):
        raise ConfigError(f"{topic_dir / 'topic.yaml'} must contain a mapping")
    data.setdefault("id", topic_dir.name)
    data.setdefault("title", data["id"].replace("-", " ").title())
    data.setdefault("providers", [])
    data.setdefault("preferred_venues", [])
    data.setdefault("search_terms", [])
    data.setdefault("topic_filters", [])
    data.setdefault("subquestions", [])
    if "specific_guidance" not in data and "important_questions" in data:
        data["specific_guidance"] = data["important_questions"]
    data.setdefault("specific_guidance", [])
    data.setdefault("display_fields", [])
    data.setdefault("allow_abstract_review", False)
    return data


def get_topic_dir(topic_id: str) -> Path:
    path = topics_dir() / topic_id
    if not (path / "topic.yaml").exists():
        raise ConfigError(f"Unknown topic: {topic_id}")
    return path


def slugify(value: str) -> str:
    value = value.lower().strip()
    value = re.sub(r"[^a-z0-9]+", "-", value)
    return value.strip("-") or "item"


def normalize_title(value: str) -> str:
    value = (value or "").lower()
    value = re.sub(r"[^a-z0-9\s]", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def canonical_key(paper: Dict[str, Any]) -> str:
    doi = str(paper.get("doi") or "").strip().lower()
    if doi:
        return f"doi:{doi}"
    for field in ("source_id", "openalex_id", "semantic_scholar_id", "arxiv_id"):
        value = str(paper.get(field) or "").strip()
        if value:
            return f"{field}:{value.lower()}"
    title = normalize_title(str(paper.get("title") or ""))
    year = paper.get("year") or "unknown"
    if title:
        return f"title:{title}|year:{year}"
    url = str(paper.get("url") or "").strip().lower()
    if url:
        return f"url:{url}"
    return "unknown:" + hashlib.sha1(json.dumps(paper, sort_keys=True).encode()).hexdigest()[:16]


def stable_id(*parts: Any, length: int = 12) -> str:
    raw = "|".join(str(part) for part in parts)
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:length]


def substitute(text: str, **values: Any) -> str:
    def repl(match: re.Match[str]) -> str:
        return str(values.get(match.group(1), match.group(0)))

    return re.sub(r"\{\{\s*([a-zA-Z0-9_]+)\s*\}\}", repl, text)


def render_markdown(text: str) -> str:
    if not text or not text.strip():
        return ""
    text = re.sub(r"(?s)<!--.*?-->", "", text).strip()
    if not text:
        return ""
    try:
        import markdown  # type: ignore

        return markdown.markdown(
            text,
            extensions=["fenced_code", "tables", "sane_lists"],
            output_format="html5",
        )
    except Exception:
        import html

        paragraphs = []
        for block in re.split(r"\n\s*\n", text.strip()):
            paragraphs.append(f"<p>{html.escape(block).replace(chr(10), '<br>')}</p>")
        return "\n".join(paragraphs)


def strip_code_fences(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def extract_json_object(text: str) -> Dict[str, Any]:
    """Extract the first complete JSON object from model output."""
    cleaned = strip_code_fences(text)
    try:
        data = json.loads(cleaned)
        if isinstance(data, dict):
            return data
    except json.JSONDecodeError:
        pass
    start = cleaned.find("{")
    if start < 0:
        raise ValueError("no JSON object found")
    depth = 0
    in_string = False
    escaped = False
    for index in range(start, len(cleaned)):
        char = cleaned[index]
        if in_string:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == '"':
                in_string = False
            continue
        if char == '"':
            in_string = True
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                candidate = cleaned[start : index + 1]
                data = json.loads(candidate)
                if isinstance(data, dict):
                    return data
                break
    raise ValueError("could not parse a JSON object")



def head_tail_text(text: str, max_chars: int) -> str:
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    head = max(1, int(max_chars * 0.65))
    tail = max(1, max_chars - head)
    return text[:head] + "\n\n[... middle omitted ...]\n\n" + text[-tail:]


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        return ""


def write_log(name: str, message: str) -> None:
    log_dir = PROJECT_ROOT / "state" / "logs"
    ensure_dir(log_dir)
    stamp = datetime.now().strftime("%Y-%m-%d")
    line = f"{now_iso()} {message}\n"
    with (log_dir / f"{name}-{stamp}.log").open("a", encoding="utf-8") as handle:
        handle.write(line)


def eprint(*args: Any) -> None:
    print(*args, file=sys.stderr)


def chunked(items: Iterable[Any], size: int) -> List[List[Any]]:
    chunk: List[Any] = []
    out: List[List[Any]] = []
    for item in items:
        chunk.append(item)
        if len(chunk) >= size:
            out.append(chunk)
            chunk = []
    if chunk:
        out.append(chunk)
    return out


def paper_label(paper: Dict[str, Any]) -> str:
    title = paper.get("title") or paper.get("key") or "Untitled"
    year = paper.get("year")
    return f"{title} ({year})" if year else str(title)


def as_list(value: Optional[Any]) -> List[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]
