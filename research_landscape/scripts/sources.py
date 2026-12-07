#!/usr/bin/env python3
"""Full text for papers, cached as topics/<topic>/cache/<paper_id>.txt.

Text is fetched only when a review needs it: `review.py worklist` calls
fetch_text for papers that passed screening or have no abstract. Discovery
never downloads.

Where text comes from, in order:

1. the library: `library/<paper_id>.pdf`, PDFs you downloaded by hand. They
   cannot be re-fetched, so they are the only PDFs kept in git. PDFs dropped
   into `inbox/` (any file name) are matched to papers by paper id in the file
   name, DOI, or title, and moved into the library;
2. every copy OpenAlex lists (repositories before publishers), then the
   paper's own `pdf_url` and landing page;
3. an arXiv title search.

The cache is git-ignored and disposable:

    python3 scripts/sources.py inbox     # file inbox PDFs into the library
    python3 scripts/sources.py rebuild   # re-extract text from library PDFs
"""

from __future__ import annotations

import argparse
import html
import re
import shutil
import subprocess
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

from common import (
    PROJECT_ROOT,
    atomic_write_text,
    cached_pdf_path,
    ensure_dir,
    has_text,
    iter_topic_dirs,
    library_pdf_path,
    load_papers,
    missing_marker,
    normalize_title,
    paper_id,
    save_paper,
    text_path,
)
import openalex

INBOX = PROJECT_ROOT / "inbox"
MIN_PDF_TEXT = 2000      # characters of extracted text for a PDF to count
MIN_HTML_TEXT = 15000    # HTML must be long to count: landing pages are not papers
ARXIV_API = "http://export.arxiv.org/api/query"
ARXIV_DELAY = 3.0        # seconds between arXiv API calls (their stated limit)
_last_arxiv_call = 0.0
DOI_RE = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.I)


