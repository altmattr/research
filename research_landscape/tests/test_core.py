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

import llm  # noqa: E402
import review  # noqa: E402
import screen  # noqa: E402
from common import (  # noqa: E402
    build_filters,
    canonical_key,
    enqueue,
    extract_json_object,
    head_tail_text,
    load_global_config,
    load_papers,
    load_review_record,
    load_topic,
    paper_id,
    render_markdown,
    review_path,
    save_paper,
    save_queue,
    stable_id,
    write_review_record,
)
from providers import venue_matches  # noqa: E402
from review import build_payload, validate_review  # noqa: E402
from screen import build_screen_payload, validate_screen  # noqa: E402
from build import (  # noqa: E402
    enrich_tasks,
    inventory_row,
    narrative_section,
    project_review_path,
    publish_pdf,
    rejected_row,
    sort_inventory_rows,
    specific_guidance_context,
    valid_pdf,
)
from serve import resolve_site_dir  # noqa: E402
from summarise import accepted_records  # noqa: E402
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

    def test_rejected_row_builds_one_line_filter_summary(self) -> None:
        paper = {
            "title": "Example paper",
            "review": {
                "stage": "full_text",
                "filters": [
                    {"id": "topic_match", "question": "Topic?", "answer": "yes"},
                    {"id": "ai_exposure", "question": "AI exposure?", "answer": "no", "rationale": "No learner AI use."},
                    {"id": "data_available", "question": "Data?", "answer": "no", "rationale": "No statement."},
                ],
            },
        }

        row = rejected_row(paper, review_file="topics/example/reviews/abc123.md")

        self.assertEqual(row["failed_summary"], "2 failed: AI exposure, Data available")
        self.assertEqual([item["label"] for item in row["failed"]], ["AI exposure", "Data available"])
        self.assertEqual(row["review_file"], "topics/example/reviews/abc123.md")

    def test_inventory_row_status_and_date_fallback(self) -> None:
        paper = {
            "title": "Older paper",
            "year": 1990,
            "venue": "Journal of Functional Programming",
            "url": "https://example.test/older",
        }
        accepted = inventory_row(paper, {"decision": "accepted_for_human_review", "stage": "full_text"}, None)
        self.assertEqual(accepted["date"], "1990")
        self.assertEqual(accepted["sort_date"], "1990-01-01")
        self.assertEqual(accepted["status"], "Accepted")
        self.assertEqual(accepted["status_class"], "accepted")

        awaiting = inventory_row(paper, None, {"action": "review", "reason": "new"})
        self.assertEqual(awaiting["status"], "Awaiting review")
        needs_source = inventory_row(paper, None, {"action": "fetch_source", "reason": "needs_source"})
        self.assertEqual(needs_source["status"], "Needs source")
        failed = inventory_row(paper, None, {"action": "review", "reason": "error"})
        self.assertEqual(failed["status"], "Error")
        discovered = inventory_row(paper, None, None)
        self.assertEqual(discovered["status"], "Discovered")
        rejected = inventory_row(paper, {"decision": "desk_rejected", "stage": "abstract"}, None)
        self.assertEqual(rejected["status"], "Desk rejected (abstract)")

    def test_inventory_rows_sort_by_date_with_missing_dates_last(self) -> None:
        rows = [
            inventory_row({"title": "Older", "published_date": "1990-01-01"}, None, None),
            inventory_row({"title": "Newest", "published_date": "2024-06-01"}, None, None),
            inventory_row({"title": "Undated"}, None, None),
        ]
        self.assertEqual([row["title"] for row in sort_inventory_rows(rows)], ["Newest", "Older", "Undated"])

    def test_project_review_path_uses_topic_relative_review_file(self) -> None:
        self.assertEqual(
            project_review_path("example", {"review_file": "reviews/abc123.md"}),
            "topics/example/reviews/abc123.md",
        )
        self.assertEqual(project_review_path("example", {}), "")

    def test_load_topic_maps_legacy_important_questions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text(
                "id: legacy\nimportant_questions:\n  - Keep this\n",
                encoding="utf-8",
            )
            topic = load_topic(topic_dir)
            self.assertEqual(topic["specific_guidance"], ["Keep this"])

    def test_load_topic_reads_guidance_markdown_and_overrides_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text(
                "id: guidance-topic\ntitle: Guidance topic\nspecific_guidance:\n  - YAML guidance\n",
                encoding="utf-8",
            )
            (topic_dir / "guidance.md").write_text(
                "# Guidance\n\n- Markdown guidance",
                encoding="utf-8",
            )
            topic = load_topic(topic_dir)
            self.assertEqual(topic["specific_guidance"], "# Guidance\n\n- Markdown guidance")

    def test_load_topic_empty_guidance_falls_back_to_yaml(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text(
                "id: guidance-topic\ntitle: Guidance topic\nspecific_guidance:\n  - YAML guidance\n",
                encoding="utf-8",
            )
            (topic_dir / "guidance.md").write_text("  \n", encoding="utf-8")
            topic = load_topic(topic_dir)
            self.assertEqual(topic["specific_guidance"], ["YAML guidance"])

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
        self.assertTrue(venue_matches("POPL", ["Symposium on Principles of Programming Languages"]))
        self.assertFalse(venue_matches("Some Other Journal", ["Computers & Education"]))

    def test_education_topic_retains_moved_global_filters(self) -> None:
        global_cfg = load_global_config()
        global_ids = [str(item.get("id")) for item in global_cfg.get("filters", []) or []]
        self.assertNotIn("sufficient_data", global_ids)
        self.assertNotIn("data_available", global_ids)

        education = load_topic(ROOT / "topics" / "cognitive-effects-of-ai-use")
        education_ids = [item["id"] for item in build_filters(education, global_cfg)]
        self.assertEqual(education_ids.count("sufficient_data"), 1)
        self.assertEqual(education_ids.count("data_available"), 1)

        pattern_matching = load_topic(ROOT / "topics" / "pattern-matching-compilation")
        pattern_ids = [item["id"] for item in build_filters(pattern_matching, global_cfg)]
        self.assertNotIn("sufficient_data", pattern_ids)
        self.assertNotIn("data_available", pattern_ids)
        self.assertEqual(pattern_matching["year_from"], 1960)
        self.assertTrue(all(isinstance(venue, str) for venue in pattern_matching["preferred_venues"]))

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

    def test_render_markdown_renders_bullet_lists(self) -> None:
        rendered = render_markdown("- One\n- Two")
        self.assertIn("<li>One</li>", rendered)
        self.assertIn("<li>Two</li>", rendered)
        self.assertNotIn("- One", rendered)

    def test_review_file_preserves_human_text_and_records_model(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            paper = {"key": "paper-1", "title": "A paper", "year": 2025}
            save_paper(topic_dir, paper)
            review = {
                "decision": "accepted_for_human_review",
                "stage": "full_text",
                "confidence": "high",
                "summary": "Auto summary.",
                "filters": [{"id": "fit", "question": "Fits?", "answer": "yes", "rationale": ""}],
                "fields": {"study_type": "survey"},
                "reviewed_at": "2026-01-01T00:00:00+00:00",
            }
            path = write_review_record(topic_dir, paper, review, model="model-one")
            text = path.read_text(encoding="utf-8")
            self.assertIn("# Auto Review", text)
            self.assertIn("# Human Review", text)
            self.assertIn("model-one", text)

            path.write_text(text.replace("<!-- Freeform notes.", "Human take.\n\n<!-- Freeform notes."), encoding="utf-8")
            write_review_record(topic_dir, paper, {**review, "summary": "New auto."}, model="model-two")
            loaded = load_review_record(topic_dir, paper)
            self.assertEqual(loaded["human"], "Human take.")
            self.assertEqual(loaded["summary"], "New auto.")
            self.assertEqual(loaded["model"], "model-two")

            records = accepted_records(topic_dir, 10)
            self.assertEqual(records[0]["summary"], "Human take.")
            self.assertEqual(records[0]["auto_summary"], "New auto.")
            self.assertEqual(records[0]["review_source"], "human")
            self.assertEqual(records[0]["filters"][0]["id"], "fit")
            self.assertEqual(records[0]["fields"], {"study_type": "survey"})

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

    def test_build_review_payload_excludes_abstract(self) -> None:
        payload = build_payload(
            {"id": "t", "title": "Topic"},
            {"filters": [], "fields": []},
            {"title": "Paper", "abstract": "Do not send this abstract"},
            "Full text content",
            1000,
        )
        self.assertNotIn("abstract", payload["paper"])
        self.assertEqual(payload["paper"]["text"], "Full text content")

    def test_role_instruction_files_are_available(self) -> None:
        for role in ("screen", "review", "summarise"):
            self.assertTrue(llm.load_instructions(role))

    def test_missing_full_text_never_reviews_abstract(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text(
                "id: missing-topic\ntitle: Missing topic\nallow_abstract_review: true\n",
                encoding="utf-8",
            )
            paper = {"key": "paper-1", "title": "A paper", "abstract": "x" * 300}
            save_paper(topic_dir, paper)
            queue = []
            enqueue(queue, paper)
            save_queue(topic_dir, queue)
            site_cfg = {
                "review": {
                    "agent": "reviewer",
                    "max_papers_per_run": 10,
                    "delay_seconds": 0,
                    "max_text_chars": 1000,
                    "timeout_seconds": 5,
                    "model": "",
                    "abstract_screen": {"enabled": False},
                },
                "discovery": {"timeout_seconds": 1},
            }
            global_cfg = {
                "filters": [{"id": "fit", "question": "Fits?", "instruction": ""}],
                "fields": [],
            }
            args = SimpleNamespace(limit=None, paper=None, force=False, dry_run=False)
            with (
                patch.object(llm, "run_agent", side_effect=AssertionError("abstract must not be reviewed")),
                patch.object(review, "fetch_source_text", return_value=("", None, "missing")),
                patch.object(review, "write_log"),
                patch.object(review, "add_task"),
                patch.object(review, "resolve_matching", return_value=0),
            ):
                counts = review.review_topic(topic_dir, site_cfg, global_cfg, args)

            saved = json.loads((topic_dir / "queue.json").read_text(encoding="utf-8"))
            stored = load_papers(topic_dir)[0]
            self.assertEqual(counts["skipped"], 1)
            self.assertEqual(counts["reviewed"], 0)
            self.assertEqual(len(saved), 1)
            self.assertEqual(saved[0]["reason"], "needs_source")
            self.assertEqual(stored["source_state"], "missing")
            self.assertFalse(review_path(topic_dir, stored).exists())

    def test_abstract_rejection_skips_full_text_fetch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text("id: screen-topic\ntitle: Screen topic\n", encoding="utf-8")
            paper = {"key": "paper-1", "title": "A paper", "abstract": "x" * 300}
            save_paper(topic_dir, paper)
            queue = []
            enqueue(queue, paper)
            save_queue(topic_dir, queue)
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
                patch.object(llm, "run_agent", return_value=output) as runner,
                patch.object(review, "fetch_source_text", side_effect=AssertionError("full text should not be fetched")),
                patch.object(review, "write_log"),
                patch.object(screen, "write_log"),
                patch.object(review, "resolve_matching", return_value=0),
            ):
                counts = review.review_topic(topic_dir, site_cfg, global_cfg, args)

            saved = json.loads((topic_dir / "queue.json").read_text(encoding="utf-8"))
            stored = load_papers(topic_dir)[0]
            result = load_review_record(topic_dir, stored)
            self.assertEqual(counts["abstract_rejected"], 1)
            self.assertEqual(saved, [])
            self.assertNotIn("status", stored)
            self.assertEqual(result["decision"], "desk_rejected")
            self.assertEqual(result["stage"], "abstract")
            self.assertTrue(review_path(topic_dir, stored).exists())
            self.assertEqual(runner.call_args.args[:2], ("screen", "screener"))

    def test_abstract_screen_pass_continues_to_full_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            topic_dir = Path(tmp)
            (topic_dir / "topic.yaml").write_text("id: screen-topic\ntitle: Screen topic\n", encoding="utf-8")
            paper = {"key": "paper-1", "title": "A paper", "abstract": "x" * 300}
            save_paper(topic_dir, paper)
            queue = []
            enqueue(queue, paper)
            save_queue(topic_dir, queue)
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
                patch.object(llm, "run_agent", side_effect=[screen_output, review_output]) as runner,
                patch.object(review, "fetch_source_text", return_value=("full text " * 300, None, "html")),
                patch.object(review, "write_log"),
                patch.object(screen, "write_log"),
                patch.object(review, "resolve_matching", return_value=0),
            ):
                counts = review.review_topic(topic_dir, site_cfg, global_cfg, args)

            saved = json.loads((topic_dir / "queue.json").read_text(encoding="utf-8"))
            stored = load_papers(topic_dir)[0]
            result = load_review_record(topic_dir, stored)
            self.assertEqual(counts["abstract_screened"], 1)
            self.assertEqual(counts["accepted"], 1)
            self.assertEqual(saved, [])
            self.assertEqual(result["decision"], "accepted_for_human_review")
            self.assertEqual(result["stage"], "full_text")
            self.assertEqual(runner.call_count, 2)
            self.assertEqual(runner.call_args_list[0].args[:2], ("screen", "screener"))
            self.assertEqual(runner.call_args_list[1].args[:2], ("review", "reviewer"))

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
