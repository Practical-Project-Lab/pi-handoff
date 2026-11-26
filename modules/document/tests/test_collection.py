from __future__ import annotations

from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from document_agent.artifacts import ArtifactStore
from document_agent.collection import GitReader, collect, recheck
from document_agent.errors import DocumentError
from document_agent.history.export import execution_links, load_export
from document_agent.models import Limits, Request
from document_agent.pipeline import prepare, prepare_run
from document_agent.safety import sha

PROJECT = Path(__file__).resolve().parents[1]


class CollectionTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="document-release-")
        self.addCleanup(self.scratch.cleanup)
        self.base = Path(self.scratch.name)
        self.repo = self.base / "repo"
        self.repo.mkdir()
        self.code = 'def calculate(value):\n    if value < 0:\n        raise ValueError("negative")\n    return value + 1\n'
        (self.repo / "module.py").write_text(self.code, encoding="utf-8")
        (self.repo / "test_module.py").write_text('def test_value():\n    assert calculate(1) == 2\n', encoding="utf-8")
        (self.repo / "SPEC.md").write_text("# Contract\nnegative inputs are rejected\n", encoding="utf-8")
        self.data = {"schema_version": "1.0", "repo_root": "repo", "repo_id": "test/repo", "feature": "Calculate",
                     "question": "Explain calculate", "target": {"files": ["module.py"]},
                     "snapshot": {"mode": "working_tree"}, "sources": [{"path": "test_module.py", "source_type": "test"},
                     {"path": "SPEC.md", "source_type": "spec"}], "history": {"mode": "none"}, "output_dir": "run"}
        self.request_path = self.base / "request.json"

    def request(self):
        self.request_path.write_text(json.dumps(self.data), encoding="utf-8")
        return Request.load(self.request_path)

    def git(self, *args):
        return subprocess.check_output(["git", "--no-optional-locks", "-C", str(self.repo), *args], stderr=subprocess.PIPE)

    def init_git(self):
        if not shutil.which("git"):
            self.skipTest("Git not installed")
        self.git("init", "--quiet")
        self.git("add", ".")
        self.git("-c", "user.name=Document Test", "-c", "user.email=test@example.invalid", "commit", "--quiet", "--no-gpg-sign", "-m", "first")
        return self.git("rev-parse", "HEAD").decode().strip()

    def history(self, items=None):
        path = self.base / "history.json"
        if items is None:
            items = [{"source_id": "old-1", "source_type": "decision", "content": "Supplied historical reason.",
                      "temporal_status": "historical", "locator": {"session_id": "s1", "message_seq": 0,
                      "seq_space": "provided_0based"}, "provenance": {}}]
        path.write_text(json.dumps({"schema_version": "1.0", "repo_id": "test/repo", "sources": items}), encoding="utf-8")
        self.data["history"] = {"mode": "export", "path": "history.json"}
        return path

    def test_worktree_raw_hash_and_exact_facts(self):
        packet, _, view, _ = prepare(self.request())
        source = packet.sources[0]
        self.assertEqual(source.locator["raw_sha256"], sha((self.repo / "module.py").read_bytes()))
        self.assertIsNone(packet.snapshot["revision"])
        self.assertEqual(sum(f["kind"] == "declaration" for f in source.facts), 1)
        for fact in source.facts:
            self.assertEqual(fact["quote"], "\n".join(source.content.splitlines()[fact["line_start"] - 1:fact["line_end"]]))
        self.assertEqual(view["SOURCE"][0]["path"], "module.py")

    def test_pinned_revision_does_not_mix_dirty_worktree(self):
        revision = self.init_git()
        self.data["snapshot"] = {"mode": "commit", "revision": revision}
        (self.repo / "module.py").write_text("def different():\n    return 9\n", encoding="utf-8")
        before = (self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"), self.git("diff"))
        packet = collect(self.request())
        self.assertEqual(packet.sources[0].content, self.code)
        self.assertTrue(packet.snapshot["dirty"])
        self.assertEqual(packet.snapshot["revision"], revision)
        git = next(s for s in packet.sources if s.source_type == "git")
        self.assertEqual(git.temporal_status, "historical")
        self.assertFalse(git.provenance["all_recent_commit_diffs_collected"])
        self.assertEqual(before, (self.git("rev-parse", "HEAD"), self.git("status", "--porcelain"), self.git("diff")))

    def test_untracked_target_does_not_create_empty_git_evidence(self):
        self.init_git()
        (self.repo / "untracked.py").write_text("def new_value():\n    return 1\n", encoding="utf-8")
        self.data["target"] = {"files": ["untracked.py"]}
        packet = collect(self.request())
        self.assertFalse(any(s.source_type == "git" for s in packet.sources))
        self.assertIn("GIT_TARGET_HISTORY_EMPTY", [gap["code"] for gap in packet.gaps])

    def test_read_old_commit_after_new_commit(self):
        first = self.init_git()
        (self.repo / "module.py").write_text("def second():\n    return 2\n", encoding="utf-8")
        self.git("add", ".")
        self.git("-c", "user.name=Document Test", "-c", "user.email=test@example.invalid", "commit", "--quiet", "--no-gpg-sign", "-m", "second")
        self.data["snapshot"] = {"mode": "commit", "revision": first}
        packet = collect(self.request())
        self.assertEqual(packet.sources[0].content, self.code)
        self.assertIn(first, next(s.content for s in packet.sources if s.source_type == "git"))

    def test_git_literal_unicode_and_bracket_path(self):
        path = "sub folder/[one] 한글.py"
        target = self.repo / path
        target.parent.mkdir()
        target.write_text(self.code, encoding="utf-8")
        self.init_git()
        self.data["target"]["files"] = [path]
        self.data["snapshot"] = {"mode": "commit"}
        self.assertEqual(collect(self.request()).sources[0].content, self.code)

    def test_non_git_commit_is_rejected(self):
        self.data["snapshot"] = {"mode": "commit"}
        with self.assertRaises(DocumentError) as raised:
            collect(self.request())
        self.assertIn(raised.exception.code, {"REVISION_UNAVAILABLE", "GIT_UNAVAILABLE"})

    def test_corrupt_git_is_not_reported_as_non_git(self):
        (self.repo / ".git").mkdir()
        with self.assertRaises(DocumentError) as raised:
            collect(self.request())
        self.assertIn(raised.exception.code, {"GIT_READ_FAILED", "GIT_UNAVAILABLE"})

    def test_git_failure_is_not_silently_ignored(self):
        with patch("document_agent.collection.subprocess.run", side_effect=OSError()):
            with self.assertRaises(DocumentError):
                collect(self.request())

    def test_unborn_git_worktree_is_supported(self):
        if not shutil.which("git"):
            self.skipTest("Git not installed")
        self.git("init", "--quiet")
        packet = collect(self.request())
        self.assertEqual(packet.snapshot["git_status"], "unborn_head")
        self.assertIsNone(packet.snapshot["revision"])
        self.assertEqual(packet.sources[0].content, (self.repo / "module.py").read_bytes().decode("utf-8"))

    def test_non_python_has_explicit_analysis_limit(self):
        (self.repo / "Feature.cs").write_text("public class Feature {}", encoding="utf-8")
        self.data["target"]["files"] = ["Feature.cs"]
        packet = collect(self.request())
        self.assertEqual(packet.sources[0].provenance["analysis"], "not_supported")
        self.assertEqual(packet.sources[0].facts, [])

    def test_symlink_outside_root_is_rejected(self):
        target = self.base / "outside.py"
        target.write_text(self.code, encoding="utf-8")
        try:
            (self.repo / "link.py").symlink_to(target)
        except OSError:
            self.skipTest("OS does not permit symlink creation")
        self.data["target"]["files"] = ["link.py"]
        with self.assertRaises(DocumentError):
            collect(self.request())

    def test_bad_requests_fail_cleanly(self):
        original = json.loads(json.dumps(self.data))
        for field, value in [("snapshot", []), ("target", {"files": [True]}), ("history", {"mode": []}),
                             ("sources", [{"path": "SPEC.md", "source_type": []}]), ("question", ""), ("typo", 1)]:
            with self.subTest(field=field):
                self.data = {**original, field: value}
                with self.assertRaises(DocumentError):
                    self.request()

    def test_deep_json_is_rejected_before_recursive_metadata_cleaning(self):
        from document_agent.safety import parse_json
        with self.assertRaises(DocumentError) as raised:
            parse_json('[' * 60 + '0' + ']' * 60)
        self.assertEqual(raised.exception.code, "INVALID_JSON")

    def test_traversal_and_protected_files(self):
        for name in ["../outside.py", ".env", ".git/config", "C:/outside.py"]:
            with self.subTest(name=name):
                self.data["target"]["files"] = [name]
                with self.assertRaises(DocumentError):
                    self.request()

    def test_duplicate_and_worktree_revision(self):
        self.data["target"]["files"] = ["module.py", "./module.py"]
        with self.assertRaises(DocumentError):
            self.request()
        self.data["target"]["files"] = ["module.py"]
        self.data["snapshot"]["revision"] = "HEAD"
        with self.assertRaises(DocumentError):
            self.request()

    def test_missing_optional_is_recorded_but_code_is_required(self):
        self.data["sources"].append({"path": "missing.md", "source_type": "spec"})
        packet = collect(self.request())
        self.assertEqual(packet.excluded[0]["path"], "missing.md")
        (self.repo / "module.py").unlink()
        with self.assertRaises(DocumentError):
            collect(self.request())

    def test_limits_and_binary_input(self):
        request = self.request()
        with self.assertRaises(DocumentError):
            collect(request, Limits(file_bytes=5))
        (self.repo / "module.py").write_bytes(b"abc\x00def")
        with self.assertRaises(DocumentError):
            collect(request)

    def test_never_execute_source(self):
        (self.repo / "module.py").write_text("from pathlib import Path\nPath('executed').write_text('bad')\nraise RuntimeError()", encoding="utf-8")
        collect(self.request())
        self.assertFalse((self.base / "executed").exists())
        self.assertFalse((self.repo / "executed").exists())

    def test_source_change_recheck(self):
        request = self.request()
        packet = collect(request)
        (self.repo / "module.py").write_text(self.code + "# changed", encoding="utf-8")
        with self.assertRaises(DocumentError) as raised:
            recheck(request, packet)
        self.assertEqual(raised.exception.code, "SNAPSHOT_CHANGED")

    def test_redaction_preserves_line_coordinates(self):
        secret = "sk-" + "z" * 40
        (self.repo / "module.py").write_text(self.code + '\n# api_key=' + secret + '\n', encoding="utf-8")
        packet, messages, _, _ = prepare(self.request())
        self.assertNotIn(secret, json.dumps(packet.to_dict()) + json.dumps(messages))
        self.assertEqual(len(packet.sources[0].content.splitlines()), len((self.repo / "module.py").read_text().splitlines()))

    def test_export_saved_with_real_record_file(self):
        self.history()
        result = prepare_run(self.request())
        self.assertEqual(result["history"]["status"], "loaded")
        self.assertFalse(result["history"]["live_rag_connected"])
        record = self.base / "run/records/H001.txt"
        self.assertTrue(record.is_file())
        view = json.loads((self.base / "run/source-view.json").read_text(encoding="utf-8"))
        historical = next(s for s in view["SOURCE"] if s["source_id"] == "H001")
        self.assertEqual(historical["path"], "records/H001.txt")
        self.assertEqual(historical["content_hash"], sha(record.read_bytes()))

    def test_export_wrong_scope_and_invalid_items_are_isolated(self):
        path = self.history()
        data = json.loads(path.read_text())
        data["repo_id"] = "other/repo"
        path.write_text(json.dumps(data), encoding="utf-8")
        packet, *_ = prepare(self.request())
        self.assertEqual(packet.history["status"], "error")
        self.assertFalse(any(s.source_id.startswith("H") for s in packet.sources))
        data["repo_id"] = "test/repo"
        data["sources"] += [{**data["sources"][0], "source_id": "bad", "temporal_status": "current"}]
        path.write_text(json.dumps(data), encoding="utf-8")
        packet, *_ = prepare(self.request())
        self.assertEqual(packet.history["status"], "partial")
        self.assertEqual(packet.history["accepted_items"], 1)

    def test_export_change_after_collection(self):
        path = self.history()
        request = self.request()
        packet, *_ = prepare(request)
        path.write_text("{}", encoding="utf-8")
        with self.assertRaises(DocumentError) as raised:
            recheck(request, packet)
        self.assertEqual(raised.exception.code, "HISTORY_EXPORT_CHANGED")

    def test_duplicate_history_ids_and_bad_hash_cannot_be_accepted(self):
        path = self.history()
        data = json.loads(path.read_text())
        item = data["sources"][0]
        data["sources"] = [item, item, {**item, "source_id": "different", "locator": {**item["locator"], "content_hash": "bad"}}]
        path.write_text(json.dumps(data), encoding="utf-8")
        packet, *_ = prepare(self.request())
        self.assertEqual(packet.history["accepted_items"], 0)
        self.assertEqual(packet.history["rejected_items"], 3)
        self.assertFalse(any(s.source_id.startswith("H") for s in packet.sources))

    def test_recorded_execution_links_require_exact_unique_identities(self):
        from document_agent.models import Source
        command = Source("E001", "execution", "dotnet test", "historical",
                         {"session_id": "session", "native_component": "tool_input.command"}, {"tool_call_id": "call"})
        start = Source("E002", "execution", "background with ID: task1", "historical",
                       {"session_id": "session"}, {"tool_call_id": "call"})
        note = Source("E003", "execution", "<task-id>task1</task-id> exit code 0", "historical", {"session_id": "session"})
        report = execution_links([command, start, note])[0]
        self.assertEqual(report["association"], "exact_unique_session_tool_task")
        self.assertEqual(report["reported_exit_code"], 0)
        self.assertIsNone(report["current_tests_passed"])
        self.assertIsNone(report["executed_tree_sha"])
        report = execution_links([command, start, note, note])[0]
        self.assertEqual(report["association"], "unresolved_or_ambiguous")
        self.assertIsNone(report["completion_source_id"])

    def test_artifact_manifest_hashes_and_overwrite_refusal(self):
        request = self.request()
        prepare_run(request)
        manifest = json.loads((request.output_dir / "manifest.json").read_text(encoding="utf-8"))
        for rel, expected in manifest["files"].items():
            self.assertEqual(sha((request.output_dir / rel).read_bytes()), expected)
        before = {p.name: p.read_bytes() for p in request.output_dir.iterdir() if p.is_file()}
        with self.assertRaises(DocumentError) as raised:
            prepare_run(request)
        self.assertEqual(raised.exception.code, "OUTPUT_EXISTS")
        self.assertEqual(before, {p.name: p.read_bytes() for p in request.output_dir.iterdir() if p.is_file()})

    def test_cli_independent_cwd_and_duplicate_json(self):
        request = self.request()
        env = {**os.environ, "PYTHONPATH": str(PROJECT / "src"), "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run([sys.executable, "-B", "-m", "document_agent", "prepare", "--request", str(self.request_path)],
                                cwd=self.base, env=env, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["generation"]["requests"], 0)
        self.request_path.write_text('{"schema_version":"1.0","schema_version":"1.0"}', encoding="utf-8")
        with self.assertRaises(DocumentError):
            Request.load(self.request_path)


if __name__ == "__main__":
    unittest.main()
