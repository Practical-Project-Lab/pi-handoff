from __future__ import annotations

from dataclasses import replace
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest
from unittest.mock import patch

from document_agent.collection import collect
from document_agent.errors import DocumentError
from document_agent.models import Limits
from document_agent.pipeline import generate_run, prepare, prepare_run
from document_agent.target import resolve_target
from document_agent.writers.claude import WriterSettings
import test_collection as fixtures
import test_generation as generation_fixtures


class TargetTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.CollectionTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.data.pop("target")

    def cli(self, *args, cwd=None):
        env = {**os.environ, "PYTHONPATH": str(fixtures.PROJECT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
        return subprocess.run([sys.executable, "-B", "-m", "document_agent", *args], cwd=cwd or self.fixture.repo,
                              env=env, capture_output=True, timeout=30)

    def write(self, path, content):
        destination = self.fixture.repo / path
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(content, encoding="utf-8")

    def test_question_resolves_code_before_source_and_prompt_building(self):
        self.fixture.data.pop("feature")
        packet, messages, view, _ = prepare(self.fixture.request())
        self.assertEqual(packet.target_files, ["module.py"])
        self.assertEqual(packet.feature, "Explain calculate")
        self.assertEqual(packet.target_resolution["method"], "lexical")
        self.assertEqual(view["target_files"], ["module.py"])
        self.assertEqual(json.loads(messages[1]["content"].split("\n", 1)[1])["target_files"], ["module.py"])
        self.assertEqual(packet.target_resolution["selected_hashes"]["module.py"], packet.sources[0].locator["raw_sha256"])

    def test_korean_query_expands_to_camel_and_snake_identifiers(self):
        for name in ["cancel_payment", "cancelPayment"]:
            with self.subTest(name=name):
                self.write("billing/service.js", f"export function {name}(id) {{ return id; }}\n")
                self.write("other.py", "# payment status\ndef status():\n    return None\n")
                self.fixture.data["question"] = "결제 취소는 어떻게 처리돼?"
                packet = collect(self.fixture.request())
                self.assertEqual(packet.target_files, ["billing/service.js"])
                self.assertIn("cancel", packet.target_resolution["candidates"][0]["matched_terms"])

    def test_explicit_files_override_search_and_unknown_question(self):
        self.fixture.data["target"] = {"files": ["module.py"]}
        self.fixture.data["question"] = "unrelated_xyz"
        with patch("document_agent.target.candidates", side_effect=AssertionError("must not scan")):
            packet = collect(self.fixture.request())
        self.assertEqual(packet.target_resolution, {"method": "explicit", "selected_files": ["module.py"]})

    def test_equal_candidates_stop_before_generation_or_storage(self):
        self.write("another.py", self.fixture.code)
        request = self.fixture.request()
        with patch("document_agent.pipeline.ClaudeWriter") as writer, self.assertRaises(DocumentError) as raised:
            generate_run(request, WriterSettings())
        self.assertEqual(raised.exception.code, "TARGET_AMBIGUOUS")
        self.assertEqual({item["path"] for item in raised.exception.clarification["options"]}, {"module.py", "another.py"})
        writer.assert_not_called()
        self.assertFalse(request.output_dir.exists())

    def test_near_candidates_also_require_selection(self):
        self.write("calculate.py", self.fixture.code)
        self.fixture.data["question"] = "Explain calculate value negative return"
        with self.assertRaises(DocumentError) as raised:
            collect(self.fixture.request())
        self.assertEqual(raised.exception.code, "TARGET_AMBIGUOUS")

    def test_no_match_returns_clarification_without_creating_output(self):
        self.fixture.data["question"] = "Explain nonexistent_xyz"
        request = self.fixture.request()
        with self.assertRaises(DocumentError) as raised:
            prepare_run(request)
        self.assertEqual(raised.exception.code, "TARGET_NOT_FOUND")
        self.assertEqual(raised.exception.clarification["options"], [])
        self.assertFalse(request.output_dir.exists())

    def test_vendor_tests_and_environment_files_do_not_become_targets(self):
        for path in ["node_modules/calculate.js", "build/calculate.py", ".private/calculate.py", ".env.py",
                     "tests/calculate.py", "calculate.test.js"]:
            self.write(path, "def calculate():\n    return 1\n")
        self.assertEqual(collect(self.fixture.request()).target_files, ["module.py"])

    def test_test_question_can_select_test_code(self):
        self.fixture.data["question"] = "Explain test_value 테스트"
        self.assertEqual(collect(self.fixture.request()).target_files, ["test_module.py"])

    def test_candidate_and_byte_limits_fail_without_partial_selection(self):
        request = self.fixture.request()
        for limits in [Limits(search_files=1), Limits(search_bytes=1), Limits(search_entries=1)]:
            with self.subTest(limits=limits), self.assertRaises(DocumentError) as raised:
                collect(request, limits)
            self.assertEqual(raised.exception.code, "TARGET_SEARCH_LIMIT")

    def test_binary_and_oversized_sources_are_reported_as_skipped(self):
        (self.fixture.repo / "binary.py").write_bytes(b"calculate\0bad")
        self.write("large.py", "x" * 201000)
        packet = collect(self.fixture.request())
        self.assertEqual(packet.target_files, ["module.py"])
        self.assertEqual({item["reason"] for item in packet.target_resolution["skipped_files"]}, {"BINARY_INPUT", "SOURCE_TOO_LARGE"})

    def test_search_reads_committed_tree_and_ignores_dirty_worktree(self):
        first = self.fixture.init_git()
        self.fixture.data["snapshot"] = {"mode": "commit", "revision": first}
        self.write("module.py", "def changed():\n    return 999\n")
        self.write("untracked.py", self.fixture.code)
        before = self.fixture.git("status", "--porcelain")
        packet = collect(self.fixture.request())
        self.assertEqual(packet.target_files, ["module.py"])
        self.assertEqual(packet.sources[0].content, self.fixture.code)
        self.assertEqual(packet.target_resolution["snapshot_revision"], first)
        self.assertEqual(self.fixture.git("status", "--porcelain"), before)

    def test_selected_target_change_between_search_and_collection_is_rejected(self):
        original = resolve_target
        def changed(*args):
            result = original(*args)
            self.write("module.py", self.fixture.code + "# changed\n")
            return result
        with patch("document_agent.collection.resolve_target", side_effect=changed), self.assertRaises(DocumentError) as raised:
            collect(self.fixture.request())
        self.assertEqual(raised.exception.code, "SNAPSHOT_CHANGED")

    def test_cli_accepts_only_question_in_current_project(self):
        process = self.cli("prepare", "--question", "Explain calculate")
        self.assertEqual(process.returncode, 0, process.stderr.decode())
        result = json.loads(process.stdout)
        self.assertEqual(result["target_resolution"]["selected_files"], ["module.py"])
        self.assertEqual(result["generation"]["requests"], 0)
        self.assertTrue((Path(result["output_dir"]) / "manifest.json").is_file())

    def test_cli_explicit_project_and_output_work_from_another_directory(self):
        output = self.fixture.base / "direct-run"
        process = self.cli("prepare", "--repo-root", str(self.fixture.repo), "--question", "Explain calculate", "--output-dir", str(output), cwd=self.fixture.base)
        self.assertEqual(process.returncode, 0, process.stderr.decode())
        self.assertEqual(Path(json.loads(process.stdout)["output_dir"]).resolve(), output.resolve())
        self.assertTrue((output / "manifest.json").is_file())

    def test_cli_exposes_candidates_and_accepts_selected_file_on_retry(self):
        self.write("another.py", self.fixture.code)
        process = self.cli("prepare", "--question", "Explain calculate")
        self.assertEqual(process.returncode, 1)
        result = json.loads(process.stdout)
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual(result["error"]["code"], "TARGET_AMBIGUOUS")
        self.assertEqual(len(result["clarification"]["options"]), 2)
        self.assertFalse((self.fixture.repo / "outputs").exists())
        process = self.cli("prepare", "--question", "Explain calculate", "--file", "module.py")
        self.assertEqual(process.returncode, 0, process.stderr.decode())
        self.assertEqual(json.loads(process.stdout)["target_resolution"]["method"], "explicit")

    def test_request_file_cannot_be_silently_overridden_by_inline_question(self):
        self.fixture.request()
        process = self.cli("prepare", "--request", str(self.fixture.request_path), "--question", "another question")
        self.assertEqual(process.returncode, 1)
        self.assertEqual(json.loads(process.stdout)["error"]["code"], "INVALID_REQUEST")

    def test_auto_target_reaches_generation_and_validation_with_mock_transport(self):
        generated = generation_fixtures.GenerationTests()
        generated.setUp()
        self.addCleanup(generated.doCleanups)
        generated.request = replace(generated.request, files=())
        (code, result), writer = generated.run_with_response(generated.response())
        self.assertEqual(code, 0)
        self.assertEqual(writer.receipt["requests"], 1)
        self.assertEqual(result["target_resolution"]["selected_files"], ["module.py"])
        self.assertTrue(result["validation"]["mechanical_passed"])


if __name__ == "__main__":
    unittest.main()
