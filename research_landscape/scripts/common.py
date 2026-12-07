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
        "agent": "review",
        "profile": "",
        "max_papers_per_run": 10,
        "delay_seconds": 1,
        "prompt_version": "1",
        "max_text_chars": 15000,
        "timeout_seconds": 600,
        "model": "",
        "abstract_screen": {
            "enabled": True,
            "agent": "screen",
            "profile": "",
            "model": "",
            "min_abstract_chars": 200,
            "max_abstract_chars": 5000,
        },
    },
    "narrative": {
        "agent": "summarise",
        "profile": "",
        "model": "",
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


def load_env_file(path: Optional[Path] = None) -> Dict[str, str]:
    """Load simple KEY=VALUE pairs without overriding the real environment."""
    env_path = path or PROJECT_ROOT / ".env"
    if not env_path.exists():
        return {}
    loaded: Dict[str, str] = {}
    for raw_line in env_path.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        key, separator, value = line.partition("=")
        key = key.strip()
        value = value.strip()
        if not separator or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            continue
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            quote = value[0]
            value = value[1:-1]
            if quote == '"':
                value = (
                    value.replace("\\n", "\n")
                    .replace("\\r", "\r")
                    .replace("\\t", "\t")
                    .replace('\\"', '"')
                    .replace("\\\\", "\\")
                )
        else:
            value = value.split(" #", 1)[0].strip()
        loaded[key] = value
        os.environ.setdefault(key, value)
    return loaded


ENV_FILE = PROJECT_ROOT / ".env"
load_env_file(ENV_FILE)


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
    guidance_path = topic_dir / "guidance.md"
    if guidance_path.exists():
        guidance = guidance_path.read_text(encoding="utf-8", errors="replace").strip()
        if guidance:
            data["specific_guidance"] = guidance
    data.setdefault("display_fields", [])
    return data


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


PAPER_ID_LENGTH = 12
HUMAN_REVIEW_PLACEHOLDER = (
    "<!-- Freeform notes. This section is preserved when the auto review is regenerated, "
    "and takes precedence in the narrative. -->"
)


def paper_id(value: Any) -> str:
    if isinstance(value, dict):
        existing = str(value.get("paper_id") or "").strip()
        if existing:
            return existing
        key = str(value.get("key") or canonical_key(value))
    else:
        key = str(value or "")
    return stable_id(key, length=PAPER_ID_LENGTH)


def papers_dir(topic_dir: Path) -> Path:
    return topic_dir / "papers"


def paper_path(topic_dir: Path, value: Any) -> Path:
    return papers_dir(topic_dir) / f"{paper_id(value)}.json"


def review_path(topic_dir: Path, value: Any) -> Path:
    return topic_dir / "reviews" / f"{paper_id(value)}.md"


def screen_path(topic_dir: Path, value: Any) -> Path:
    return topic_dir / "cache" / f"{paper_id(value)}.screen.json"


def load_papers(topic_dir: Path) -> List[Dict[str, Any]]:
    folder = papers_dir(topic_dir)
    if not folder.exists():
        return []
    papers: List[Dict[str, Any]] = []
    for path in sorted(folder.glob("*.json")):
        data = load_json(path, None)
        if not isinstance(data, dict):
            continue
        data.setdefault("paper_id", path.stem)
        data.setdefault("key", "")
        papers.append(data)
    return papers


def save_paper(topic_dir: Path, paper: Dict[str, Any]) -> Path:
    paper["paper_id"] = paper_id(paper)
    path = paper_path(topic_dir, paper)
    atomic_write_json(path, paper)
    return path


def find_paper(papers: List[Dict[str, Any]], value: str) -> Optional[Dict[str, Any]]:
    needle = str(value or "").strip()
    if not needle:
        return None
    for paper in papers:
        if needle in {str(paper.get("paper_id") or ""), str(paper.get("key") or "")}:
            return paper
    return None


def load_queue(topic_dir: Path) -> List[Dict[str, Any]]:
    data = load_json(topic_dir / "queue.json", [])
    return data if isinstance(data, list) else []


def save_queue(topic_dir: Path, queue: List[Dict[str, Any]]) -> None:
    atomic_write_json(topic_dir / "queue.json", queue)


def queue_entry(queue: List[Dict[str, Any]], value: Any) -> Optional[Dict[str, Any]]:
    pid = paper_id(value)
    return next((item for item in queue if item.get("paper_id") == pid), None)


def enqueue(
    queue: List[Dict[str, Any]],
    value: Any,
    *,
    action: str = "review",
    reason: str = "new",
    error: str = "",
) -> Dict[str, Any]:
    pid = paper_id(value)
    entry = queue_entry(queue, value)
    if entry is None:
        entry = {
            "paper_id": pid,
            "action": action,
            "reason": reason,
            "attempts": 0,
            "last_error": "",
            "added_at": now_iso(),
        }
        queue.append(entry)
    entry["action"] = action
    entry["reason"] = reason
    entry["last_error"] = error
    entry["updated_at"] = now_iso()
    return entry


def dequeue(queue: List[Dict[str, Any]], value: Any) -> bool:
    pid = paper_id(value)
    before = len(queue)
    queue[:] = [item for item in queue if item.get("paper_id") != pid]
    return len(queue) != before


def strip_human_placeholder(text: str) -> str:
    return re.sub(r"(?s)<!--.*?-->", "", text or "").strip()


FRONT_MATTER_RE = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)
AUTO_REVIEW_RE = re.compile(r"(?m)^#\s+Auto Review\s*$")
HUMAN_REVIEW_RE = re.compile(r"(?m)^#\s+Human Review\s*$")


