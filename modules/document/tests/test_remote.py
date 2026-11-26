"""Exercise real Git fetch/blob reads using an isolated upstream, without network."""
from contextlib import contextmanager
from contextlib import redirect_stdout
from copy import deepcopy
import json
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from document_agent.collection import collect, recheck
from document_agent.errors import DocumentError
from document_agent.host import HostService
from document_agent.models import Request
from document_agent.pipeline import prepare_run
from document_agent.remote import remote_config


@unittest.skipUnless(shutil.which("git"), "Git not installed")
class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.scratch = tempfile.TemporaryDirectory(prefix="document-remote-test-")
        self.addCleanup(self.scratch.cleanup)
        self.base = Path(self.scratch.name)
        self.upstream = self.base / "upstream"
        self.upstream.mkdir()
        self.code = "def checkout_payment(amount):\n    return amount + 1\n"
        (self.upstream / "payment.py").write_text(self.code, encoding="utf-8")
        (self.upstream / "SPEC.md").write_text("Payment contract", encoding="utf-8")
        self.git("init", "--quiet")
        self.commit("first")
        self.first = self.git("rev-parse", "HEAD").decode().strip()
        self.url = "https://fixture.invalid/team/payments.git"
        self.path = self.base / "request.json"
        self.data = {"schema_version": "1.0", "remote": {"url": self.url, "ref": "HEAD"},
                     "repo_id": "team/payments", "feature": "checkout_payment", "question": "이 기능 인수인계",
                     "snapshot": {"mode": "commit"}, "target": {"files": []},
                     "sources": [{"path": "SPEC.md", "source_type": "spec"}], "output_dir": "result"}

    def git(self, *args):
        return subprocess.check_output([shutil.which("git"), "-C", str(self.upstream), *args], stderr=subprocess.PIPE)

    def commit(self, message):
        self.git("add", ".")
        self.git("-c", "user.name=Remote Test", "-c", "user.email=test@example.invalid",
                 "commit", "--quiet", "--no-gpg-sign", "-m", message)

    def request(self):
        self.path.write_text(json.dumps(self.data), encoding="utf-8")
        return Request.load(self.path)

    @contextmanager
    def transport(self):
        original = subprocess.run
        self.fetches = []

        def offline(argv, **kwargs):
            if "fetch" in argv:
                self.assertIn(self.url, argv, "unexpected external fetch")
                self.fetches.append(list(argv))
                argv = [self.upstream.as_uri() if arg == self.url else arg for arg in argv]
                index = argv.index("-C")
                # Local file transport exists only inside this test double.
                argv[index:index] = ["-c", "protocol.file.allow=always"]
            result = original(argv, **kwargs)
            if "fetch" in argv and result.returncode and "does-not-exist" not in argv:
                kwargs["stderr"].seek(0)
                self.fail(kwargs["stderr"].read().decode("utf-8", "replace"))
            return result

        with patch("document_agent.remote.subprocess.run", side_effect=offline):
            yield

    def test_absent_local_code_is_fetched_and_discovered_from_feature(self):
        request = self.request()
        self.assertFalse(request.repo_root.exists())
        with self.transport():
            result = prepare_run(request)
        packet = json.loads((request.output_dir / "evidence-packet.json").read_text(encoding="utf-8"))
        self.assertEqual(packet["target_files"], ["payment.py"])
        self.assertEqual(packet["snapshot"]["revision"], self.first)
        self.assertEqual(packet["snapshot"]["remote"]["url"], self.url)
        self.assertEqual(packet["sources"][0]["content"], self.code)
        self.assertEqual(packet["sources"][0]["provenance"]["provider"], "remote_git")
        self.assertEqual(packet["sources"][1]["content"], "Payment contract")
        self.assertEqual(result["generation"]["requests"], 0)
        self.assertFalse((request.repo_root / "payment.py").exists(), "repository must not be checked out")
        self.assertEqual(len(self.fetches), 1)

    def test_pinned_commit_and_recheck_do_not_follow_moving_remote(self):
        self.data["remote"]["ref"] = self.first
        (self.upstream / "payment.py").write_text("def checkout_payment(amount):\n    return 99\n", encoding="utf-8")
        self.commit("second")
        request = self.request()
        with self.transport():
            packet = collect(request)
            self.assertEqual(packet.sources[0].content, self.code)
            recheck(request, packet)
        self.assertEqual(packet.snapshot["revision"], self.first)

    def test_repeated_collection_refreshes_remote_branch(self):
        request = self.request()
        with self.transport():
            first = collect(request)
            changed = "def checkout_payment(amount):\n    return amount + 2\n"
            (self.upstream / "payment.py").write_text(changed, encoding="utf-8")
            self.commit("second")
            second = collect(request)
            recheck(request, first)
        self.assertNotEqual(first.snapshot["revision"], second.snapshot["revision"])
        self.assertEqual(second.sources[0].content, changed)

    def test_missing_remote_ref_fails_without_local_fallback(self):
        self.data["remote"]["ref"] = "does-not-exist"
        with self.transport(), self.assertRaises(DocumentError) as raised:
            prepare_run(self.request())
        self.assertEqual(raised.exception.code, "REMOTE_FETCH_FAILED")
        self.assertFalse((self.base / "result").exists())

    def test_remote_errors_are_sanitized(self):
        original = subprocess.run

        def fail(argv, **kwargs):
            if "fetch" in argv:
                kwargs["stderr"].write(b"private-server-secret")
                return subprocess.CompletedProcess(argv, 1)
            return original(argv, **kwargs)

        with patch("document_agent.remote.subprocess.run", side_effect=fail), self.assertRaises(DocumentError) as raised:
            collect(self.request())
        self.assertEqual(raised.exception.code, "REMOTE_FETCH_FAILED")
        self.assertNotIn("private-server-secret", str(raised.exception))

    def test_invalid_remote_requests_are_rejected_before_fetch(self):
        original = deepcopy(self.data)
        variants = [{"url": "https://secret@github.com/team/repo"}, {"url": "file:///tmp/repo"},
                    {"url": "ext::command"}, {"url": self.url, "ref": "--upload-pack=command"},
                    {"url": self.url, "ref": "main~1"}, {"url": self.url, "unknown": True}]
        for value in variants:
            self.data = {**original, "remote": value}
            with self.subTest(value=value), self.assertRaises(DocumentError):
                self.request()
        self.data = {**original, "repo_root": str(self.upstream)}
        with self.assertRaises(DocumentError):
            self.request()
        self.data = {**original, "snapshot": {"mode": "working_tree"}}
        with self.assertRaises(DocumentError):
            self.request()

    def test_missing_git_and_timeout_fail_before_model(self):
        request = self.request()
        with patch("document_agent.remote.shutil.which", return_value=None), self.assertRaises(DocumentError) as raised:
            collect(request)
        self.assertEqual(raised.exception.code, "GIT_UNAVAILABLE")
        with patch("document_agent.remote.subprocess.run", side_effect=subprocess.TimeoutExpired("git", 90)), \
                self.assertRaises(DocumentError) as raised:
            collect(request)
        self.assertEqual(raised.exception.code, "REMOTE_FETCH_TIMEOUT")

    def test_host_prepares_and_completes_from_remote_using_same_engine(self):
        with HostServiceContext(self.base, {"url": self.url, "ref": "HEAD"}) as host, self.transport():
            prepared = host.prepare({"question": "checkout_payment 설명", "files": ["payment.py"]})
            self.assertEqual(prepared["snapshot"]["revision"], self.first)
            from document_agent.prompts import HEADINGS
            text = "# Payment\n\n" + "\n\n".join("## " + h + "\n\n설명 `payment.py:L1-L2`" for h in HEADINGS)
            result = host.complete({"session_id": prepared["session_id"], "markdown": text})
            self.assertEqual(result["status"], "saved")
            self.assertTrue(Path(result["document_path"]).is_file())

    def test_github_commit_links_and_ssh_url_normalization(self):
        from document_agent.remote import source_url
        config = remote_config({"url": "git@github.com:team/repo.git"})
        self.assertEqual(config["url"], "ssh://git@github.com/team/repo.git")
        self.assertEqual(source_url(config["url"], self.first, "src/a b.py"),
                         f"https://github.com/team/repo/blob/{self.first}/src/a%20b.py")

    def test_cli_accepts_git_url_without_local_project(self):
        from document_agent.cli import main
        output = self.base / "cli-output"
        stream = io.StringIO()
        with self.transport(), redirect_stdout(stream):
            code = main(["prepare", "--git-url", self.url, "--revision", self.first,
                         "--question", "checkout_payment 설명", "--output-dir", str(output)])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(stream.getvalue())["snapshot"]["revision"], self.first)
        self.assertTrue((output / "evidence-packet.json").is_file())


class HostServiceContext:
    def __init__(self, root, remote):
        self.service = HostService(root, remote_config=remote)

    def __enter__(self):
        return self.service

    def __exit__(self, *_args):
        self.service.close()
