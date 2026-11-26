from copy import deepcopy
import io
import json
import unittest
from unittest.mock import patch

from document_agent.errors import DocumentError
from document_agent.history.agentmem import Transport, load_agentmem
from document_agent.pipeline import prepare
from document_agent.models import Limits
import test_collection as fixtures


def episode():
    return {"episode_id": "session#1", "session_id": "session", "project": {"repo_id": "orders"},
            "messages": {"L1": {"request": "Change calculate", "summary": "Stored summary",
                        "final_reply": "Recorded final reply", "decisions": [{"id": "D1", "text": "Keep sync", "status": "superseded", "superseded_by": "D2"}]},
                        "L2": [{"file": "module.py", "diff": "-old\n+new"}],
                        "L3": {"offset": 0, "total": 1, "items": [{"seq": 2, "tool": "bash", "input": {"command": "pytest"},
                               "result": {"content": "historical passed", "truncated": True}}]}}, "modifications": []}


class Stub:
    def __init__(self, mutate=None):
        self.calls, self.mutate = [], mutate

    def call(self, name, args):
        self.calls.append((name, args))
        if name == "memory_search":
            data = {"results": [{"episode": episode()}], "index": {"retriever": "fixture"}}
        elif name == "memory_file":
            data = {"file": args["file"], "decisions": [{"id": "D1", "text": "Keep sync", "why": "Stored rationale"},
                    {"id": "other", "text": "FOREIGN", "why": "PRIVATE OTHER PROJECT"}]}
        else:
            data = episode()
        if self.mutate:
            self.mutate(name, args, data)
        return data