def parse_review_document(text: str) -> Dict[str, Any]:
    meta: Dict[str, Any] = {}
    body = text or ""
    match = FRONT_MATTER_RE.match(body)
    if match:
        try:
            parsed = yaml.safe_load(match.group(1))
            if isinstance(parsed, dict):
                meta = parsed
        except Exception:
            meta = {}
        body = match.group(2)
    auto_match = AUTO_REVIEW_RE.search(body)
    human_match = HUMAN_REVIEW_RE.search(body)
    auto = ""
    human = ""
    if auto_match:
        end = human_match.start() if human_match and human_match.start() > auto_match.end() else len(body)
        auto = body[auto_match.end() : end].strip()
    if human_match:
        human = body[human_match.end() :].strip()
    return {
        "meta": meta,
        "auto": auto,
        "human": human,
        "human_text": strip_human_placeholder(human),
    }


def _markdown_section(text: str, heading: str, next_heading: Optional[str]) -> str:
    end = rf"(?=^##[ \t]+{re.escape(next_heading)}[ \t]*$|\Z)" if next_heading else r"\Z"
    match = re.search(
        rf"(?ms)^##[ \t]+{re.escape(heading)}[ \t]*$\n?(.*?){end}",
        text or "",
    )
    return match.group(1).strip() if match else ""


def parse_auto_review(text: str) -> Dict[str, Any]:
    summary = _markdown_section(text, "Summary", "Filters")
    if summary == "(none)":
        summary = ""
    filter_text = _markdown_section(text, "Filters", "Extracted fields")
    field_text = _markdown_section(text, "Extracted fields", None)

    filters: List[Dict[str, str]] = []
    current: Optional[Dict[str, str]] = None
    for raw in filter_text.splitlines():
        line = raw.rstrip()
        match = re.match(r"^-\s+\*\*(YES|NO|UNCERTAIN)\*\*\s*(?:\[([^\]]+)\]\s*)?(.*)$", line, re.I)
        if match:
            current = {
                "id": (match.group(2) or "").strip(),
                "question": match.group(3).strip(),
                "answer": match.group(1).lower(),
                "rationale": "",
            }
            filters.append(current)
        elif current is not None and line.startswith("  "):
            piece = line.strip()
            if piece:
                current["rationale"] = (current["rationale"] + "\n" + piece).strip()

    fields: Dict[str, str] = {}
    current_field: Optional[str] = None
    for raw in field_text.splitlines():
        line = raw.rstrip()
        match = re.match(r"^-\s+\*\*(.+?):\*\*\s*(.*)$", line)
        if match:
            current_field = match.group(1).strip()
            fields[current_field] = match.group(2).strip()
        elif current_field is not None and line.strip():
            fields[current_field] = (fields[current_field] + "\n" + line.strip()).strip()

    return {"summary": summary, "filters": filters, "fields": fields}


def load_review_record(topic_dir: Path, value: Any) -> Optional[Dict[str, Any]]:
    path = review_path(topic_dir, value)
    if not path.exists():
        return None
    doc = parse_review_document(path.read_text(encoding="utf-8", errors="replace"))
    meta = dict(doc["meta"])
    if not meta:
        return None
    parsed = parse_auto_review(doc["auto"])
    if parsed["summary"]:
        meta["summary"] = parsed["summary"]
    if parsed["filters"]:
        meta["filters"] = parsed["filters"]
    if parsed["fields"]:
        meta["fields"] = parsed["fields"]
    meta.setdefault("summary", "")
    meta.setdefault("filters", [])
    meta.setdefault("fields", {})
    meta["failed_filters"] = [item.get("id") for item in meta["filters"] if item.get("answer") == "no"]
    meta["uncertain_filters"] = [item.get("id") for item in meta["filters"] if item.get("answer") == "uncertain"]
    meta["human"] = doc["human_text"]
    meta["human_raw"] = doc["human"]
    meta["auto"] = doc["auto"]
    meta["review_file"] = path.relative_to(topic_dir).as_posix()
    return meta


