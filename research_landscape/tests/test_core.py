from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

import review  # noqa: E402
from common import canonical_key, extract_json_object, head_tail_text, load_topic, render_markdown, stable_id  # noqa: E402
from providers import venue_matches  # noqa: E402
from review import build_screen_payload, validate_review, validate_screen  # noqa: E402
from build import enrich_tasks, narrative_section, publish_pdf, specific_guidance_context, valid_pdf  # noqa: E402
from serve import resolve_site_dir  # noqa: E402
from todo import grouped_open_tasks  # noqa: E402


class CoreTests(unittest.TestCase):
    def test_canonical_key_prefers_doi(self) -> None:
        self.assertEqual(canonical_key({"doi": "10.1/ABC", "title": "x"}), "doi:10.1/abc")

    def test_canonical_key_falls_back_to_title_and_year(self) -> None:
        key = canonical_key({"title": "A Study: Of Things!", "year": 2025})
        self.assertEqual(key, "title:a study of things|year:2025")

    def test_extract_json_object_from_fence_and_prose(self) -> None:
        text = 'Here you go:\n```json\n{"filters": [{"id": "x", "answer": "yes"}], "fields": {}}\n```\nDone.'
        data = extract_json_object(text)
        self.assertEqual(data["filters"][0]["answer"], "yes")

    def test_resolve_site_dir_relative_and_absolute(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            relative = resolve_site_dir({"site": {"output_dir": "public"}}, root)
            self.assertEqual(relative, root / "public")
            absolute = resolve_site_dir({"site": {"output_dir": "/tmp/example"}}, root)
            self.assertEqual(absolute, Path("/tmp/example"))

    def test_valid_pdf_rejects_html_saved_as_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            html = root / "bad.pdf"
            html.write_text("<html>not a pdf</html>", encoding="utf-8")
            pdf = root / "good.pdf"
            pdf.write_bytes(b"%PDF-1.7\nfake pdf body\n")
            self.assertFalse(valid_pdf(html))
            self.assertTrue(valid_pdf(pdf))

    def test_publish_pdf_copies_valid_cache_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            topic_dir = root / "topic"
            cache = topic_dir / "cache"
            cache.mkdir(parents=True)
            paper = {"key": "paper-key", "pdf_url": "https://example.test/paper.pdf"}
            filename = f"{stable_id(paper['key'], length=16)}.pdf"
            (cache / filename).write_bytes(b"%PDF-1.7\nfake pdf body\n")
            output_dir = root / "site"
            output_dir.mkdir()

            url = publish_pdf("topic-id", topic_dir, paper, output_dir)

            self.assertEqual(url, f"pdfs/topic-id/{filename}")
            self.assertTrue((output_dir / url).exists())

    def test_enrich_tasks_uses_local_then_external_pdf(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            topic_dir = root / "topic"
            cache = topic_dir / "cache"
            cache.mkdir(parents=True)
            output_dir = root / "site"
            output_dir.mkdir()
            local_paper = {"key": "local-key", "pdf_url": "https://example.test/local.pdf"}
            filename = f"{stable_id(local_paper['key'], length=16)}.pdf"
            (cache / filename).write_bytes(b"%PDF-1.7\nfake pdf body\n")
            external_paper = {"key": "external-key", "pdf_url": "https://example.test/external.pdf"}
            url_paper = {"key": "url-key", "url": "https://example.test/article"}
            doi_paper = {"key": "doi-key", "doi": "10.1234/example"}
            papers = {
                "local-key": {
                    "title": "Local paper",
                    "paper": local_paper,
                    "topic_dir": topic_dir,
                    "topic_id": "topic-id",
                },
                "external-key": {
                    "title": "External paper",
                    "paper": external_paper,
                    "topic_dir": topic_dir,
                    "topic_id": "topic-id",
                },
                "url-key": {
                    "title": "URL paper",
                    "paper": url_paper,
                    "topic_dir": topic_dir,
                    "topic_id": "topic-id",
                },
                "doi-key": {
                    "title": "DOI paper",
                    "paper": doi_paper,
                    "topic_dir": topic_dir,
                    "topic_id": "topic-id",
                },
            }
            tasks = [
                {"id": "a", "kind": "review_uncertain", "paper": "local-key", "topic": "topic-id"},
                {"id": "b", "kind": "missing_source", "paper": "external-key", "topic": "topic-id"},
                {"id": "c", "kind": "review_uncertain", "paper": "url-key", "topic": "topic-id"},
                {"id": "d", "kind": "review_uncertain", "paper": "doi-key", "topic": "topic-id"},
            ]

            enriched = enrich_tasks(tasks, {"topic-id": {"title": "Topic"}}, papers, output_dir)

            self.assertEqual(enriched[0]["paper_pdf_url"], f"pdfs/topic-id/{filename}")
            self.assertEqual(enriched[0]["paper_source_url"], "")
            self.assertEqual(enriched[1]["paper_pdf_url"], "https://example.test/external.pdf")
            self.assertEqual(enriched[1]["paper_source_url"], "")
            self.assertEqual(enriched[2]["paper_pdf_url"], "")
            self.assertEqual(enriched[2]["paper_source_url"], "https://example.test/article")
            self.assertEqual(enriched[3]["paper_pdf_url"], "")
            self.assertEqual(enriched[3]["paper_source_url"], "https://doi.org/10.1234/example")

    def test_load_topic_maps_legacy_important_questions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text(
                "id: legacy\nimportant_questions:\n  - Keep this\n",
                encoding="utf-8",
            )
            topic = load_topic(topic_dir)
            self.assertEqual(topic["specific_guidance"], ["Keep this"])

    def test_specific_guidance_supports_list_string_and_override(self) -> None:
        listed = specific_guidance_context({"specific_guidance": ["One", "Two"]}, {})
        self.assertEqual(listed["specific_guidance_items"], ["One", "Two"])
        prose = specific_guidance_context({"specific_guidance": "**Bold** guidance"}, {})
        self.assertIn("Bold", str(prose["specific_guidance_html"]))
        self.assertEqual(prose["specific_guidance_items"], [])
        overridden = specific_guidance_context(
            {"specific_guidance": ["Ignored"]},
            {"specific_guidance": {"override": "Human replacement"}},
        )
        self.assertIn("Human replacement", str(overridden["specific_guidance_override"]))
        self.assertEqual(overridden["specific_guidance_items"], ["Ignored"])

    def test_grouped_open_tasks_groups_and_counts(self) -> None:
        tasks = [
            {"id": "b", "kind": "missing_source", "created_at": "2"},
            {"id": "a", "kind": "config", "created_at": "1"},
            {"id": "c", "kind": "missing_source", "created_at": "3"},
        ]
        groups = grouped_open_tasks(tasks)
        self.assertEqual([group["kind"] for group in groups], ["config", "missing_source"])
        self.assertEqual(groups[1]["count"], 2)
        self.assertEqual([task["id"] for task in groups[1]["tasks"]], ["b", "c"])

    def test_venue_matching_aliases(self) -> None:
        self.assertTrue(venue_matches("Computers and Education", ["Computers & Education"]))
        self.assertTrue(venue_matches("SIGCSE TS", ["SIGCSE Technical Symposium"]))
        self.assertFalse(venue_matches("Some Other Journal", ["Computers & Education"]))

    def test_head_tail_text_preserves_both_ends(self) -> None:
        text = "START" + ("x" * 1000) + "END"
        result = head_tail_text(text, 200)
        self.assertTrue(result.startswith("START"))
        self.assertTrue(result.endswith("END"))
        self.assertIn("middle omitted", result)
        self.assertLess(len(result), len(text))

    def test_render_markdown_strips_html_comments(self) -> None:
        rendered = render_markdown("<!-- generated note -->\n\nVisible text")
        self.assertNotIn("generated note", rendered)
        self.assertIn("Visible text", rendered)

    def test_validate_review_rejects_on_any_no(self) -> None:
        filters = [
            {"id": "a", "question": "A?"},
            {"id": "b", "question": "B?"},
        ]
        fields = [{"id": "summary", "label": "Summary"}]
        raw = {
            "filters": [
                {"id": "a", "answer": "yes", "rationale": "ok"},
                {"id": "b", "answer": "no", "rationale": "fails"},
            ],
            "fields": {"summary": "text"},
            "confidence": "high",
        }
        result = validate_review(raw, filters, fields)
        self.assertEqual(result["decision"], "desk_rejected")
        self.assertEqual(result["failed_filters"], ["b"])

    def test_validate_review_uncertain_is_accepted_but_flagged(self) -> None:
        filters = [{"id": "a", "question": "A?"}]
        fields = [{"id": "summary", "label": "Summary"}]
        raw = {"filters": [{"id": "a", "answer": "uncertain"}], "fields": {}, "confidence": "low"}
        result = validate_review(raw, filters, fields)
        self.assertEqual(result["decision"], "accepted_for_human_review")
        self.assertEqual(result["uncertain_filters"], ["a"])

    def test_validate_screen_rejects_on_any_no(self) -> None:
        filters = [
            {"id": "a", "question": "A?"},
            {"id": "b", "question": "B?"},
        ]
        raw = {
            "filters": [
                {"id": "a", "answer": "yes", "rationale": "ok"},
                {"id": "b", "answer": "no", "rationale": "explicit mismatch"},
            ],
            "confidence": "high",
        }
        result = validate_screen(raw, filters)
        self.assertEqual(result["decision"], "desk_rejected")
        self.assertEqual(result["failed_filters"], ["b"])
        self.assertEqual(result["stage"], "abstract")

    def test_validate_screen_uncertain_passes(self) -> None:
        filters = [{"id": "a", "question": "A?"}]
        raw = {"filters": [{"id": "a", "answer": "uncertain"}], "confidence": "low"}
        result = validate_screen(raw, filters)
        self.assertEqual(result["decision"], "passed")
        self.assertEqual(result["failed_filters"], [])

    def test_build_screen_payload_uses_abstract_and_no_fields(self) -> None:
        payload = build_screen_payload(
            {"id": "t", "title": "Topic"},
            {"filters": [{"id": "fit", "question": "Fits {{topic}}?", "instruction": ""}]},
            {"title": "Paper", "abstract": "Abstract text"},
            "Abstract text",
        )
        self.assertEqual(payload["stage"], "abstract_screen")
        self.assertEqual(payload["filters"][0]["question"], "Fits Topic?")
        self.assertNotIn("fields", payload)
        self.assertEqual(payload["paper"]["abstract"], "Abstract text")

    def test_abstract_rejection_skips_full_text_fetch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text("id: screen-topic\ntitle: Screen topic\n", encoding="utf-8")
            queue = [
                {
                    "key": "paper-1",
                    "title": "A paper",
                    "abstract": "x" * 300,
                    "status": "new",
                    "review": {},
                    "human": {"status": "unreviewed", "commentary": ""},
                }
            ]
            (topic_dir / "queue.json").write_text(json.dumps(queue), encoding="utf-8")
            site_cfg = {
                "review": {
                    "agent": "reviewer",
                    "max_papers_per_run": 10,
                    "delay_seconds": 0,
                    "max_text_chars": 1000,
                    "timeout_seconds": 5,
                    "model": "",
                    "abstract_screen": {
                        "enabled": True,
                        "agent": "screener",
                        "model": "",
                        "min_abstract_chars": 20,
                        "max_abstract_chars": 1000,
                    },
                },
                "discovery": {"timeout_seconds": 1},
            }
            global_cfg = {
                "filters": [{"id": "fit", "question": "Fits?", "instruction": ""}],
                "fields": [],
            }
            args = SimpleNamespace(limit=None, paper=None, force=False, dry_run=False)
            output = json.dumps(
                {
                    "filters": [{"id": "fit", "answer": "no", "rationale": "explicit mismatch"}],
                    "confidence": "high",
                }
            )
            with (
                patch.object(review, "run_opencode", return_value=output) as runner,
                patch.object(review, "fetch_source_text", side_effect=AssertionError("full text should not be fetched")),
                patch.object(review, "write_log"),
                patch.object(review, "resolve_matching", return_value=0),
            ):
                counts = review.review_topic(topic_dir, site_cfg, global_cfg, args)

            saved = json.loads((topic_dir / "queue.json").read_text(encoding="utf-8"))
            self.assertEqual(counts["abstract_rejected"], 1)
            self.assertEqual(saved[0]["status"], "desk_rejected")
            self.assertEqual(saved[0]["review_stage"], "abstract")
            self.assertTrue((topic_dir / saved[0]["review_file"]).exists())
            self.assertEqual(runner.call_args.args[0], "screener")

    def test_abstract_screen_pass_continues_to_full_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text("id: screen-topic\ntitle: Screen topic\n", encoding="utf-8")
            queue = [
                {
                    "key": "paper-1",
                    "title": "A paper",
                    "abstract": "x" * 300,
                    "status": "new",
                    "review": {},
                    "human": {"status": "unreviewed", "commentary": ""},
                }
            ]
            (topic_dir / "queue.json").write_text(json.dumps(queue), encoding="utf-8")
            site_cfg = {
                "review": {
                    "agent": "reviewer",
                    "max_papers_per_run": 10,
                    "delay_seconds": 0,
                    "max_text_chars": 1000,
                    "timeout_seconds": 5,
                    "model": "",
                    "abstract_screen": {
                        "enabled": True,
                        "agent": "screener",
                        "model": "",
                        "min_abstract_chars": 20,
                        "max_abstract_chars": 1000,
                    },
                },
                "discovery": {"timeout_seconds": 1},
            }
            global_cfg = {
                "filters": [{"id": "fit", "question": "Fits?", "instruction": ""}],
                "fields": [],
            }
            args = SimpleNamespace(limit=None, paper=None, force=False, dry_run=False)
            screen_output = json.dumps(
                {
                    "filters": [{"id": "fit", "answer": "uncertain", "rationale": "not enough detail"}],
                    "confidence": "medium",
                }
            )
            review_output = json.dumps(
                {
                    "filters": [{"id": "fit", "answer": "yes", "rationale": "clear in full text"}],
                    "fields": {},
                    "confidence": "high",
                    "summary": "A paper.",
                }
            )
            with (
                patch.object(review, "run_opencode", side_effect=[screen_output, review_output]) as runner,
                patch.object(review, "fetch_source_text", return_value=("full text " * 300, None, "html")),
                patch.object(review, "write_log"),
                patch.object(review, "resolve_matching", return_value=0),
            ):
                counts = review.review_topic(topic_dir, site_cfg, global_cfg, args)

            saved = json.loads((topic_dir / "queue.json").read_text(encoding="utf-8"))
            self.assertEqual(counts["abstract_screened"], 1)
            self.assertEqual(counts["accepted"], 1)
            self.assertEqual(saved[0]["status"], "accepted_for_human_review")
            self.assertEqual(saved[0]["review_stage"], "full_text")
            self.assertEqual(runner.call_count, 2)

    def test_human_commentary_beats_ai_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "narrative" / "drafts").mkdir(parents=True)
            (topic_dir / "narrative" / "drafts" / "history.md").write_text("AI draft text", encoding="utf-8")
            annotations = {"history": {"commentary": "Human commentary"}}
            section = narrative_section(topic_dir, {"id": "t"}, annotations, "history", "history.md")
            self.assertEqual(section["source"], "human-commentary")
            self.assertIn("Human commentary", str(section["primary"]))
            self.assertIn("AI draft text", str(section["draft"]))

    def test_override_removes_ai_draft(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "narrative" / "drafts").mkdir(parents=True)
            (topic_dir / "narrative" / "drafts" / "history.md").write_text("AI draft text", encoding="utf-8")
            annotations = {"history": {"override": "Human replacement"}}
            section = narrative_section(topic_dir, {"id": "t"}, annotations, "history", "history.md")
            self.assertEqual(section["source"], "human-override")
            self.assertIsNone(section["draft"])


if __name__ == "__main__":
    unittest.main()
