#!/usr/bin/env python3
"""Things that need a human. Both lists are derived, never stored:

1. Papers to download: pending papers that need their full text (they passed
   abstract screening, or have no abstract to screen) and have none cached.
   Unscreened papers wait, so you never download a paper that the abstract
   would have ruled out. Save the PDF into inbox/ as
   <paper_id>.pdf; the inbox files it and the paper drops off the list.
2. Open questions: `## ...` sections in topics/<topic>/questions.md that have
   no answer yet. Agents add questions; you answer under each one with a line
   starting `A:`.

    python3 scripts/todo.py            # print both lists
"""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

from common import iter_topic_dirs, load_papers, load_site_config, load_topic, paper_id, paper_status, venue_shortener

QUESTIONS_FILE = "questions.md"
QUESTION_RE = re.compile(r"(?m)^##[ \t]+(.+?)[ \t]*$")
ANSWER_RE = re.compile(r"(?mi)^A:[ \t]*(\S.*)$")
PAPER_RE = re.compile(r"(?mi)^paper:[ \t]*([0-9a-f]{6,})")

QUESTIONS_HEADER = """# Questions for the researcher

Agents add a `## question` section when they need a human decision. Answer by
adding a line starting `A:` under the question (more lines may follow).
Questions without an answer appear on TODO.html.
"""


def parse_questions(text: str) -> List[Dict[str, Any]]:
    matches = list(QUESTION_RE.finditer(text or ""))
    out = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        body = text[match.end() : end].strip()
        answer = ANSWER_RE.search(body)
        paper = PAPER_RE.search(body)
        details = body[: answer.start()].strip() if answer else body
        out.append(
            {
                "question": match.group(1).strip(),
                "details": details,
                "answer": body[answer.start() + 2 :].strip() if answer else "",
                "paper": paper.group(1) if paper else "",
                "open": answer is None,
            }
        )
    return out


def topic_questions(topic_dir: Path) -> List[Dict[str, Any]]:
    path = topic_dir / QUESTIONS_FILE
    if not path.exists():
        return []
    return parse_questions(path.read_text(encoding="utf-8", errors="replace"))


def topic_downloads(topic_dir: Path, site_cfg: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
    site_cfg = site_cfg or load_site_config()
    short = venue_shortener(load_topic(topic_dir)["preferred_venues"])
    out = []
    for paper in load_papers(topic_dir):
        if not paper_status(topic_dir, paper, site_cfg)["needs_source"]:
            continue
        doi = str(paper.get("doi") or "").strip()
        out.append(
            {
                "paper_id": paper_id(paper),
                "title": str(paper.get("title") or paper.get("key") or ""),
                "year": paper.get("year") or "",
                "venue": str(paper.get("venue") or ""),
                "venue_short": short(str(paper.get("venue") or ""), str(paper.get("venue_id") or "")),
                "link": f"https://doi.org/{doi}" if doi else str(paper.get("url") or ""),
                "pdf_url": str(paper.get("pdf_url") or ""),
                "filename": f"{paper_id(paper)}.pdf",
            }
        )
    return out


def collect(topic_dirs: Optional[List[Path]] = None) -> List[Dict[str, Any]]:
    """Per topic: {id, title, downloads, questions (open only)}; empty topics omitted."""
    out = []
    for topic_dir in topic_dirs or iter_topic_dirs():
        topic = load_topic(topic_dir)
        downloads = topic_downloads(topic_dir)
        questions = [item for item in topic_questions(topic_dir) if item["open"]]
        if downloads or questions:
            out.append(
                {
                    "id": str(topic["id"]),
                    "title": str(topic.get("title") or topic["id"]),
                    "downloads": downloads,
                    "questions": questions,
                    "questions_file": f"topics/{topic_dir.name}/{QUESTIONS_FILE}",
                }
            )
    return out


def count(topics: List[Dict[str, Any]]) -> int:
    return sum(len(topic["downloads"]) + len(topic["questions"]) for topic in topics)


def ask(topic_dir: Path, question: str, details: str = "", paper: str = "") -> Path:
    """Append a question to the topic's questions.md (used by agents)."""
    path = topic_dir / QUESTIONS_FILE
    text = path.read_text(encoding="utf-8") if path.exists() else QUESTIONS_HEADER
    block = f"\n## {question.strip()}\n"
    if paper:
        block += f"Paper: {paper}\n"
    if details.strip():
        block += f"\n{details.strip()}\n"
    path.write_text(text.rstrip("\n") + "\n" + block, encoding="utf-8")
    return path


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="List what needs a human.")
    parser.add_argument("command", nargs="?", default="list", choices=["list", "ask"])
    parser.add_argument("--topic", help="ask: topic id")
    parser.add_argument("--paper", default="", help="ask: paper id the question is about")
    parser.add_argument("--details", default="", help="ask: context for the question")
    parser.add_argument("question", nargs="?", help="ask: the question")
    args = parser.parse_args(argv)

    if args.command == "ask":
        if not args.topic or not args.question:
            parser.error("ask needs --topic and a question")
        from common import get_topic_dir

        print(ask(get_topic_dir(args.topic), args.question, args.details, args.paper))
        return 0

    topics = collect()
    if not topics:
        print("Nothing needs a human.")
    for topic in topics:
        print(f"== {topic['id']}")
        if topic["downloads"]:
            print(f"  Download into inbox/ ({len(topic['downloads'])}):")
            for item in topic["downloads"]:
                print(f"    {item['filename']}  {item['title'][:70]} ({item['year']})  {item['link']}")
        if topic["questions"]:
            print(f"  Open questions in {topic['questions_file']} ({len(topic['questions'])}):")
            for item in topic["questions"]:
                print(f"    - {item['question']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