def is_pdf(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            return handle.read(5) == b"%PDF-"
    except OSError:
        return False


def find_pdf(topic_dir: Path, paper: Dict[str, Any]) -> Optional[Path]:
    """The paper's PDF, if we have one: the library first, then the topic cache."""
    return next((p for p in (library_pdf_path(paper), cached_pdf_path(topic_dir, paper)) if p.is_file() and is_pdf(p)), None)


def pdf_to_text(pdf_path: Path) -> str:
    pdftotext = shutil.which("pdftotext")
    if not pdftotext:
        return ""
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "out.txt"
        result = subprocess.run([pdftotext, str(pdf_path), str(out)], capture_output=True, text=True)
        return out.read_text(encoding="utf-8", errors="replace") if result.returncode == 0 and out.exists() else ""


def strip_html(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|nav|footer|header)[^>]*>.*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>", "\n", raw)
    raw = re.sub(r"(?i)</p>", "\n\n", raw)
    text = html.unescape(re.sub(r"(?s)<[^>]+>", " ", raw))
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n\s*\n\s*\n+", "\n\n", text).strip()


# ---------------------------------------------------------------- fetching


def arxiv_pdf_url(paper: Dict[str, Any], timeout: int = 30) -> str:
    """Find the paper on arXiv by exact (normalised) title. Remembers the answer
    in the paper's `arxiv_id` ("" means not on arXiv)."""
    global _last_arxiv_call
    if "arxiv_id" not in paper:
        title = normalize_title(str(paper.get("title") or ""))
        if len(title) < 15:
            return ""
        time.sleep(max(0.0, ARXIV_DELAY - (time.monotonic() - _last_arxiv_call)))
        _last_arxiv_call = time.monotonic()
        try:
            response = requests.get(ARXIV_API, params={"search_query": f'ti:"{title}"', "max_results": 5},
                                    headers={"User-Agent": openalex.USER_AGENT}, timeout=timeout)
            response.raise_for_status()
            root = ET.fromstring(response.content)
        except Exception:  # noqa: BLE001 - network boundary; try again next time
            return ""
        ns = {"a": "http://www.w3.org/2005/Atom"}
        paper["arxiv_id"] = ""
        for entry in root.findall("a:entry", ns):
            found = normalize_title(entry.findtext("a:title", default="", namespaces=ns))
            if found == title or (len(found) > 20 and (found.startswith(title) or title.startswith(found))):
                paper["arxiv_id"] = entry.findtext("a:id", default="", namespaces=ns).rsplit("/abs/", 1)[-1]
                break
    return f"https://arxiv.org/pdf/{paper['arxiv_id']}" if paper["arxiv_id"] else ""


def try_url(url: str, topic_dir: Path, paper: Dict[str, Any], timeout: int) -> str:
    """Download one candidate; cache and return its text, or ""."""
    try:
        response = requests.get(url, headers={"User-Agent": openalex.USER_AGENT}, timeout=timeout, allow_redirects=True)
        response.raise_for_status()
    except Exception:  # noqa: BLE001 - network boundary
        return ""
    if response.content[:5] == b"%PDF-":
        pdf_path = cached_pdf_path(topic_dir, paper)
        ensure_dir(pdf_path.parent)
        pdf_path.write_bytes(response.content)
        text = pdf_to_text(pdf_path)
        if len(text.strip()) >= MIN_PDF_TEXT:
            atomic_write_text(text_path(topic_dir, paper), text)
            return text
        pdf_path.unlink(missing_ok=True)
    elif "html" in response.headers.get("content-type", "").lower():
        text = strip_html(response.text)
        if len(text) >= MIN_HTML_TEXT:
            atomic_write_text(text_path(topic_dir, paper), text)
            return text
    return ""


def fetch_text(topic_dir: Path, paper: Dict[str, Any], site_cfg: Dict[str, Any]) -> bool:
    """Make sure the paper has cached full text. May record `source_urls` and
    `arxiv_id` on the paper (and saves it if so). Returns whether text exists;
    a failure leaves cache/<id>.missing, which puts the paper on TODO.html."""
    found = _fetch_text(topic_dir, paper, site_cfg)
    marker = missing_marker(topic_dir, paper)
    if found:
        marker.unlink(missing_ok=True)
    else:
        ensure_dir(marker.parent)
        marker.touch()
    return found


def _fetch_text(topic_dir: Path, paper: Dict[str, Any], site_cfg: Dict[str, Any]) -> bool:
    if has_text(topic_dir, paper):
        return True
    library = library_pdf_path(paper)
    if library.is_file():
        text = pdf_to_text(library)
        if len(text.strip()) >= MIN_PDF_TEXT:
            atomic_write_text(text_path(topic_dir, paper), text)
            return True
    timeout = int(site_cfg["discovery"].get("timeout_seconds", 30))
    before = dict(paper)
    if "source_urls" not in paper and paper.get("openalex_id"):
        try:
            paper["source_urls"] = openalex.work_locations(paper["openalex_id"], site_cfg["site"].get("contact_email") or "", timeout)
        except openalex.OpenAlexError:
            pass
    urls: List[str] = []
    for url in list(paper.get("source_urls") or []) + [str(paper.get("pdf_url") or ""), str(paper.get("url") or "")]:
        if url and url not in urls:
            urls.append(url)
    found = any(try_url(url, topic_dir, paper, timeout) for url in urls)
    if not found:
        arxiv = arxiv_pdf_url(paper, timeout)
        found = bool(arxiv and arxiv not in urls and try_url(arxiv, topic_dir, paper, timeout))
    if paper != before:
        save_paper(topic_dir, paper)
    return found


# ---------------------------------------------------------------- inbox


def match_inbox_file(name: str, text: str, papers: List[Tuple[Path, Dict[str, Any]]]) -> List[Tuple[Path, Dict[str, Any]]]:
    """Papers (in any topic) that an inbox PDF belongs to: a paper id in the
    file name; else a DOI near the start that matches; else a title near the start."""
    stem = Path(name).stem.lower()
    by_id = [item for item in papers if paper_id(item[1]) in stem]
    if by_id:
        return by_id
    head = text[:20000]
    dois = {match.group(1).rstrip(".,;)").lower() for match in DOI_RE.finditer(head)}
    by_doi = [item for item in papers if item[1].get("doi") and str(item[1]["doi"]).lower() in dois]
    if by_doi:
        return by_doi
    start = normalize_title(head[:6000])
    return [item for item in papers if len(normalize_title(str(item[1].get("title") or ""))) >= 20
            and normalize_title(str(item[1].get("title") or "")) in start]


def process_inbox(inbox: Optional[Path] = None, topic_dirs: Optional[List[Path]] = None, quiet: bool = False) -> Dict[str, int]:
    """File every PDF in the inbox. A matched file moves to library/<paper_id>.pdf
    and its text is cached in every topic that has the paper; unmatched files stay."""
    inbox = inbox or INBOX
    counts = {"filed": 0, "unmatched": 0}
    pdfs = sorted(p for p in inbox.glob("*") if p.is_file() and p.suffix.lower() == ".pdf") if inbox.exists() else []
    if not pdfs:
        return counts
    papers = [(topic_dir, paper) for topic_dir in (topic_dirs or iter_topic_dirs()) for paper in load_papers(topic_dir)]
    for pdf in pdfs:
        text = pdf_to_text(pdf) if is_pdf(pdf) else ""
        matches = match_inbox_file(pdf.name, text, papers) if len(text.strip()) >= MIN_PDF_TEXT else []
        targets = {paper_id(paper) for _, paper in matches}
        if len(targets) != 1:
            counts["unmatched"] += 1
            if not quiet:
                reason = "not a readable PDF" if len(text.strip()) < MIN_PDF_TEXT else \
                    "no matching paper" if not targets else f"matches several papers ({', '.join(sorted(targets))})"
                print(f"inbox: {pdf.name}: {reason}; rename it to <paper_id>.pdf. Left in place.")
            continue
        destination = library_pdf_path(matches[0][1])
        ensure_dir(destination.parent)
        shutil.move(str(pdf), str(destination))
        for topic_dir, paper in matches:
            atomic_write_text(text_path(topic_dir, paper), text)
            if not quiet:
                print(f"inbox: {pdf.name} -> library/{destination.name} ({topic_dir.name}) {str(paper.get('title') or '')[:60]}")
        counts["filed"] += 1
    return counts


def rebuild() -> int:
    """Recreate cached text from library PDFs (e.g. after a fresh clone)."""
    restored = 0
    for topic_dir in iter_topic_dirs():
        for paper in load_papers(topic_dir):
            if not has_text(topic_dir, paper) and library_pdf_path(paper).is_file():
                text = pdf_to_text(library_pdf_path(paper))
                if len(text.strip()) >= MIN_PDF_TEXT:
                    atomic_write_text(text_path(topic_dir, paper), text)
                    restored += 1
    return restored


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Full-text sources.")
    parser.add_argument("command", choices=["inbox", "rebuild"],
                        help="inbox: file PDFs saved in inbox/ into library/; rebuild: re-extract text from library PDFs")
    args = parser.parse_args(argv)
    if args.command == "inbox":
        counts = process_inbox()
        print(f"inbox: filed={counts['filed']} unmatched={counts['unmatched']}")
    else:
        print(f"rebuild: restored {rebuild()} text file(s) from the library")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
