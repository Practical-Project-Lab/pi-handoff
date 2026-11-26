from dataclasses import replace
import hashlib
import json
from pathlib import Path
import unittest

from document_agent.errors import DocumentError
from document_agent.host import HostService
from document_agent.models import Limits
from document_agent.prompts import HEADINGS
import test_collection as fixtures


class HostTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.CollectionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.service = HostService(fixture.repo, host="codex")
        self.addCleanup(self.service.close)
        self.arguments = {"question": "Explain calculate", "files": ["module.py"],
                          "sources": [{"path": "test_module.py", "source_type": "test"}]}
        self.markdown = "# Calculate\n\n" + "\n\n".join("## " + h + "\n\nObservation `module.py:L1-L4`." for h in HEADINGS)

    def test_same_engine_for_all_hosts_and_no_output_until_complete(self):
        for host in ("pi", "claude-code", "codex"):
            with self.subTest(host=host):
                service = HostService(self.fixture.repo, host=host)
                try:
                    prepared = service.prepare(self.arguments)
                    self.assertFalse(Path(prepared["output_dir"]).exists())
                    self.assertEqual(prepared["messages"][0]["role"], "system")
                    result = service.complete({"session_id": prepared["session_id"], "markdown": self.markdown})
                    self.assertEqual(result["status"], "saved")
                    self.assertTrue(result["validation"]["mechanical_passed"])
                    self.assertEqual(result["generation"]["host"], host)
                    self.assertEqual(result["generation"]["server_model_requests"], 0)
                    self.assertIsNone(result["generation"]["host_model_requests"])
                    self.assertIsNone(result["generation"]["model"])
                    self.assertFalse(result["generation"]["model_identity_verified"])
                    self.assertEqual(result["review"]["status"], "required")
                    self.assertEqual(result["test_execution"]["status"], "not_run")
                    output = Path(prepared["output_dir"])
                    manifest = json.loads((output / "manifest.json").read_text(encoding="utf-8"))
                    for rel, digest in manifest["files"].items():
                        self.assertEqual(hashlib.sha256((output / rel).read_bytes()).hexdigest(), digest)
                finally:
                    service.close()

    def test_repeated_completion_does_not_overwrite(self):
        ready = self.service.prepare(self.arguments)
        self.service.complete({"session_id": ready["session_id"], "markdown": self.markdown})
        with self.assertRaises(DocumentError) as error:
            self.service.complete({"session_id": ready["session_id"], "markdown": "replacement"})
        self.assertEqual(error.exception.code, "SESSION_UNAVAILABLE")
        self.assertEqual((Path(ready["output_dir"]) / "document.md").read_text(encoding="utf-8"), self.markdown)

    def test_changed_code_rejected_before_output_and_invalidates_session(self):
        ready = self.service.prepare(self.arguments)
        (self.fixture.repo / "module.py").write_text("changed", encoding="utf-8")
        with self.assertRaises(DocumentError) as error:
            self.service.complete({"session_id": ready["session_id"], "markdown": self.markdown})
        self.assertEqual(error.exception.code, "SNAPSHOT_CHANGED")
        self.assertFalse(Path(ready["output_dir"]).exists())
        self.assertNotIn(ready["session_id"], self.service.sessions)

    def test_existing_output_is_never_overwritten(self):
        ready = self.service.prepare(self.arguments)
        output = Path(ready["output_dir"])
        output.mkdir(parents=True)
        (output / "marker").write_text("original")
        with self.assertRaises(DocumentError) as error:
            self.service.complete({"session_id": ready["session_id"], "markdown": self.markdown})
        self.assertEqual(error.exception.code, "OUTPUT_EXISTS")
        self.assertEqual((output / "marker").read_text(), "original")

    def test_invalid_citations_report_review_not_success(self):
        ready = self.service.prepare(self.arguments)
        result = self.service.complete({"session_id": ready["session_id"], "markdown": self.markdown.replace("L1-L4", "L1-L999")})
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(result["exit_code"], 2)
        self.assertFalse(result["validation"]["mechanical_passed"])
        self.assertTrue(Path(result["document_path"]).is_file())

    def test_no_key_required_and_secret_like_text_redacted_before_checks(self):
        ready = self.service.prepare(self.arguments)
        key = "sk-" + "x" * 40
        result = self.service.complete({"session_id": ready["session_id"], "markdown": self.markdown + "\n" + key})
        for path in Path(result["output_dir"]).rglob("*"):
            if path.is_file():
                self.assertNotIn(key, path.read_text(encoding="utf-8"))

    def test_discard_and_expiry_and_capacity(self):
        now = [0]
        self.service.clock = lambda: now[0]
        self.service.max_sessions = 1
        ready = self.service.prepare(self.arguments)
        with self.assertRaises(DocumentError) as error:
            self.service.prepare(self.arguments)
        self.assertEqual(error.exception.code, "SESSION_LIMIT")
        now[0] = 3600
        with self.assertRaises(DocumentError):
            self.service.complete({"session_id": ready["session_id"], "markdown": self.markdown})
        self.assertFalse(Path(ready["output_dir"]).exists())
        new = self.service.prepare(self.arguments)
        self.service.discard({"session_id": new["session_id"]})
        self.assertFalse(self.service.sessions)

    def test_session_from_other_process_cannot_be_used(self):
        ready = self.service.prepare(self.arguments)
        other = HostService(self.fixture.repo)
        try:
            with self.assertRaises(DocumentError) as error:
                other.complete({"session_id": ready["session_id"], "markdown": self.markdown})
            self.assertEqual(error.exception.code, "SESSION_UNAVAILABLE")
        finally:
            other.close()

    def test_code_paths_cannot_escape_root(self):
        with self.assertRaises(DocumentError):
            self.service.prepare({"question": "explain", "files": ["../other.py"]})
        self.assertFalse(self.service.sessions)

    def test_prompt_budget_does_not_cut_mandatory_code(self):
        self.service.limits = replace(Limits(), prompt_chars=10)
        with self.assertRaises(DocumentError) as error:
            self.service.prepare(self.arguments)
        self.assertEqual(error.exception.code, "PROMPT_TOO_LARGE")
        self.assertFalse(self.service.sessions)

    def test_supplied_export_uses_common_history_loader(self):
        source = self.fixture.history()
        ready = self.service.prepare({**self.arguments, "repo_id": "test/repo", "history_export": str(source)})
        self.assertIn("Supplied historical reason", ready["messages"][1]["content"])
        result = self.service.complete({"session_id": ready["session_id"], "markdown": self.markdown})
        self.assertFalse(result["history"]["live_rag_connected"])

    def test_storage_failure_consumes_session_and_never_reports_saved(self):
        from unittest.mock import patch
        ready = self.service.prepare(self.arguments)
        with patch("document_agent.host.save_prepared", side_effect=DocumentError("WRITE_FAILED", "failed")):
            with self.assertRaises(DocumentError):
                self.service.complete({"session_id": ready["session_id"], "markdown": self.markdown})
        self.assertNotIn(ready["session_id"], self.service.sessions)
        self.assertFalse((Path(ready["output_dir"]) / "manifest.json").exists())
