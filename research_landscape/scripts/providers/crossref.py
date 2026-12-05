"""Crossref discovery provider."""

from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, List

from providers import ProviderError, clean_text, http_json, venue_matches

API_ROOT = "https://api.crossref.org/works"
SELECT = ",".join(
    [
        "DOI",
        "title",
        "author",
        "issued",
        "published",
        "container-title",
        "URL",
        "abstract",
        "link",
        "type",
        "subject",
    ]
)


def _year(item: Dict[str, Any]) -> int | None:
    for field in ("published", "issued", "published-print", "published-online"):
        parts = (item.get(field) or {}).get("date-parts") or []
        if parts and parts[0]:
            try:
                return int(parts[0][0])
            except (TypeError, ValueError):
                continue
    return None


def _date(item: Dict[str, Any]) -> str:
    for field in ("published", "issued", "published-print", "published-online"):
        parts = (item.get(field) or {}).get("date-parts") or []
        if parts and parts[0]:
            values = [str(value) for value in parts[0]]
            return "-".join(values)
    return ""


def search(
    topic: Dict[str, Any],
    cfg: Dict[str, Any],
    since_date: date,
    warnings: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    preferred = list(topic.get("preferred_venues") or [])
    limit = int(cfg.get("max_results_per_topic", 50))
    section = cfg.get("crossref") or {}
    mailto = section.get("mailto") or cfg.get("mailto") or ""
    year_from = int(topic.get("year_from") or since_date.year)
    start = max(since_date, date(year_from, 1, 1))
    filters = [f"from-pub-date:{start.isoformat()}"]
    year_to = topic.get("year_to")
    if year_to:
        filters.append(f"until-pub-date:{int(year_to)}-12-31")

    results: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for term in topic.get("search_terms") or []:
        params: Dict[str, Any] = {
            "query.bibliographic": term,
            "filter": ",".join(filters),
            "rows": min(int(section.get("rows", 50)), limit),
            "select": SELECT,
            "sort": "published",
            "order": "desc",
        }
        if mailto:
            params["mailto"] = mailto
        try:
            data = http_json(
                API_ROOT,
                params=params,
                timeout=int(cfg.get("timeout_seconds", 30)),
                retries=int(cfg.get("retries", 2)),
            )
        except ProviderError as exc:
            raise ProviderError(f"Crossref search failed: {exc}") from exc
        message = data.get("message") or {}
        for item in message.get("items") or []:
            title = clean_text(item.get("title"))
            if not title:
                continue
            venue = clean_text(item.get("container-title"))
            if preferred and not venue_matches(venue, preferred):
                continue
            doi = str(item.get("DOI") or "").strip()
            key = doi or title.lower()
            if key in seen:
                continue
            seen.add(key)
            authors = []
            for author in item.get("author") or []:
                name = " ".join(
                    part
                    for part in (
                        clean_text(author.get("given")),
                        clean_text(author.get("family")),
                    )
                    if part
                )
                if name:
                    authors.append(name)
            pdf_url = ""
            for link in item.get("link") or []:
                if "pdf" in str(link.get("content-type", "")).lower():
                    pdf_url = str(link.get("URL") or "")
                    break
            abstract = clean_text(item.get("abstract"))
            abstract = re.sub(r"^Abstract\s*", "", abstract, flags=re.IGNORECASE)
            results.append(
                {
                    "source": "crossref",
                    "source_id": doi,
                    "title": title,
                    "authors": authors,
                    "year": _year(item),
                    "published_date": _date(item),
                    "venue": venue,
                    "doi": doi,
                    "url": item.get("URL") or (f"https://doi.org/{doi}" if doi else ""),
                    "pdf_url": pdf_url,
                    "abstract": abstract,
                    "is_oa": False,
                }
            )
            if len(results) >= limit:
                return results
    return results
