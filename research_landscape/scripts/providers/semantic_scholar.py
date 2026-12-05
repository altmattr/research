"""Semantic Scholar discovery provider."""

from __future__ import annotations

import os
from datetime import date
from typing import Any, Dict, List

from providers import ProviderError, clean_text, http_json, venue_matches

API_ROOT = "https://api.semanticscholar.org/graph/v1"
FIELDS = ",".join(
    [
        "paperId",
        "title",
        "abstract",
        "year",
        "venue",
        "publicationVenue",
        "publicationDate",
        "authors",
        "externalIds",
        "openAccessPdf",
        "url",
    ]
)


def search(
    topic: Dict[str, Any],
    cfg: Dict[str, Any],
    since_date: date,
    warnings: List[Dict[str, str]],
) -> List[Dict[str, Any]]:
    preferred = list(topic.get("preferred_venues") or [])
    limit = int(cfg.get("max_results_per_topic", 50))
    section = cfg.get("semantic_scholar") or {}
    api_key = os.environ.get(str(section.get("api_key_env") or "SEMANTIC_SCHOLAR_API_KEY"), "")
    headers = {"x-api-key": api_key} if api_key else {}
    year_from = int(topic.get("year_from") or since_date.year)
    year_to = topic.get("year_to")
    year_param = f"{year_from}-{int(year_to)}" if year_to else f"{year_from}-"

    results: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for term in topic.get("search_terms") or []:
        params = {
            "query": term,
            "limit": min(int(section.get("limit", 50)), limit),
            "fields": FIELDS,
            "year": year_param,
        }
        try:
            data = http_json(
                f"{API_ROOT}/paper/search",
                params=params,
                headers=headers,
                timeout=int(cfg.get("timeout_seconds", 30)),
                retries=int(cfg.get("retries", 2)),
            )
        except ProviderError as exc:
            raise ProviderError(f"Semantic Scholar search failed: {exc}") from exc
        for item in data.get("data") or []:
            title = clean_text(item.get("title"))
            if not title:
                continue
            publication_venue = item.get("publicationVenue") or {}
            venue = clean_text(item.get("venue") or publication_venue.get("name"))
            if preferred and not venue_matches(venue, preferred):
                continue
            external = item.get("externalIds") or {}
            doi = str(external.get("DOI") or "").strip()
            paper_id = str(item.get("paperId") or "")
            key = doi or paper_id or title.lower()
            if key in seen:
                continue
            seen.add(key)
            authors = [
                clean_text(author.get("name"))
                for author in item.get("authors") or []
                if author.get("name")
            ]
            oa = item.get("openAccessPdf") or {}
            results.append(
                {
                    "source": "semantic_scholar",
                    "source_id": paper_id,
                    "semantic_scholar_id": paper_id,
                    "title": title,
                    "authors": authors,
                    "year": item.get("year"),
                    "published_date": item.get("publicationDate") or "",
                    "venue": venue,
                    "doi": doi,
                    "url": item.get("url") or (f"https://doi.org/{doi}" if doi else ""),
                    "pdf_url": oa.get("url") or "",
                    "abstract": clean_text(item.get("abstract")),
                    "is_oa": bool(oa.get("url")),
                }
            )
            if len(results) >= limit:
                return results
    return results
