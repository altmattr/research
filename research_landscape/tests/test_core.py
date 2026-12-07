from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import common  # noqa: E402
import discover  # noqa: E402
import openalex  # noqa: E402
import review  # noqa: E402
import sources  # noqa: E402
import summarise  # noqa: E402
import todo  # noqa: E402
from build import inventory_row, narrative_section, publish_pdf, sort_inventory_rows  # noqa: E402
from common import (  # noqa: E402
    build_fields,
    build_filters,
    canonical_key,
    derive_decision,
    head_tail_text,
    load_global_config,
    load_papers,
    load_review_record,
    load_topic,
    paper_id,
    paper_status,
    render_markdown,
    save_paper,
    text_path,
    topic_indexes,
    venue_shortener,
)

SITE_CFG = {
    "site": {"contact_email": ""},
    "review": {"max_papers_per_run": 10, "min_abstract_chars": 20, "max_abstract_chars": 1000},
    "discovery": {"timeout_seconds": 1, "retries": 0, "max_results_per_term": 200},
    "narrative": {"max_papers": 30},
}


def status(decision="", stage="full_text", needs_source=False):
    review = {"decision": decision, "stage": stage} if decision else None
    return {"review": review, "decision": decision, "pending": decision not in common.FINAL_DECISIONS,
            "needs_text": needs_source, "needs_source": needs_source}


