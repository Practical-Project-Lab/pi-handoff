from __future__ import annotations

from dataclasses import replace
import io
import json
import os
from pathlib import Path
import socket
import unittest
from unittest.mock import patch
from urllib.error import HTTPError

from document_agent.errors import DocumentError
from document_agent.models import Limits
from document_agent.pipeline import generate_run, prepare
from document_agent.prompts import HEADINGS, PROMPT_DIR, build_messages
from document_agent.safety import sha
from document_agent.validation import inspect_markdown
from document_agent.writers.claude import ClaudeWriter, WriterSettings, budget_report, build_request
import test_collection as fixtures


class GenerationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.CollectionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.request = self.fixture.request()
        self.settings = WriterSettings()
        self.key = "unit-test-only-credential"

    def document(self, path="module.py", span="L1-L4"):
        return "# Calculate\n\n" + "\n\n".join(f"## {h}\n\nSource observation `{path}:{span}`." for h in HEADINGS) + "\n"

    def response(self, text=None, stop="end_turn"):
        return {"id": "test-message", "model": self.settings.model, "stop_reason": stop,
                "content": [{"type": "text", "text": text if text is not None else self.document()}],
                "usage": {"input_tokens": 100, "output_tokens": 50}}

    def opener(self, payload):
        class Opener:
            def open(inner, request, timeout):
                self.sent_request = request
                return io.BytesIO(payload)
        return Opener()

    def run_with_response(self, response, mutate=None):
        payload = json.dumps(response).encode("utf-8")
        opener = self.opener(payload)
        if mutate:
            original = opener.open
            def changed(*args, **kwargs):
                mutate()
                return original(*args, **kwargs)
            opener.open = changed
        writer = ClaudeWriter(self.settings)
        writer.receipt["transport_is_mock"] = True
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.key}), patch("document_agent.writers.claude.build_opener", return_value=opener):
            result = generate_run(self.request, self.settings, writer=writer)
        return result, writer

    def test_complete_path_stores_actual_markdown_and_receipts(self):
        (code, result), writer = self.run_with_response(self.response())
        self.assertEqual(code, 0)
        self.assertEqual(result["generation"]["status"], "succeeded")
        self.assertEqual(result["review"]["status"], "required")
        self.assertEqual(result["test_execution"]["status"], "not_run")
        output = self.request.output_dir
        self.assertEqual((output / "document.md").read_text(encoding="utf-8"), self.document())
        body = json.loads(self.sent_request.data)
        self.assertEqual(json.loads((output / "request.json").read_text(encoding="utf-8")), body)
        self.assertEqual(writer.receipt["request_body_sha256"], sha(self.sent_request.data))
        self.assertNotIn("output_config", body)
        self.assertNotIn("tools", body)
        self.assertNotIn("temperature", body)
        self.assertEqual(body["thinking"], {"type": "disabled"})
        self.assertFalse(body["stream"])
        for path in output.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.key, path.read_text(encoding="utf-8"))

    def test_missing_key_and_unknown_budget_never_open_or_reserve(self):
        with patch.dict(os.environ, {}, clear=True), patch("document_agent.writers.claude.build_opener") as opener:
            with self.assertRaises(DocumentError) as raised:
                generate_run(self.request, self.settings)
        self.assertEqual(raised.exception.code, "API_KEY_MISSING")
        opener.assert_not_called()
        self.assertFalse(self.request.output_dir.exists())
        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
        with self.assertRaises(DocumentError) as raised:
            budget_report(messages, WriterSettings(model="claude-unknown"))
        self.assertEqual(raised.exception.code, "CONTEXT_BUDGET_UNKNOWN")

    def test_model_budget_and_settings_are_checked(self):
        for fields in [{"max_tokens": True}, {"max_tokens": 5000}, {"timeout": float("nan")},
                       {"timeout": -1}, {"context_tokens": False}, {"model": "invalid"}]:
            with self.subTest(fields=fields), self.assertRaises(DocumentError):
                WriterSettings(**fields)
        messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"}]
        with self.assertRaises(DocumentError):
            budget_report(messages, WriterSettings(context_tokens=10))

    def test_timeout_and_http_errors_no_retry_no_sensitive_body(self):
        for error, expected in [(socket.timeout(), "WRITER_TIMEOUT"),
                                (HTTPError("url", 429, self.key, {}, io.BytesIO(self.key.encode())), "WRITER_HTTP_ERROR")]:
            with self.subTest(expected=expected):
                self.request = replace(self.request, output_dir=self.fixture.base / expected)
                class Opener:
                    calls = 0
                    def open(inner, *args, **kwargs):
                        inner.calls += 1
                        raise error
                opener = Opener()
                with patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.key}), patch("document_agent.writers.claude.build_opener", return_value=opener):
                    code, result = generate_run(self.request, self.settings)
                self.assertEqual(code, 1)
                self.assertEqual(result["error"]["code"], expected)
                self.assertEqual(opener.calls, 1)
                self.assertEqual(result["generation"]["requests"], 1)
                self.assertNotIn(self.key, json.dumps(result))
                self.assertTrue((self.request.output_dir / "manifest.json").is_file())

    def test_truncated_response_preserves_usage_and_partial_document(self):
        (code, result), writer = self.run_with_response(self.response(stop="max_tokens"))
        self.assertEqual(code, 2)
        self.assertEqual(result["generation"]["status"], "incomplete")
        self.assertEqual(result["generation"]["usage"]["input_tokens"], 100)
        self.assertTrue((self.request.output_dir / "document.md").exists())
        self.assertFalse(result["validation"]["mechanical_passed"])

    def test_invalid_api_json_and_empty_document_fail(self):
        messages = prepare(self.request)[1]
        for raw, code in [(b"not json", "INVALID_JSON"), (json.dumps(self.response(text="")).encode(), "WRITER_EMPTY_DOCUMENT")]:
            writer = ClaudeWriter(self.settings)
            with self.subTest(code=code), patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.key}), patch("document_agent.writers.claude.build_opener", return_value=self.opener(raw)):
                with self.assertRaises(DocumentError) as raised:
                    writer.complete(messages)
                self.assertEqual(raised.exception.code, code)

    def test_writer_single_attempt_and_output_overwrite(self):
        (code, _), writer = self.run_with_response(self.response())
        self.assertEqual(code, 0)
        with self.assertRaises(DocumentError) as raised:
            writer.complete(prepare(self.request)[1])
        self.assertEqual(raised.exception.code, "SINGLE_ATTEMPT_ONLY")
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.key}), patch("document_agent.writers.claude.build_opener") as opener:
            with self.assertRaises(DocumentError) as raised:
                generate_run(self.request, self.settings)
        self.assertEqual(raised.exception.code, "OUTPUT_EXISTS")
        opener.assert_not_called()

    def test_key_echo_is_removed_from_all_saved_results(self):
        response = self.response(self.document() + "\n" + self.key)
        self.run_with_response(response)
        for path in self.request.output_dir.rglob("*"):
            if path.is_file():
                self.assertNotIn(self.key, path.read_text(encoding="utf-8"))

    def test_generation_time_source_change_fails_validation(self):
        mutate = lambda: (self.fixture.repo / "module.py").write_text(self.fixture.code + "# change", encoding="utf-8")
        (code, result), _ = self.run_with_response(self.response(), mutate=mutate)
        self.assertEqual(code, 2)
        self.assertIn("SNAPSHOT_CHANGED", [x["code"] for x in result["validation"]["issues"]])

    def test_generation_time_request_change_fails_validation(self):
        mutate = lambda: self.fixture.request_path.write_text("{}", encoding="utf-8")
        (code, result), _ = self.run_with_response(self.response(), mutate=mutate)
        self.assertEqual(code, 2)
        self.assertIn("REQUEST_CHANGED", [x["code"] for x in result["validation"]["issues"]])

    def test_markdown_unicode_space_paths_and_bad_locations(self):
        path = "nested folder/한글.py"
        target = self.fixture.repo / path
        target.parent.mkdir()
        target.write_text(self.fixture.code, encoding="utf-8")
        self.fixture.data["target"]["files"] = [path]
        packet, _, view, _ = prepare(self.fixture.request())
        self.assertTrue(inspect_markdown(self.document(path), packet, view)["mechanical_passed"])
        single = inspect_markdown(self.document(path, "L1"), packet, view)
        self.assertTrue(single["mechanical_passed"])
        self.assertEqual(single["citations"][0]["line_end"], 1)
        self.assertEqual(single["citations"][0]["quote"], self.fixture.code.splitlines()[0])
        for bad_path, span, expected in [("한글.py", "L1-L5", "CITATION_SOURCE_UNAVAILABLE"),
                                         (path, "L1-L999", "CITATION_LINES_INVALID"),
                                         (path, "L999", "CITATION_LINES_INVALID")]:
            report = inspect_markdown(self.document(bad_path, span), packet, view)
            self.assertIn(expected, [x["code"] for x in report["issues"]])

    def test_code_fences_cannot_supply_headings_or_citations(self):
        packet, _, view, _ = prepare(self.request)
        report = inspect_markdown("```markdown\n" + self.document() + "```\n", packet, view)
        self.assertFalse(report["mechanical_passed"])
        self.assertIn("NO_CITATIONS", [x["code"] for x in report["issues"]])

    def test_empty_core_section_and_repeated_explanation_are_visible(self):
        packet, _, view, _ = prepare(self.request)
        repeated = "입력 검사를 지나야 다음 분기로 이동한다."
        doc = self.document().replace("Source observation `module.py:L1-L4`.", f"{repeated} (`module.py:L1`)", 1)
        doc = doc.replace("Source observation `module.py:L1-L4`.", f"- {repeated} (`module.py:L2`)", 1)
        doc = doc.replace("Source observation `module.py:L1-L4`.", "(`module.py:L3`)", 1)
        report = inspect_markdown(doc, packet, view)
        self.assertFalse(report["mechanical_passed"])
        self.assertIn({"code": "EMPTY_CORE_SECTIONS", "headings": [HEADINGS[2]]}, report["issues"])
        self.assertIn({"code": "REPEATED_PROSE_REVIEW", "document_line": 9, "first_document_line": 5},
                      report["review_reasons"])

    def test_unrelated_prose_is_not_semantically_verified(self):
        packet, _, view, _ = prepare(self.request)
        report = inspect_markdown(self.document() + "\nThis function always returns 999, all tests passed. `module.py:L1-L4`\n", packet, view)
        self.assertTrue(report["mechanical_passed"])
        self.assertEqual(report["semantic_validation"]["status"], "not_performed")
        self.assertTrue(report["review_required"])
        self.assertIn("TEST_OUTCOME_REVIEW", [r["code"] for r in report["review_reasons"]])

    def test_prompt_original_is_preserved_and_deployed_revision_is_used(self):
        meta = json.loads((PROMPT_DIR / "provenance.json").read_text(encoding="utf-8"))
        reference = (PROMPT_DIR / "reference/t3.original.md").read_bytes()
        self.assertEqual(sha(reference), meta["reference_sha256"])
        active = PROMPT_DIR / "t3.md"
        self.assertEqual(sha(active.read_bytes()), meta["active_sha256"])
        _, messages, _, prompt = prepare(self.request)
        self.assertEqual(messages[0]["content"], active.read_text(encoding="utf-8"))
        self.assertEqual(prompt["active_sha256"], meta["active_sha256"])

    def test_prompt_budget_never_cuts_mandatory_code(self):
        packet = prepare(self.request)[0]
        with self.assertRaises(DocumentError):
            build_messages(packet, Limits(prompt_chars=10))

    def test_writing_input_keeps_evidence_but_omits_collection_diagnostics(self):
        _, messages, view, _ = prepare(self.request)
        writing_input = json.loads(messages[1]["content"].split("\n", 1)[1])
        fields = ("path", "kind", "temporal_status", "numbered_content")
        self.assertEqual(writing_input["SOURCE"], [{key: source[key] for key in fields} for source in view["SOURCE"]])
        for key in ("missing_information", "excluded_sources", "history", "test_execution"):
            self.assertIn(key, view)
            self.assertNotIn(key, writing_input)

    def test_saved_document_keeps_the_supported_statement_and_omits_process_notes(self):
        raw = self.document() + (
            "\n- 가격은 합산한다. 이전 동작은 제공된 자료에서 확인되지 않는다.\n"
            "- Git 이력은 사용할 수 없고 (`GIT_HISTORY_UNAVAILABLE`), 이력 조회도 요청되지 않았다.\n"
            "- 현재 테스트는 실행하지 않았다.\n"
            "- 경계 조건을 바꾸면 0을 허용하는지 별도로 검증해야 한다. (`module.py:L1-L4`)\n"
        )
        (code, result), _ = self.run_with_response(self.response(raw))
        self.assertEqual(code, 0)
        self.assertEqual(result["test_execution"]["status"], "not_run")
        stored = (self.request.output_dir / "document.md").read_text(encoding="utf-8")
        self.assertEqual(stored, self.document() + "\n- 가격은 합산한다.\n"
                         "- 경계 조건을 바꾸면 0을 허용하는지 별도로 검증해야 한다. (`module.py:L1-L4`)\n")
        report = json.loads((self.request.output_dir / "validation.json").read_text(encoding="utf-8"))
        self.assertNotIn("WORD_TARGET", [reason["code"] for reason in report["review_reasons"]])

    def test_optional_source_budget_is_explicit_and_reproducible(self):
        from document_agent.evidence import source_view
        from document_agent.models import Source
        packet = prepare(self.request)[0]
        content = "historical line\n" * 3000
        packet.sources.append(Source("H001", "conversation", content, "historical", {"content_hash": sha(content)}))
        limits = Limits(prompt_chars=15_000)
        messages, view, _ = build_messages(packet, limits)
        self.assertNotIn("H001", [s["source_id"] for s in view["SOURCE"]])
        self.assertTrue(any(x.get("source_id") == "H001" and x["reason"] == "PROMPT_BUDGET" for x in packet.excluded))
        again, _, _ = build_messages(packet, limits)
        self.assertEqual(messages, again)
        self.assertEqual(sum(x.get("source_id") == "H001" for x in packet.excluded), 1)

    def test_redirect_and_oversized_response_are_rejected(self):
        from document_agent.writers.claude import NoRedirect
        with self.assertRaises(DocumentError):
            NoRedirect().redirect_request(None, None, 302, "redirect", {}, "https://other.invalid")
        messages = prepare(self.request)[1]
        writer = ClaudeWriter(self.settings, Limits(response_bytes=5))
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.key}), patch("document_agent.writers.claude.build_opener", return_value=self.opener(b"too-large-response")):
            with self.assertRaises(DocumentError) as raised:
                writer.complete(messages)
        self.assertEqual(raised.exception.code, "WRITER_RESPONSE_TOO_LARGE")

    def test_historical_only_citation_does_not_cover_current_code(self):
        self.fixture.history()
        packet, _, view, _ = prepare(self.fixture.request())
        report = inspect_markdown(self.document("records/H001.txt", "L1-L1"), packet, view)
        self.assertIn("TARGET_CODE_NOT_CITED", [x["code"] for x in report["issues"]])

    def test_existing_output_is_unchanged_when_request_repeats(self):
        self.run_with_response(self.response())
        before = {p.relative_to(self.request.output_dir).as_posix(): sha(p.read_bytes())
                  for p in self.request.output_dir.rglob("*") if p.is_file()}
        with patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.key}), patch("document_agent.writers.claude.build_opener") as opener:
            with self.assertRaises(DocumentError):
                generate_run(self.request, self.settings)
        opener.assert_not_called()
        after = {p.relative_to(self.request.output_dir).as_posix(): sha(p.read_bytes())
                 for p in self.request.output_dir.rglob("*") if p.is_file()}
        self.assertEqual(before, after)

    def test_storage_failure_before_call_and_after_call(self):
        from document_agent.artifacts import ArtifactStore
        original = ArtifactStore.write
        for fail_on in ["messages.json", "response.json"]:
            with self.subTest(fail_on=fail_on):
                self.request = replace(self.request, output_dir=self.fixture.base / fail_on.replace(".", "-"))
                def fail(store, name, value):
                    if name == fail_on:
                        raise DocumentError("TEST_WRITE_FAILED", "simulated write failure")
                    return original(store, name, value)
                opener = self.opener(json.dumps(self.response()).encode())
                with patch.dict(os.environ, {"ANTHROPIC_API_KEY": self.key}), patch("document_agent.writers.claude.build_opener", return_value=opener) as build, patch.object(ArtifactStore, "write", fail):
                    code, result = generate_run(self.request, self.settings)
                self.assertEqual(code, 1)
                self.assertEqual(result["artifact_completion"], "partial")
                self.assertEqual(result["generation"]["requests"], 0 if fail_on == "messages.json" else 1)
                self.assertFalse((self.request.output_dir / "manifest.json").exists())
                self.assertEqual(build.call_count, 0 if fail_on == "messages.json" else 1)


if __name__ == "__main__":
    unittest.main()
