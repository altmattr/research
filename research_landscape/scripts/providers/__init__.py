"""Paper discovery providers."""

from __future__ import annotations

import html
import re
from typing import Any, Dict, List, Optional

import requests

from common import load_venues, normalize_title


class ProviderError(RuntimeError):
    """Raised when a provider cannot complete a search."""


def normalize_venue(value: str) -> str:
    value = html.unescape(value or "").lower()
    value = value.replace("&", " and ")
    value = re.sub(r"[^a-z0-9]+", " ", value)
    value = re.sub(r"\b(the|a|an)\b", " ", value)
    return re.sub(r"\s+", " ", value).strip()


def venue_aliases() -> Dict[str, str]:
    """Return normalised alias -> canonical venue name."""
    out: Dict[str, str] = {}
    data = load_venues().get("venues", [])
    for item in data:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "").strip()
        if not name:
            continue
        out[normalize_venue(name)] = name
        for alias in item.get("aliases", []) or []:
            out[normalize_venue(str(alias))] = name
    return out


def venue_matches(candidate: str, preferred: List[str]) -> bool:
    if not preferred:
        return True
    candidate_norm = normalize_venue(candidate)
    if not candidate_norm:
        return False
    aliases = venue_aliases()
    candidate_canonical = aliases.get(candidate_norm, candidate)
    for name in preferred:
        preferred_norm = normalize_venue(name)
        if candidate_norm == preferred_norm:
            return True
        if candidate_canonical and aliases.get(preferred_norm, name) == candidate_canonical:
            return True
        if len(candidate_norm) > 8 and len(preferred_norm) > 8:
            if candidate_norm in preferred_norm or preferred_norm in candidate_norm:
                return True
    return False


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, list):
        value = " ".join(str(item) for item in value)
    text = html.unescape(str(value))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def http_json(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: int = 30,
    retries: int = 2,
) -> Dict[str, Any]:
    merged_headers = {"User-Agent": "research-landscape-generator/1.0"}
    if headers:
        merged_headers.update(headers)
    last_error: Optional[Exception] = None
    for attempt in range(retries + 1):
        try:
            response = requests.get(url, params=params, headers=merged_headers, timeout=timeout)
            if response.status_code == 429:
                raise ProviderError("rate limited by provider")
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ProviderError("provider returned a non-object JSON response")
            return data
        except Exception as exc:  # noqa: BLE001 - provider boundary
            last_error = exc
            if attempt >= retries:
                break
    raise ProviderError(str(last_error or "provider request failed"))


def get_provider(name: str):
    from providers import crossref, manual, openalex, semantic_scholar

    providers = {
        "openalex": openalex,
        "semantic_scholar": semantic_scholar,
        "crossref": crossref,
        "manual": manual,
    }
    if name not in providers:
        raise ProviderError(f"unknown provider: {name}")
    return providers[name]


def candidate_key(paper: Dict[str, Any]) -> str:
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
    return "url:" + str(paper.get("url") or "").strip().lower()