class AgentmemTests(unittest.TestCase):
    def setUp(self):
        fixture = fixtures.CollectionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.fixture = fixture
        fixture.data["history"] = {"mode": "agentmem", "endpoint": "http://localhost:8765/mcp", "scope": "orders"}
        self.request = fixture.request()

    def packet(self):
        from document_agent.collection import collect
        return collect(self.request)

    def test_all_stored_history_is_historical_and_foreign_file_decision_is_excluded(self):
        packet, stub = self.packet(), Stub()
        load_agentmem(self.request, packet, transport=stub)
        self.assertEqual([name for name, _ in stub.calls], ["memory_search", "memory_episode", "memory_file"])
        self.assertEqual(stub.calls[0][1]["scope"], "orders")
        self.assertTrue(packet.history["live_rag_connected"])
        self.assertEqual(packet.history["provider_model_calls"], 0)
        historical = [s for s in packet.sources if s.provenance.get("provider") == "agentmem"]
        self.assertTrue(historical)
        for source in historical:
            self.assertEqual(source.temporal_status, "historical")
            self.assertIsNone(source.locator["message_seq"])
            self.assertFalse(source.provenance["raw_transcript_quote_verified"])
            self.assertIsNone(source.provenance["current_tests_passed"])
        combined = "\n".join(s.content for s in historical)
        self.assertIn("Stored rationale", combined)
        self.assertIn("superseded", combined)
        self.assertIn("historical passed", combined)
        self.assertNotIn("PRIVATE OTHER PROJECT", combined)
        self.assertIn("AGENTMEM_UNSCOPED_DECISIONS_EXCLUDED", [g["code"] for g in packet.gaps])

    def test_scope_or_episode_identity_mismatch_stops_without_mock_fallback(self):
        for stage in ("memory_search", "memory_episode"):
            def mutate(name, args, data):
                if name == stage:
                    ep = data["results"][0]["episode"] if stage == "memory_search" else data
                    ep["project"]["repo_id"] = "wrong-project"
            with self.subTest(stage=stage), self.assertRaises(DocumentError) as error:
                load_agentmem(self.request, self.packet(), transport=Stub(mutate))
            self.assertEqual(error.exception.code, "HISTORY_SCOPE_MISMATCH")

    def test_pagination_preserves_all_pages_and_reports_limit(self):
        def mutate(name, args, data):
            if name == "memory_episode":
                offset = args["l3_offset"]
                data["messages"]["L3"] = {"offset": offset, "total": 3, "items": [{"seq": offset, "result": {"content": f"PAGE-{offset}"}}]}
        for cap in (2, 3):
            packet = self.packet()
            load_agentmem(self.request, packet, transport=Stub(mutate), page_size=1, max_pages=cap)
            coverage = packet.history["episodes"][0]
            self.assertEqual(coverage["records_received"], cap)
            self.assertEqual(coverage["pages_complete"], cap == 3)
            self.assertIn("PAGE-1", "\n".join(s.content for s in packet.sources))

    def test_bad_or_empty_page_rejected(self):
        def mutate(name, args, data):
            if name == "memory_episode":
                data["messages"]["L3"] = {"offset": 0, "total": 3, "items": []}
        with self.assertRaises(DocumentError):
            load_agentmem(self.request, self.packet(), transport=Stub(mutate))

    def test_malformed_project_and_page_objects_are_contract_errors(self):
        for stage in ("memory_search", "memory_episode"):
            def mutate(name, args, data):
                if name == stage:
                    ep = data["results"][0]["episode"] if stage == "memory_search" else data
                    ep["project"] = None
            with self.subTest(stage=stage), self.assertRaises(DocumentError):
                load_agentmem(self.request, self.packet(), transport=Stub(mutate))

    def test_total_deadline_stops_without_fallback(self):
        packet = self.packet()
        with patch("document_agent.history.agentmem.time.monotonic", side_effect=[0, 61]):
            with self.assertRaises(DocumentError) as error:
                load_agentmem(self.request, packet, transport=Stub())
        self.assertEqual(error.exception.code, "AGENTMEM_DEADLINE_EXCEEDED")

    def test_unavailable_decision_index_retains_episode_records(self):
        class Missing(Stub):
            def call(self, name, args):
                if name == "memory_file":
                    error = DocumentError("AGENTMEM_TOOL_ERROR", "Server private details must not leak")
                    error.provider_code = "INDEX_UNAVAILABLE"
                    raise error
                return super().call(name, args)
        packet = self.packet()
        load_agentmem(self.request, packet, transport=Missing())
        self.assertGreater(packet.history["accepted_items"], 0)
        self.assertIn("AGENTMEM_FILE_DECISIONS_UNAVAILABLE", [g["code"] for g in packet.gaps])

    def test_connection_error_stops_preparation(self):
        with patch("document_agent.history.agentmem.Transport.call", side_effect=DocumentError("AGENTMEM_CONNECTION_ERROR", "fixed")):
            with self.assertRaises(DocumentError) as error:
                prepare(self.request)
        self.assertEqual(error.exception.code, "AGENTMEM_CONNECTION_ERROR")
        self.assertFalse(self.request.output_dir.exists())

    def test_missing_explicit_scope_rejected_before_transport(self):
        self.fixture.data["history"].pop("scope")
        with self.assertRaises(DocumentError):
            self.fixture.request()

    def test_budget_records_excluded_sources_without_cutting(self):
        packet = self.packet()
        load_agentmem(self.request, packet, Limits(history_bytes=30), transport=Stub())
        self.assertTrue(packet.excluded)
        self.assertLessEqual(packet.history["bytes"], 30)

    def test_transport_json_rpc_and_structured_fallback_contract(self):
        sent = []
        class Opener:
            def open(inner, request, timeout):
                message = json.loads(request.data)
                sent.append(message)
                data = {"results": []}
                return io.BytesIO(json.dumps({"jsonrpc": "2.0", "id": message["id"], "result": {
                    "content": [{"type": "text", "text": json.dumps(data)}]}}).encode())
        with patch("document_agent.history.agentmem.build_opener", return_value=Opener()):
            result = Transport("http://localhost:8765/mcp").call("memory_search", {"scope": "orders"})
        self.assertEqual(result, {"results": []})
        self.assertEqual(sent[0]["params"]["_meta"]["io.modelcontextprotocol/protocolVersion"], "2026-07-28")
        with self.assertRaises(DocumentError):
            Transport("http://localhost:8765/mcp").call("memory_ask", {})

    def test_bad_response_id_and_raw_server_error_never_expose_details(self):
        for wrong_id in (True, 999):
            class Opener:
                def open(inner, request, timeout):
                    return io.BytesIO(json.dumps({"jsonrpc": "2.0", "id": wrong_id, "result": {"structuredContent": {"results": []}}}).encode())
            with patch("document_agent.history.agentmem.build_opener", return_value=Opener()):
                with self.assertRaises(DocumentError) as error:
                    Transport("http://localhost:8765/mcp").call("memory_search", {})
            self.assertEqual(error.exception.code, "AGENTMEM_RPC_ERROR")
        for url in ("file:///db", "http://user:password@localhost/mcp", "http://localhost/mcp?token=private"):
            with self.assertRaises(DocumentError):
                Transport(url)