class CoreTests(unittest.TestCase):
    def test_canonical_key_prefers_doi(self) -> None:
        self.assertEqual(canonical_key({"doi": "10.1/ABC", "title": "x"}), "doi:10.1/abc")

    def test_canonical_key_falls_back_to_title_and_year(self) -> None:
        key = canonical_key({"title": "A Study: Of Things!", "year": 2025})
        self.assertEqual(key, "title:a study of things|year:2025")

    def test_is_pdf_rejects_html_saved_as_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            html = Path(tmp) / "bad.pdf"
            html.write_text("<html>not a pdf</html>", encoding="utf-8")
            pdf = Path(tmp) / "good.pdf"
            pdf.write_bytes(b"%PDF-1.7\nfake pdf body\n")
            self.assertFalse(sources.is_pdf(html))
            self.assertTrue(sources.is_pdf(pdf))

    def test_publish_pdf_hard_links_library_then_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            topic_dir = root / "topic"
            (topic_dir / "cache").mkdir(parents=True)
            library = root / "library"
            library.mkdir()
            paper = {"key": "paper-key"}
            output_dir = root / "site"
            output_dir.mkdir()
            cached = common.cached_pdf_path(topic_dir, paper)
            cached.write_bytes(b"%PDF-1.7\ncache copy\n")
            with patch.object(common, "LIBRARY", library):
                url = publish_pdf("topic-id", topic_dir, paper, output_dir)
                self.assertEqual(url, f"pdfs/topic-id/{paper_id(paper)}.pdf")
                self.assertTrue((output_dir / url).samefile(cached))
                (library / f"{paper_id(paper)}.pdf").write_bytes(b"%PDF-1.7\nlibrary copy\n")
                url = publish_pdf("topic-id", topic_dir, paper, output_dir)
                self.assertTrue((output_dir / url).samefile(library / f"{paper_id(paper)}.pdf"))

    def test_inventory_row_status_and_date_fallback(self) -> None:
        short = venue_shortener([{"name": "Journal of Functional Programming", "short": "JFP", "openalex_ids": ["S1"]}])
        paper = {"title": "Older paper", "year": 1990, "venue": "Journal of Functional Programming", "url": "https://x.test/1"}
        accepted = inventory_row(paper, status("accepted_for_human_review"), short)
        self.assertEqual((accepted["date"], accepted["sort_date"]), ("1990", "1990-01-01"))
        self.assertEqual((accepted["status"], accepted["status_class"]), ("Accepted", "accepted"))
        self.assertEqual(accepted["venue"], "JFP")
        self.assertEqual(inventory_row(paper, status(), short)["status"], "Awaiting review")
        self.assertEqual(inventory_row(paper, status(needs_source=True), short)["status"], "Needs source")
        self.assertEqual(inventory_row(paper, status("screen_passed", "abstract"), short)["status"], "Screen passed")
        self.assertEqual(inventory_row(paper, status("desk_rejected", "abstract"), short)["status"], "Desk rejected (abstract)")

    def test_inventory_rows_sort_by_date_with_missing_dates_last(self) -> None:
        short = venue_shortener([])
        rows = [inventory_row(p, status(), short) for p in (
            {"title": "Older", "published_date": "1990-01-01"}, {"title": "Newest", "published_date": "2024-06-01"}, {"title": "Undated"})]
        self.assertEqual([row["title"] for row in sort_inventory_rows(rows)], ["Newest", "Older", "Undated"])

    def test_venue_short_names_by_id_name_or_bracket(self) -> None:
        short = venue_shortener([{"name": "International Conference on Functional Programming", "short": "ICFP", "openalex_ids": ["S42"]}])
        self.assertEqual(short("Whatever OpenAlex calls it", "S42"), "ICFP")
        self.assertEqual(short("International Conference on Functional Programming"), "ICFP")
        self.assertEqual(short("ACM SIGPLAN Workshop on ML (ML)"), "ML")
        self.assertEqual(short("Some Journal"), "Some Journal")

    def test_load_topic_reads_guidance_markdown(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text("id: g\ntitle: G\n", encoding="utf-8")
            self.assertEqual(load_topic(topic_dir)["guidance"], "")
            (topic_dir / "guidance.md").write_text("- Markdown guidance\n", encoding="utf-8")
            self.assertEqual(load_topic(topic_dir)["guidance"], "- Markdown guidance")

    def test_real_topics_load_with_venue_ids(self) -> None:
        global_cfg = load_global_config()
        education = load_topic(ROOT / "topics" / "cognitive-effects-of-ai-use")
        education_ids = [item["id"] for item in build_filters(education, global_cfg)]
        self.assertEqual(education_ids.count("sufficient_data"), 1)
        pattern = load_topic(ROOT / "topics" / "pattern-matching-compilation")
        self.assertNotIn("sufficient_data", [item["id"] for item in build_filters(pattern, global_cfg)])
        self.assertEqual(pattern["year_from"], 1960)
        for topic in (education, pattern):
            for venue in topic["preferred_venues"]:
                self.assertTrue(venue["name"])
                self.assertIsInstance(venue["openalex_ids"], list)
        self.assertTrue(openalex.venue_ids(pattern))

    def test_head_tail_text_preserves_both_ends(self) -> None:
        result = head_tail_text("START" + ("x" * 1000) + "END", 200)
        self.assertTrue(result.startswith("START") and result.endswith("END"))
        self.assertIn("middle omitted", result)

    def test_render_markdown(self) -> None:
        rendered = render_markdown("<!-- note -->\n\n- **One**\n- Two")
        self.assertNotIn("note", rendered)
        self.assertIn("<li><strong>One</strong></li>", rendered)

    def test_derive_decision_rules(self) -> None:
        self.assertEqual(derive_decision("full_text", {"a": {"answer": "yes"}, "b": {"answer": "no"}}), "desk_rejected")
        self.assertEqual(derive_decision("full_text", {"a": {"answer": "uncertain"}}), "accepted_for_human_review")
        self.assertEqual(derive_decision("abstract", {"a": {"answer": "no"}}), "desk_rejected")
        self.assertEqual(derive_decision("abstract", {"a": {"answer": "uncertain"}}), "screen_passed")

    def test_topic_fields_extend_global_core(self) -> None:
        global_cfg = load_global_config()
        pattern = load_topic(ROOT / "topics" / "pattern-matching-compilation")
        cognitive = load_topic(ROOT / "topics" / "cognitive-effects-of-ai-use")
        pattern_ids = [item["id"] for item in build_fields(pattern, global_cfg)]
        self.assertIn("research_question", pattern_ids)
        self.assertIn("languages", pattern_ids)
        self.assertNotIn("sample_size", pattern_ids)
        self.assertIn("sample_size", [item["id"] for item in build_fields(cognitive, global_cfg)])
        self.assertEqual([i["id"] for i in topic_indexes(pattern)], ["patterns", "schemes"])
        self.assertEqual(topic_indexes(cognitive), [])

    def test_instruction_files_exist(self) -> None:
        self.assertTrue(review.INSTRUCTIONS.exists())
        self.assertTrue(summarise.INSTRUCTIONS.exists())


ABSTRACT_REVIEW = """---
schema_version: 3
paper_id: {pid}
stage: abstract
model: test-model
reviewed_at: 2026-12-07
filters:
  fit: {{answer: {answer}, rationale: Because.}}
---

# Human Review

<!-- notes -->
"""

FULL_REVIEW = """---
schema_version: 3
paper_id: {pid}
stage: full_text
model: test-model
reviewed_at: 2026-12-07
confidence: {confidence}
filters:
  fit: {{answer: {answer}, rationale: Because.}}
fields:
  study_type: experiment
indexes:
  patterns: {{nested: covered}}
new_index_keys:
  patterns:
    nested: Constructor patterns inside constructor patterns.
---

# Summary

A paper.

# Review

Weak design, big claims.

# Human Review

{human}
"""


class ReviewSyncTests(unittest.TestCase):
    """worklist -> agent writes review file -> sync, with no network or model."""

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.topic_dir = Path(self.tmp.name) / "topic"
        self.topic_dir.mkdir()
        (self.topic_dir / "topic.yaml").write_text(
            "id: loop-topic\ntitle: Loop topic\n"
            "indexes:\n  - id: patterns\n    question: Which patterns?\n    values: [covered, mentioned]\n",
            encoding="utf-8",
        )
        self.paper = {"key": "paper-1", "title": "A paper", "year": 2024, "abstract": "x" * 300}
        save_paper(self.topic_dir, self.paper)
        self.pid = paper_id(self.paper)
        (self.topic_dir / "reviews").mkdir()
        self.site_cfg = {k: dict(v) for k, v in SITE_CFG.items()}
        self.global_cfg = {
            "filters": [{"id": "fit", "question": "Fits?", "instruction": ""}],
            "fields": [{"id": "study_type", "label": "Study type", "instruction": ""}],
        }
        self.output: list = []
        self.patches = [patch("builtins.print", side_effect=lambda *a, **k: self.output.append(" ".join(map(str, a))))]
        for item in self.patches:
            item.start()

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        self.tmp.cleanup()

    def args(self, **overrides) -> SimpleNamespace:
        return SimpleNamespace(**{"limit": None, "paper": None, "full_text": False, "dry_run": False, **overrides})

    def worklist(self, fetch=None) -> dict:
        with patch.object(review, "fetch_text", side_effect=fetch or AssertionError("must not fetch")):
            return review.worklist_topic(self.topic_dir, self.site_cfg, self.global_cfg, self.args())

    def sync(self) -> dict:
        return review.sync_topic(self.topic_dir, self.site_cfg, self.global_cfg, self.args())

    def write(self, template: str, **values) -> None:
        values.setdefault("human", "<!-- notes -->")
        values.setdefault("confidence", "high")
        (self.topic_dir / "reviews" / f"{self.pid}.md").write_text(template.format(pid=self.pid, **values), encoding="utf-8")

    def cache_text(self) -> None:
        path = text_path(self.topic_dir, self.paper)
        path.parent.mkdir(exist_ok=True)
        path.write_text("full text " * 300, encoding="utf-8")

    def state(self) -> dict:
        return paper_status(self.topic_dir, self.paper, self.site_cfg)

    def test_worklist_screens_abstract_inline_without_fetching(self) -> None:
        counts = self.worklist()
        self.assertEqual(counts["screen"], 1)
        text = "\n".join(self.output)
        self.assertIn("x" * 50, text)
        self.assertIn("fit: Fits?", text)
        self.assertIn("Index `patterns`", text)

    def test_missing_full_text_never_falls_back_to_abstract(self) -> None:
        self.paper["abstract"] = "short"
        save_paper(self.topic_dir, self.paper)
        self.assertTrue(self.state()["needs_text"])
        counts = self.worklist(fetch=lambda *a: False)
        self.assertEqual(counts["missing"], 1)
        self.assertIn("[needs source]", "\n".join(self.output))

    def test_abstract_rejection_ends_pending(self) -> None:
        self.write(ABSTRACT_REVIEW, answer="'no'")
        self.assertEqual(self.sync()["rejected"], 1)
        self.assertFalse(self.state()["pending"])
        self.assertEqual(load_review_record(self.topic_dir, self.paper)["decision"], "desk_rejected")

    def test_screen_pass_then_full_text_review_and_index(self) -> None:
        self.write(ABSTRACT_REVIEW, answer="uncertain")
        self.assertEqual(self.sync()["screen_passed"], 1)
        self.assertTrue(self.state()["needs_text"])

        self.output.clear()
        counts = self.worklist(fetch=lambda *a: (self.cache_text(), True)[1])
        self.assertEqual(counts["full_text"], 1)
        self.assertIn(f"cache/{self.pid}.txt", "\n".join(self.output))
        self.assertFalse(self.state()["needs_source"])

        self.write(FULL_REVIEW, answer="'yes'", human="My own note.")
        self.assertEqual(self.sync()["accepted"], 1)
        self.assertFalse(self.state()["pending"])
        record = load_review_record(self.topic_dir, self.paper)
        self.assertEqual(record["decision"], "accepted_for_human_review")
        self.assertEqual(record["summary"], "A paper.")
        self.assertEqual(record["review"], "Weak design, big claims.")
        self.assertEqual(record["fields"]["study_type"], "experiment")
        self.assertEqual(record["human"], "My own note.")
        index = yaml.safe_load((self.topic_dir / "patterns.yaml").read_text(encoding="utf-8"))
        self.assertEqual(index["nested"]["papers"][self.pid]["value"], "covered")
        self.assertIn("Constructor patterns", index["nested"]["description"])

        records = summarise.accepted_records(self.topic_dir, 10)
        self.assertEqual(records[0]["summary"], "My own note.")
        self.assertEqual(records[0]["review_source"], "human")

    def test_rejected_review_drops_out_of_index_but_keeps_vocabulary(self) -> None:
        self.write(FULL_REVIEW, answer="'yes'")
        self.sync()
        self.write(FULL_REVIEW, answer="'no'")
        self.sync()
        index = yaml.safe_load((self.topic_dir / "patterns.yaml").read_text(encoding="utf-8"))
        self.assertEqual(index["nested"]["papers"], {})
        self.assertTrue(index["nested"]["description"])

    def test_problems_are_reported_and_paper_stays_pending(self) -> None:
        self.write(FULL_REVIEW, answer="maybe")
        path = self.topic_dir / "reviews" / f"{self.pid}.md"
        path.write_text(path.read_text().replace("  study_type: experiment\n", ""), encoding="utf-8")
        counts = self.sync()
        self.assertEqual((counts["invalid"], counts["errors"]), (1, 1))
        text = "\n".join(self.output)
        self.assertIn("answer must be yes, no or uncertain", text)
        self.assertIn("field study_type is missing", text)
        self.assertTrue(self.state()["pending"])

    def test_unknown_index_key_needs_description(self) -> None:
        self.write(FULL_REVIEW.replace("new_index_keys:\n  patterns:\n    nested: Constructor patterns inside constructor patterns.\n", ""), answer="'yes'")
        self.assertEqual(self.sync()["invalid"], 1)
        self.assertIn("unknown key", "\n".join(self.output))


class DiscoveryTests(unittest.TestCase):
    def test_search_filters_by_venue_ids_and_pages_with_cursor(self) -> None:
        topic = {"search_terms": ["a", "b"], "year_from": 1990, "year_to": None,
                 "preferred_venues": [{"name": "V", "openalex_ids": ["S1", "S2"]}]}
        work = lambda n: {"id": f"https://openalex.org/W{n}", "title": f"Paper {n}", "doi": f"https://doi.org/10.1/{n}"}  # noqa: E731
        pages = {"*": ([work(1), work(2)], "c2"), "c2": ([work(3)], None)}
        calls = []

        def fake(url, params, timeout, retries):
            calls.append(params)
            results, cursor = pages[params["cursor"]]
            return {"results": results, "meta": {"next_cursor": cursor}}

        with patch.object(openalex, "http_json", side_effect=fake):
            found = openalex.search(topic, {"max_results_per_term": 200}, "person@place.com")
        self.assertEqual(sorted(p["openalex_id"] for p in found), ["W1", "W2", "W3"])
        self.assertIn("primary_location.source.id:S1|S2", calls[0]["filter"])
        self.assertIn("from_publication_date:1990-01-01", calls[0]["filter"])
        self.assertEqual(calls[0]["mailto"], "person@place.com")
        self.assertEqual(len(calls), 4)  # two pages for each of two terms

    def test_discover_adds_new_and_fills_missing_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text("id: d\ntitle: D\nsearch_terms: [x]\n", encoding="utf-8")
            old = {"key": "doi:10.1/1", "doi": "10.1/1", "title": "Old", "abstract": "", "discovered_at": "2026-01-01"}
            save_paper(topic_dir, old)
            found = [{"doi": "10.1/1", "title": "Old", "abstract": "Now with an abstract", "venue_id": "S9"},
                     {"doi": "10.1/2", "title": "New"}]
            with patch.object(openalex, "search", return_value=found):
                result = discover.discover_topic(topic_dir, SITE_CFG)
            self.assertEqual((result["added"], result["updated"]), (1, 1))
            papers = {p["doi"]: p for p in load_papers(topic_dir)}
            self.assertEqual(papers["10.1/1"]["abstract"], "Now with an abstract")
            self.assertEqual(papers["10.1/1"]["discovered_at"], "2026-01-01")
            self.assertEqual(papers["10.1/1"]["venue_id"], "S9")
            self.assertIn("10.1/2", papers)

    def test_api_key_sent_as_header_from_env_or_file(self) -> None:
        response = SimpleNamespace(status_code=200, ok=True, headers={}, json=lambda: {})
        with tempfile.TemporaryDirectory() as tmp:
            key_file = Path(tmp) / "openalex-key"
            with patch.object(openalex, "KEY_FILE", key_file), patch.dict("os.environ", {}, clear=True), \
                    patch("requests.get", return_value=response) as get:
                openalex.http_json("https://x", {})
                self.assertNotIn("Authorization", get.call_args.kwargs["headers"])
                key_file.write_text("file-key\n", encoding="utf-8")
                openalex.http_json("https://x", {})
                self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer file-key")
                with patch.dict("os.environ", {"OPENALEX_API_KEY": "env-key"}):
                    openalex.http_json("https://x", {})
                self.assertEqual(get.call_args.kwargs["headers"]["Authorization"], "Bearer env-key")
                self.assertNotIn("api_key", get.call_args.kwargs["params"])

    def test_daily_budget_is_not_retried(self) -> None:
        response = SimpleNamespace(status_code=429, headers={}, ok=False,
                                   json=lambda: {"reason": "daily_budget", "message": "come back tomorrow"})
        with patch("requests.get", return_value=response) as get:
            with self.assertRaises(openalex.OpenAlexError):
                openalex.http_json("https://x", {}, 1, 3)
        self.assertEqual(get.call_count, 1)


class SourcesTests(unittest.TestCase):
    def test_openalex_locations_prefer_repositories(self) -> None:
        work = {
            "locations": [
                {"is_oa": True, "pdf_url": "https://dl.acm.org/doi/pdf/1", "landing_page_url": "https://doi.org/1", "source": {"type": "journal"}},
                {"is_oa": True, "pdf_url": "https://arxiv.org/pdf/2401.1", "landing_page_url": "https://arxiv.org/abs/2401.1", "source": {"type": "repository"}},
                {"is_oa": False, "pdf_url": None, "landing_page_url": "https://paywalled.example/1", "source": {"type": "journal"}},
            ]
        }
        self.assertEqual(
            openalex.locations(work),
            ["https://arxiv.org/pdf/2401.1", "https://arxiv.org/abs/2401.1", "https://dl.acm.org/doi/pdf/1", "https://doi.org/1"],
        )

    def test_arxiv_lookup_matches_title_and_remembers(self) -> None:
        atom = b"""<feed xmlns="http://www.w3.org/2005/Atom">
          <entry><id>http://arxiv.org/abs/9999.00001v1</id><title>Something Else Entirely</title></entry>
          <entry><id>http://arxiv.org/abs/2407.11831v1</id><title>Haskelite: A Tracing Interpreter Based on a
            Pattern-Matching Calculus</title></entry></feed>"""
        response = SimpleNamespace(content=atom, raise_for_status=lambda: None)
        paper = {"title": "Haskelite: A Tracing Interpreter Based on a Pattern-Matching Calculus"}
        with patch("requests.get", return_value=response) as get, patch.object(sources, "ARXIV_DELAY", 0):
            self.assertEqual(sources.arxiv_pdf_url(paper), "https://arxiv.org/pdf/2407.11831v1")
            self.assertEqual(sources.arxiv_pdf_url(paper), "https://arxiv.org/pdf/2407.11831v1")
        self.assertEqual(get.call_count, 1)

    def test_short_html_landing_page_is_not_full_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            page = "<html><body><p>" + "Abstract text. " * 200 + "</p></body></html>"
            response = SimpleNamespace(content=page.encode(), text=page, headers={"content-type": "text/html"}, raise_for_status=lambda: None)
            with patch("requests.get", return_value=response):
                self.assertEqual(sources.try_url("https://x", topic_dir, {"key": "k"}, 5), "")
            self.assertFalse(text_path(topic_dir, {"key": "k"}).exists())

    def test_failed_fetch_marks_needs_source_and_success_clears_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            paper = {"key": "k", "title": "No abstract"}
            save_paper(topic_dir, paper)
            state = lambda: paper_status(topic_dir, paper, SITE_CFG)  # noqa: E731
            self.assertTrue(state()["needs_text"])
            self.assertFalse(state()["needs_source"])  # not tried yet: no human download
            with patch.object(sources, "_fetch_text", return_value=False):
                self.assertFalse(sources.fetch_text(topic_dir, paper, SITE_CFG))
            self.assertTrue(state()["needs_source"])
            def succeed(*args):
                text_path(topic_dir, paper).write_text("t" * 500, encoding="utf-8")
                return True
            with patch.object(sources, "_fetch_text", side_effect=succeed):
                self.assertTrue(sources.fetch_text(topic_dir, paper, SITE_CFG))
            self.assertFalse(state()["needs_source"])
            self.assertFalse(common.missing_marker(topic_dir, paper).exists())

    def test_inbox_matching_by_id_doi_and_title(self) -> None:
        paper = {"key": "doi:10.1145/3586048", "paper_id": "aaa111bbb222", "doi": "10.1145/3586048", "title": "Live Pattern Matching with Typed Holes"}
        other = {"key": "x", "paper_id": "ccc333ddd444", "doi": "10.1/other", "title": "A Different Paper Altogether"}
        papers = [(Path("t"), paper), (Path("t"), other)]
        self.assertEqual(sources.match_inbox_file("aaa111bbb222.pdf", "", papers), [papers[0]])
        self.assertEqual(sources.match_inbox_file("download.pdf", "see https://doi.org/10.1145/3586048.", papers), [papers[0]])
        self.assertEqual(sources.match_inbox_file("x.pdf", "LIVE PATTERN MATCHING\nWITH TYPED HOLES\nAuthors", papers), [papers[0]])
        self.assertEqual(sources.match_inbox_file("x.pdf", "nothing relevant here", papers), [])

    def test_rebuild_restores_text_from_library(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            topic_dir = root / "topic"
            topic_dir.mkdir()
            paper = {"key": "doi:10.1/abc", "title": "A paper"}
            save_paper(topic_dir, paper)
            (root / "library").mkdir()
            (root / "library" / f"{paper_id(paper)}.pdf").write_bytes(b"%PDF-1.4 fake")
            with (
                patch.object(common, "LIBRARY", root / "library"),
                patch.object(sources, "iter_topic_dirs", return_value=[topic_dir]),
                patch.object(sources, "pdf_to_text", return_value="text " * 1000),
            ):
                self.assertEqual(sources.rebuild(), 1)
                self.assertTrue(text_path(topic_dir, paper).exists())
                self.assertEqual(sources.rebuild(), 0)

    def test_process_inbox_files_pdf_and_unblocks_paper(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            topic_dir = root / "topic"
            topic_dir.mkdir()
            paper = {"key": "doi:10.1/abc", "doi": "10.1/abc", "title": "Compiling Pattern Matching to Good Decision Trees"}
            save_paper(topic_dir, paper)
            common.missing_marker(topic_dir, paper).parent.mkdir()
            common.missing_marker(topic_dir, paper).touch()
            self.assertTrue(paper_status(topic_dir, paper, SITE_CFG)["needs_source"])
            inbox = root / "inbox"
            inbox.mkdir()
            (inbox / "maranget.pdf").write_bytes(b"%PDF-1.4 fake")
            body = "Compiling Pattern Matching to Good Decision Trees\n" + "text " * 1000
            with (
                patch.object(common, "LIBRARY", root / "library"),
                patch.object(sources, "pdf_to_text", return_value=body),
                patch("builtins.print"),
            ):
                counts = sources.process_inbox(inbox, [topic_dir])
                self.assertEqual(counts, {"filed": 1, "unmatched": 0})
                self.assertFalse(paper_status(topic_dir, paper, SITE_CFG)["needs_source"])
            self.assertFalse((inbox / "maranget.pdf").exists())
            self.assertTrue((root / "library" / f"{paper_id(paper)}.pdf").exists())
            self.assertFalse(common.cached_pdf_path(topic_dir, paper).exists())


class TodoTests(unittest.TestCase):
    def test_questions_open_until_answered(self) -> None:
        text = todo.QUESTIONS_HEADER + """
## Should interpreters count as implementation?
Paper: 6e93547b1e31

Haskelite interprets nested patterns directly.

## Index exhaustiveness separately?

A: Yes.
Keep it in schemes too.
"""
        questions = todo.parse_questions(text)
        self.assertEqual([q["open"] for q in questions], [True, False])
        self.assertEqual(questions[0]["paper"], "6e93547b1e31")
        self.assertIn("directly", questions[0]["details"])
        self.assertEqual(questions[1]["answer"], "Yes.\nKeep it in schemes too.")

    def test_collect_lists_needs_source_and_open_questions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp) / "t"
            topic_dir.mkdir()
            (topic_dir / "topic.yaml").write_text("id: t\ntitle: T\n", encoding="utf-8")
            has_text = {"key": "a", "title": "Fine"}
            blocked = {"key": "doi:10.1/b", "doi": "10.1/b", "title": "Blocked"}
            unscreened = {"key": "c", "title": "Not screened yet", "abstract": "x" * 300}
            for paper in (has_text, blocked, unscreened):
                save_paper(topic_dir, paper)
            text_path(topic_dir, has_text).parent.mkdir()
            text_path(topic_dir, has_text).write_text("t" * 500, encoding="utf-8")
            common.missing_marker(topic_dir, blocked).touch()  # the worklist tried and failed
            todo.ask(topic_dir, "Is this in scope?", details="Context.", paper=paper_id(blocked))
            with patch.object(todo, "load_site_config", return_value=SITE_CFG):
                topics = todo.collect([topic_dir])
            self.assertEqual([d["title"] for d in topics[0]["downloads"]], ["Blocked"])
            self.assertEqual(topics[0]["downloads"][0]["link"], "https://doi.org/10.1/b")
            self.assertEqual(topics[0]["downloads"][0]["filename"], f"{paper_id(blocked)}.pdf")
            self.assertEqual([q["question"] for q in topics[0]["questions"]], ["Is this in scope?"])
            self.assertEqual(todo.count(topics), 2)


class NarrativeTests(unittest.TestCase):
    def test_curated_file_beats_ai_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "narrative" / "drafts").mkdir(parents=True)
            (topic_dir / "narrative" / "drafts" / "history.md").write_text("AI draft text", encoding="utf-8")
            section = narrative_section(topic_dir, "history.md")
            self.assertEqual(section["source"], "ai-draft")
            self.assertIn("AI draft text", str(section["primary"]))
            (topic_dir / "narrative" / "history.md").write_text("Curated text", encoding="utf-8")
            section = narrative_section(topic_dir, "history.md")
            self.assertEqual(section["source"], "curated")
            self.assertNotIn("AI draft text", str(section["primary"]))


if __name__ == "__main__":
    unittest.main()
