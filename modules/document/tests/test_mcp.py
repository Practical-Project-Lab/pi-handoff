import io
import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from document_agent.host import HostService
from document_agent.mcp import MCPServer, TOOLS, serve
from document_agent.prompts import HEADINGS
import test_collection as fixtures


class MCPTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.CollectionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        self.service = HostService(fixture.repo)
        self.addCleanup(self.service.close)
        self.server = MCPServer(self.service)
        self.sequence = 0

    def rpc(self, method, params=None):
        self.sequence += 1
        return self.server.handle({"jsonrpc": "2.0", "id": self.sequence, "method": method, "params": params or {}})

    def initialize(self, version="2025-11-25"):
        return self.rpc("initialize", {"protocolVersion": version, "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}})

    def test_lifecycle_and_version_negotiation(self):
        self.assertEqual(self.rpc("tools/list")["error"]["code"], -32002)
        for version in ("2024-11-05", "2025-03-26", "2025-06-18", "2025-11-25", "future"):
            reply = self.initialize(version)
            self.assertEqual(reply["result"]["protocolVersion"], version if version != "future" else "2025-11-25")
        self.assertEqual(self.rpc("ping")["result"], {})
        self.assertEqual(self.rpc("tools/list")["result"]["tools"], TOOLS)
        self.assertIsNone(self.server.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        self.assertEqual(self.rpc("unknown")["error"]["code"], -32601)

    def test_invalid_envelopes_do_not_execute_tools(self):
        for message in ([], {}, {"jsonrpc": "2.0", "id": True, "method": "ping"},
                        {"jsonrpc": "2.0", "id": 1, "method": []}):
            self.assertEqual(self.server.handle(message)["error"]["code"], -32600)
        self.assertEqual(self.rpc("initialize", {"protocolVersion": "2025-11-25"})["error"]["code"], -32602)
        self.assertFalse(self.service.sessions)

    def test_tool_errors_are_distinct_from_protocol_errors_and_hide_sensitive_details(self):
        self.initialize()
        unknown = self.rpc("tools/call", {"name": "missing"})
        self.assertEqual(unknown["error"]["code"], -32602)
        for args in ({}, {"question": "x", "files": "module.py"}, {"question": "x", "repo_root": "/"},
                     {"question": "x", "snapshot_mode": "anything"}, {"question": "x", "files": [False]},
                     {"question": "x", "sources": [{"path": "SPEC.md"}]}):
            reply = self.rpc("tools/call", {"name": "document_prepare", "arguments": args})
            self.assertTrue(reply["result"]["isError"])
            self.assertNotIn("Traceback", str(reply))
        self.assertFalse(self.service.sessions)

    def test_actual_stdio_subprocess_round_trip_and_eof(self):
        env = {**os.environ, "PYTHONPATH": str(fixtures.PROJECT / "src"), "PYTHONIOENCODING": "utf-8"}
        child = subprocess.Popen([sys.executable, "-B", "-m", "document_agent", "serve", "--repo-root", str(self.fixture.repo),
                                  "--host", "claude-code"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, encoding="utf-8", env=env)
        def call(number, method, params):
            child.stdin.write(json.dumps({"jsonrpc": "2.0", "id": number, "method": method, "params": params}) + "\n")
            child.stdin.flush()
            reply = json.loads(child.stdout.readline())
            self.assertEqual(reply["id"], number)
            return reply["result"]
        try:
            call(1, "initialize", {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "integration", "version": "1"}})
            tools = call(2, "tools/list", {})
            self.assertEqual(len(tools["tools"]), 3)
            ready = call(3, "tools/call", {"name": "document_prepare", "arguments": {"question": "기능 설명", "files": ["module.py"]}})
            self.assertFalse(ready["isError"])
            data = ready["structuredContent"]
            self.assertEqual(json.loads(ready["content"][0]["text"]), data)
            document = "# 기능\n\n" + "\n\n".join("## " + h + "\n\nSource `module.py:L1-L4`." for h in HEADINGS)
            completed = call(4, "tools/call", {"name": "document_complete", "arguments": {"session_id": data["session_id"], "markdown": document}})
            self.assertFalse(completed["isError"])
            self.assertEqual(completed["structuredContent"]["generation"]["host"], "claude-code")
            self.assertEqual(Path(completed["structuredContent"]["document_path"]).read_text(encoding="utf-8"), document)
            child.stdin.close()
            child.wait(timeout=10)
            self.assertEqual(child.returncode, 0)
            self.assertEqual(child.stderr.read(), "")
        finally:
            if child.poll() is None:
                child.kill()
                child.wait(timeout=10)
            for stream in (child.stdin, child.stdout, child.stderr):
                stream.close()

    def test_line_transport_parse_errors_and_no_stdout_logs(self):
        messages = b'{broken}\n{"jsonrpc":"2.0","id":5,"method":"ping"}\n'
        sink = io.StringIO()
        serve(self.fixture.repo, stdin=io.BytesIO(messages), stdout=sink)
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual(replies[0]["error"]["code"], -32700)
        self.assertEqual(replies[1], {"jsonrpc": "2.0", "id": 5, "result": {}})

    def test_oversized_message_ends_connection_without_processing_fragments(self):
        from unittest.mock import patch
        sink = io.StringIO()
        with patch("document_agent.mcp.MAX_MESSAGE_BYTES", 20):
            serve(self.fixture.repo, stdin=io.BytesIO(b"x" * 30 + b'\n{"jsonrpc":"2.0","id":5,"method":"ping"}\n'), stdout=sink)
        replies = [json.loads(line) for line in sink.getvalue().splitlines()]
        self.assertEqual(len(replies), 1)
        self.assertEqual(replies[0]["error"]["message"], "Message too large")