def render_auto_review(paper: Dict[str, Any], review: Dict[str, Any]) -> str:
    lines = [
        f"**{paper.get('title') or paper.get('key') or 'Untitled'}**",
        "",
        f"- **Decision:** {review.get('decision', '')}",
        f"- **Stage:** {review.get('stage') or 'full_text'}",
        f"- **Confidence:** {review.get('confidence', '')}",
        f"- **Model:** {review.get('model') or 'unknown'}",
    ]
    if review.get("agent_profile"):
        lines.append(f"- **Agent profile:** {review['agent_profile']}")
    lines += [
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
        filter_id = f"[{item.get('id')}] " if item.get("id") else ""
        lines.append(f"- **{str(item.get('answer', '')).upper()}** {filter_id}{item.get('question', '')}")
        if item.get("rationale"):
            lines.extend(f"  {line}" for line in str(item["rationale"]).splitlines())
    lines += ["", "## Extracted fields", ""]
    for key, value in (review.get("fields") or {}).items():
        lines.append(f"- **{key}:** {value}")
    return "\n".join(lines).rstrip() + "\n"


def write_review_record(
    topic_dir: Path,
    paper: Dict[str, Any],
    review: Dict[str, Any],
    *,
    model: str = "",
    human_override: Optional[str] = None,
) -> Path:
    path = review_path(topic_dir, paper)
    previous = parse_review_document(path.read_text(encoding="utf-8", errors="replace")) if path.exists() else {}
    if human_override is not None:
        human = human_override
    else:
        human = str(previous.get("human") or "")
    if not human.strip():
        human = HUMAN_REVIEW_PLACEHOLDER

    content = dict(review)
    content["model"] = str(content.get("model") or model or "unknown")
    content["reviewed_at"] = content.get("reviewed_at") or now_iso()
    content.setdefault("stage", "full_text")
    content.setdefault("summary", "")
    content.setdefault("filters", [])
    content.setdefault("fields", {})
    stored: Dict[str, Any] = {
        "schema_version": 2,
        "paper_id": paper_id(paper),
        "paper_key": str(paper.get("key") or ""),
        "title": str(paper.get("title") or ""),
        "year": paper.get("year"),
        "venue": paper.get("venue"),
        "doi": paper.get("doi"),
        "url": paper.get("url"),
        "decision": content.get("decision", ""),
        "stage": content.get("stage"),
        "confidence": content.get("confidence", ""),
        "model_decision": content.get("model_decision", ""),
        "model": content["model"],
        "reviewed_at": content["reviewed_at"],
    }
    front_matter = yaml.safe_dump(stored, allow_unicode=True, sort_keys=False).strip()
    text = (
        "---\n"
        f"{front_matter}\n"
        "---\n\n"
        "# Auto Review\n\n"
        f"{render_auto_review(paper, content)}"
        "\n# Human Review\n\n"
        f"{human.strip()}\n"
    )
    atomic_write_text(path, text)
    return path


def load_screen_cache(topic_dir: Path, value: Any) -> Dict[str, Any]:
    data = load_json(screen_path(topic_dir, value), {})
    return data if isinstance(data, dict) else {}


def save_screen_cache(topic_dir: Path, value: Any, screen: Dict[str, Any]) -> None:
    atomic_write_json(screen_path(topic_dir, value), screen)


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

        blocks = []
        for block in re.split(r"\n\s*\n", text.strip()):
            lines = [line for line in block.splitlines() if line.strip()]
            if lines and all(re.match(r"^\s*[-*+]\s+", line) for line in lines):
                items = [re.sub(r"^\s*[-*+]\s+", "", line) for line in lines]
                blocks.append("<ul>\n" + "\n".join(f"<li>{html.escape(item)}</li>" for item in items) + "\n</ul>")
            elif lines and all(re.match(r"^\s*\d+[.)]\s+", line) for line in lines):
                items = [re.sub(r"^\s*\d+[.)]\s+", "", line) for line in lines]
                blocks.append("<ol>\n" + "\n".join(f"<li>{html.escape(item)}</li>" for item in items) + "\n</ol>")
            else:
                blocks.append(f"<p>{html.escape(block).replace(chr(10), '<br>')}</p>")
        return "\n".join(blocks)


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
