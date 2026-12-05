"""OpenAlex discovery provider."""

from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional, Tuple

from common import PROJECT_ROOT, atomic_write_json, load_json, load_venues, normalize_title
from providers import ProviderError, clean_text, http_json, normalize_venue, venue_matches

API_ROOT = "https://api.openalex.org"
VENUE_CACHE = PROJECT_ROOT / "state" / "venue_cache.json"


def _abstract_from_index(index: Optional[Dict[str, List[int]]]) -> str:
    if not index:
        return ""
    positions: List[Tuple[int, str]] = []
    for word, offsets in index.items():
        for offset in offsets or []:
            positions.append((int(offset), word))
    positions.sort()
    return " ".join(word for _, word in positions)


def _explicit_venue_ids(preferred: List[str]) -> Dict[str, List[str]]:
    out: Dict[str, List[str]] = {}
    for item in load_venues().get("venues", []) or []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        norm = normalize_venue(name)
        if any(norm == normalize_venue(p) for p in preferred):
            out[name] = [str(value) for value in item.get("openalex_ids", []) or []]
    return out


def _resolve_venue(name: str, cfg: Dict[str, Any], cache: Dict[str, Any]) -> Optional[str]:
    norm = normalize_venue(name)
    if norm in cache:
        value = cache[norm]
        return str(value) if value else None
    params = {"search": name, "per-page": 5}
    mailto = (cfg.get("openalex") or {}).get("mailto") or cfg.get("mailto")
    if mailto:
        params["mailto"] = mailto
    try:
        data = http_json(
            f"{API_ROOT}/sources",
            params=params,
            timeout=int(cfg.get("timeout_seconds", 30)),
            retries=int(cfg.get("retries", 2)),
        )
    except ProviderError:
        cache[norm] = None
        return None
    results = data.get("results") or []
    chosen: Optional[str] = None
    for result in results:
        display = str(result.get("display_name") or "")
        if normalize_venue(display) == norm:
            chosen = str(result.get("id") or "")
            break
    if not chosen and results:
        chosen = str(results[0].get("id") or "")
    cache[norm] = chosen
    return chosen


def resolve_venues(
    preferred: List[str],
    cfg: Dict[str, Any],
    warnings: List[Dict[str, str]],
) -> List[str]:
    if not preferred:
        return []
    cache = load_json(VENUE_CACHE, {})
    if not isinstance(cache, dict):
        cache = {}
    explicit = _explicit_venue_ids(preferred)
    ids: List[str] = []
    for name in preferred:
        found = explicit.get(name) or []
        if found:
            ids.extend(found)
            continue
        resolved = _resolve_venue(name, cfg, cache)
        if resolved:
            ids.append(resolved)
        else:
            warnings.append(
                {
                    "kind": "unknown_venue",
                    "message": f"Could not resolve preferred venue for OpenAlex: {name}",
                    "action": "Add an OpenAlex source ID to config/venues.yaml or check the venue name.",
                }
            )
    atomic_write_json(VENUE_CACHE, cache)
    return sorted(set(ids))


def _parse_work(work: Dict[str, Any]) -> Dict[str, Any]:
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    open_access = work.get("open_access") or {}
    best_oa = work.get("best_oa_location") or {}
    authors = []
    for authorship in work.get("authorships") or []:
        author = authorship.get("author") or {}
        name = author.get("display_name") or authorship.get("raw_author_name")
        if name:
            authors.append(str(name))
    doi = str(work.get("doi") or "").replace("https://doi.org/", "").strip()
    url = str(work.get("doi") or location.get("landing_page_url") or work.get("id") or "")
    pdf_url = str(best_oa.get("pdf_url") or location.get("pdf_url") or "")
    venue = str(source.get("display_name") or "")
    return {
        "source": "openalex",
        "source_id": str(work.get("id") or "").replace("https://openalex.org/", ""),
        "openalex_id": str(work.get("id") or "").replace("https://openalex.org/", ""),
        "title": clean_text(work.get("title")) or clean_text(work.get("display_name")),
        "authors": authors,
        "year": work.get("publication_year"),
        "published_date": work.get("publication_date") or "",
        "venue": venue,
        "doi": doi,
        "url": url,
        "pdf_url": pdf_url,
        "abstract": _abstract_from_index(work.get("abstract_inverted_index")),
        "is_oa": bool(open_access.get("is_oa")),
    }


def search(
    topic: Dict[str, Any],
    cfg: Dict[str, Any],
    since_date: date,
    warnings: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    preferred = list(topic.get("preferred_venues") or [])
    venue_ids = resolve_venues(preferred, cfg, warnings)
    mailto = (cfg.get("openalex") or {}).get("mailto") or cfg.get("mailto") or ""
    per_page = int((cfg.get("openalex") or {}).get("per_page", 50))
    limit = int(cfg.get("max_results_per_topic", 50))
    year_from = int(topic.get("year_from") or since_date.year)
    start = max(since_date, date(year_from, 1, 1))
    filters = [f"from_publication_date:{start.isoformat()}"]
    year_to = topic.get("year_to")
    if year_to:
        filters.append(f"to_publication_date:{int(year_to)}-12-31")
    if venue_ids:
        filters.append("primary_location.source.id:" + "|".join(venue_ids))

    results: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for term in topic.get("search_terms") or []:
        params: Dict[str, Any] = {
            "search": term,
            "filter": ",".join(filters),
            "per-page": min(per_page, limit),
            "sort": "publication_date:desc",
        }
        if mailto:
            params["mailto"] = mailto
        try:
            data = http_json(
                f"{API_ROOT}/works",
                params=params,
                timeout=int(cfg.get("timeout_seconds", 30)),
                retries=int(cfg.get("retries", 2)),
            )
        except ProviderError as exc:
            raise ProviderError(f"OpenAlex search failed: {exc}") from exc
        for work in data.get("results") or []:
            paper = _parse_work(work)
            if not paper.get("title"):
                continue
            if preferred and not venue_matches(paper.get("venue", ""), preferred):
                continue
            key = paper.get("doi") or paper.get("source_id") or normalize_title(paper["title"])
            if key in seen:
                continue
            seen.add(str(key))
            results.append(paper)
            if len(results) >= limit:
                return results
    return results
