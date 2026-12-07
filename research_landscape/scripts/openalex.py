"""OpenAlex: the only discovery source.

Each search term is run over the topic's whole date range, most relevant
first, up to `discovery.max_results_per_term` results, restricted to the
OpenAlex source IDs of the topic's preferred venues.

An API key (free at openalex.org; 10x the keyless daily budget) is read from
the OPENALEX_API_KEY environment variable, else from the file KEY_FILE. It is
sent as a header, never in the URL, and is kept out of the repository.
"""

from __future__ import annotations

import html
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

API_ROOT = "https://api.openalex.org"
USER_AGENT = "research-landscape-generator/1.0"
KEY_FILE = Path.home() / ".config" / "research-landscape" / "openalex-key"


class OpenAlexError(RuntimeError):
    pass


def api_key() -> str:
    key = os.environ.get("OPENALEX_API_KEY", "").strip()
    if not key and KEY_FILE.is_file():
        key = KEY_FILE.read_text(encoding="utf-8").strip()
    return key


def http_json(url: str, params: Optional[Dict[str, Any]] = None, timeout: int = 30, retries: int = 2) -> Dict[str, Any]:
    """GET JSON, waiting and retrying when rate limited."""
    headers = {"User-Agent": USER_AGENT}
    key = api_key()
    if key:
        headers["Authorization"] = f"Bearer {key}"
    last_error = "request failed"
    for attempt in range(retries + 1):
        try:
            response = requests.get(url, params=params, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            last_error = str(exc)
            continue
        if response.status_code == 429:
            last_error = "rate limited"
            try:
                body = response.json()
            except ValueError:
                body = {}
            if body.get("reason") == "daily_budget":
                raise OpenAlexError(f"daily budget used up: {body.get('message', '')}")
            if attempt < retries:
                try:
                    wait = float(response.headers.get("Retry-After") or 0)
                except ValueError:
                    wait = 0.0
                time.sleep(min(max(wait, 5.0 * 2**attempt), 60.0))
            continue
        if response.ok:
            return response.json()
        last_error = f"HTTP {response.status_code}"
    raise OpenAlexError(last_error)


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    text = html.unescape(str(value))
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text)).strip()


def locations(work: Dict[str, Any]) -> List[str]:
    """Every copy OpenAlex lists: repositories first, publisher copies last."""
    ranked: List[Tuple[int, str]] = []
    for location in work.get("locations") or []:
        repository = (location.get("source") or {}).get("type") == "repository"
        open_copy = bool(location.get("is_oa"))
        if location.get("pdf_url"):
            ranked.append((0 if repository else 2 if open_copy else 4, str(location["pdf_url"])))
        if location.get("landing_page_url") and (repository or open_copy):
            ranked.append((1 if repository else 3, str(location["landing_page_url"])))
    out: List[str] = []
    for _, url in sorted(ranked, key=lambda item: item[0]):
        if url not in out:
            out.append(url)
    return out


def _abstract(index: Optional[Dict[str, List[int]]]) -> str:
    positions = sorted((offset, word) for word, offsets in (index or {}).items() for offset in offsets or [])
    return " ".join(word for _, word in positions)


def parse_work(work: Dict[str, Any]) -> Dict[str, Any]:
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    doi = str(work.get("doi") or "").replace("https://doi.org/", "").strip()
    openalex_id = str(work.get("id") or "").replace("https://openalex.org/", "")
    return {
        "source": "openalex",
        "source_id": openalex_id,
        "openalex_id": openalex_id,
        "title": clean_text(work.get("title") or work.get("display_name")),
        "authors": [
            str((a.get("author") or {}).get("display_name") or a.get("raw_author_name"))
            for a in work.get("authorships") or []
            if (a.get("author") or {}).get("display_name") or a.get("raw_author_name")
        ],
        "year": work.get("publication_year"),
        "published_date": work.get("publication_date") or "",
        "venue": str(source.get("display_name") or ""),
        "venue_id": str(source.get("id") or "").replace("https://openalex.org/", ""),
        "doi": doi,
        "url": str(work.get("doi") or location.get("landing_page_url") or work.get("id") or ""),
        "pdf_url": str((work.get("best_oa_location") or {}).get("pdf_url") or location.get("pdf_url") or ""),
        "source_urls": locations(work),
        "abstract": _abstract(work.get("abstract_inverted_index")),
        "is_oa": bool((work.get("open_access") or {}).get("is_oa")),
    }


def venue_ids(topic: Dict[str, Any]) -> List[str]:
    return sorted({str(i) for venue in topic["preferred_venues"] for i in venue.get("openalex_ids") or []})


def search(topic: Dict[str, Any], cfg: Dict[str, Any], mailto: str = "") -> List[Dict[str, Any]]:
    filters = [f"from_publication_date:{int(topic.get('year_from') or 2000)}-01-01"]
    if topic.get("year_to"):
        filters.append(f"to_publication_date:{int(topic['year_to'])}-12-31")
    ids = venue_ids(topic)
    if ids:
        filters.append("primary_location.source.id:" + "|".join(ids))
    per_term = int(cfg.get("max_results_per_term", 200))

    results: Dict[str, Dict[str, Any]] = {}
    for term in topic["search_terms"]:
        cursor: Optional[str] = "*"
        taken = 0
        while cursor and taken < per_term:
            params: Dict[str, Any] = {
                "search": term,
                "filter": ",".join(filters),
                "per-page": min(200, per_term - taken),
                "cursor": cursor,
            }
            if mailto:
                params["mailto"] = mailto
            data = http_json(f"{API_ROOT}/works", params, int(cfg.get("timeout_seconds", 30)), int(cfg.get("retries", 2)))
            page = data.get("results") or []
            taken += len(page)
            cursor = (data.get("meta") or {}).get("next_cursor") if page else None
            for work in page:
                paper = parse_work(work)
                if paper["title"]:
                    results.setdefault(paper["openalex_id"], paper)
    return list(results.values())


def work_locations(openalex_id: str, mailto: str = "", timeout: int = 30) -> List[str]:
    """Copies of one work, for papers discovered before `source_urls` was recorded."""
    params = {"mailto": mailto} if mailto else {}
    return locations(http_json(f"{API_ROOT}/works/{openalex_id}", params, timeout, 0))
