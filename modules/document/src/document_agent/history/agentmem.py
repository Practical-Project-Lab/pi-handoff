"""Read-only agentmem adapter. Stored records only; no server LLM or database writes.

Project scope and GitHub repo_id are explicitly distinct. Server-provided summaries,
decisions, and reasons are historical records, never verified transcript quotations.
"""
from __future__ import annotations

import json
import socket
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request as HttpRequest, build_opener

from ..errors import DocumentError
from ..models import Limits, Source
from ..safety import clean, parse_json, redact, sha

PROTOCOL_VERSION = "2026-07-28"  # Team agentmem stateless HTTP contract.


def require(condition, code="AGENTMEM_RESULT_INVALID"):
    if not condition:
        raise DocumentError(code, "agentmem의 범위·응답 계약을 확인할 수 없습니다.")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        raise DocumentError("AGENTMEM_REDIRECT_FORBIDDEN", "agentmem 주소 이동은 허용하지 않습니다.")


class Transport:
    def __init__(self, endpoint, limits=Limits(), timeout=15):
        try:
            url = urlsplit(endpoint)
            valid = url.scheme in {"http", "https"} and bool(url.hostname) and not url.username and not url.password and not url.fragment and not url.query
        except (TypeError, ValueError):
            valid = False
        require(valid, "AGENTMEM_URL_INVALID")
        self.endpoint, self.limits, self.timeout, self.sequence = endpoint, limits, timeout, 0

    def call(self, name, arguments):
        require(name in {"memory_status", "memory_search", "memory_episode", "memory_file"}, "AGENTMEM_TOOL_FORBIDDEN")
        self.sequence += 1
        body = {"jsonrpc": "2.0", "id": self.sequence, "method": "tools/call", "params": {
            "_meta": {"io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION}, "name": name, "arguments": arguments}}
        request = HttpRequest(self.endpoint, data=json.dumps(body).encode("utf-8"), method="POST",
                              headers={"Content-Type": "application/json", "Accept": "application/json"})
        try:
            with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=self.timeout) as stream:
                raw = stream.read(self.limits.history_bytes + 1)
            require(len(raw) <= self.limits.history_bytes, "HISTORY_TOO_LARGE")
            message = parse_json(raw.decode("utf-8"))
            require(isinstance(message, dict) and message.get("jsonrpc") == "2.0" and type(message.get("id")) is int
                    and message["id"] == self.sequence and "error" not in message, "AGENTMEM_RPC_ERROR")
            result = message.get("result")
            require(isinstance(result, dict))
            data = result.get("structuredContent")
            if data is None:
                blocks = [b for b in result.get("content", []) if isinstance(b, dict) and b.get("type") == "text"]
                require(len(blocks) == 1 and isinstance(blocks[0].get("text"), str))
                data = parse_json(blocks[0]["text"])
            require(isinstance(data, dict))
            if result.get("isError") or data.get("error"):
                error = DocumentError("AGENTMEM_TOOL_ERROR", "agentmem 도구가 오류를 반환했습니다.")
                provider_code = data.get("error", {}).get("code") if isinstance(data.get("error"), dict) else None
                error.provider_code = provider_code if provider_code in {"INDEX_UNAVAILABLE", "NOT_FOUND"} else None
                raise error
            return data
        except DocumentError:
            raise
        except (HTTPError, URLError, OSError, socket.timeout, UnicodeError, ValueError, TypeError):
            raise DocumentError("AGENTMEM_CONNECTION_ERROR", "agentmem 연결 또는 응답 처리에 실패했습니다.") from None


def scope_store(call, scope, history, packet):
    """True when agentmem keeps `scope` in a store of its own (layout per_project): every record it returns for that scope
    belongs to the project. A scope agentmem does not know stops here instead of searching nothing."""
    try:
        status = call("memory_status", {})
    except DocumentError as error:
        if error.code not in {"AGENTMEM_TOOL_ERROR", "AGENTMEM_RPC_ERROR"}:   # older server: no status, keep the strict rule
            raise
        status = {}
    projects = status.get("projects") if status.get("layout") == "per_project" else None
    if isinstance(projects, dict):
        if scope not in projects:
            names = ", ".join(sorted(str(name) for name in projects)[:20]) or "(없음)"
            raise DocumentError("AGENTMEM_SCOPE_UNKNOWN", f"agentmem에 '{scope}' 프로젝트가 없습니다. 사용할 수 있는 scope: {names}")
        history["scope_isolation"] = "project_store"
        return True
    history["scope_isolation"] = "unverified"
    packet.gaps.append({"code": "AGENTMEM_SCOPE_NOT_ISOLATED"})
    return False


def fetch_episode(call, eid, page_size):
    """the episode with as much detail as fits the response limit: L1+L2+L3, then without L2, then L1 only.
    Returns (arguments used, episode or None, omitted parts)."""
    for detail, omitted in ((["L1", "L2", "L3"], []), (["L1", "L3"], ["L2"]), (["L1"], ["L2", "L3"])):
        args = {"episode_id": eid, "detail": detail}
        if "L3" in detail:
            args.update(l3_offset=0, l3_limit=page_size)
        try:
            return args, call("memory_episode", args), omitted
        except DocumentError as error:
            if error.code != "HISTORY_TOO_LARGE":
                raise
    return None, None, ["L1", "L2", "L3"]


def load_agentmem(request, packet, limits=Limits(), *, transport=None, max_pages=20, page_size=50):
    scope = request.history_config.get("scope")
    require(isinstance(scope, str) and bool(scope.strip()) and bool(request.repo_id), "AGENTMEM_SCOPE_REQUIRED")
    transport = transport or Transport(request.history_config.get("endpoint"), limits)
    started = time.monotonic()
    def call(name, args):
        require(time.monotonic() - started < 60, "AGENTMEM_DEADLINE_EXCEEDED")
        result = transport.call(name, args)
        require(isinstance(result, dict))
        return result
    def project_scope(record):
        project = record.get("project")
        require(isinstance(project, dict), "AGENTMEM_EPISODE_INVALID")
        return project.get("repo_id")
    history = {"provider": "agentmem", "scope": scope, "repo_id": request.repo_id,
               "live_rag_connected": True, "retrieval_performed": True, "provider_model_calls": 0,
               "origin_verification": "not_performed", "completeness": "unknown", "episodes": [], "files": []}
    packet.history = history
    packet.gaps.extend({"code": code} for code in ["HISTORICAL_RECORDS_NOT_CURRENT_VERIFICATION",
                       "AGENTMEM_FILE_SEARCH_MAY_OMIT_UNMODIFIED_DISCUSSIONS", "AGENTMEM_SUMMARIES_NOT_RAW_TRANSCRIPTS"])
    isolated = scope_store(call, scope, history, packet)
    searched = call("memory_search", {"query": request.feature + "\n" + request.question,
                                                "scope": scope, "files": packet.target_files, "limit": 5})
    hits = searched.get("results")
    require(isinstance(hits, list))
    if len(hits) >= 5:
        packet.gaps.append({"code": "AGENTMEM_SEARCH_LIMIT", "limit": 5})
    history["status"] = "partial" if hits else "not_found"
    history["index"] = clean(searched.get("index", {}))
    known_decisions, seen = {}, set()
    used_bytes, used_items = 0, 0

    def add(kind, content, episode, pointer, *, call="memory_episode", args=None, metadata=None):
        nonlocal used_bytes, used_items
        if content is None or content == "" or content == [] or content == {}:
            return
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False, indent=2)
        text = redact(text)
        count = len(text.encode("utf-8"))
        if used_bytes + count > limits.history_bytes or used_items >= limits.history_items:
            packet.excluded.append({"source_type": kind, "reason": "HISTORY_BUDGET", "json_pointer": pointer})
            return
        used_bytes += count
        used_items += 1
        prefix = "E" if kind == "execution" else "H"
        sid = f"{prefix}{sum(s.source_id.startswith(prefix) for s in packet.sources) + 1:03d}"
        packet.sources.append(Source(sid, kind, text, "historical",
            {"session_id": episode.get("session_id"), "episode_id": episode.get("episode_id"),
             "message_seq": None, "source_uri": request.history_config.get("endpoint"),
             "tool_name": call, "tool_arguments": args or {"episode_id": episode.get("episode_id")},
             "json_pointer": pointer, "content_hash": sha(text), "line_basis": "stored_agentmem_response_projection"},
            {"provider": "agentmem", "scope": scope, "origin_verification": "not_performed",
             "response_sha256": sha(json.dumps(episode, ensure_ascii=False, sort_keys=True)),
             "raw_transcript_quote_verified": False, "commands_are_data": True,
             "current_tests_passed": None, **clean(metadata or {})}))

    for hit in hits[:5]:
        summary = hit.get("episode") if isinstance(hit, dict) else None
        require(isinstance(summary, dict))
        eid, session = summary.get("episode_id"), summary.get("session_id")
        require(isinstance(eid, str) and eid and eid not in seen and isinstance(session, str) and session, "AGENTMEM_EPISODE_INVALID")
        require(project_scope(summary) == scope, "HISTORY_SCOPE_MISMATCH")
        seen.add(eid)
        args, episode, omitted = fetch_episode(call, eid, page_size)
        if episode is None:
            packet.gaps.append({"code": "AGENTMEM_EPISODE_TOO_LARGE", "episode_id": eid})
            history["episodes"].append({"episode_id": eid, "records_received": 0, "records_total": None, "pages": 0,
                                        "pages_complete": False, "omitted": ["L1", "L2", "L3"]})
            continue
        require(episode.get("episode_id") == eid and episode.get("session_id") == session and project_scope(episode) == scope,
                "HISTORY_SCOPE_MISMATCH")
        messages = episode.get("messages", {})
        require(isinstance(messages, dict), "AGENTMEM_EPISODE_INVALID")
        l1 = messages.get("L1")
        l2 = [] if "L2" in omitted else messages.get("L2")
        l3 = {"offset": 0, "total": 0, "items": []} if "L3" in omitted else messages.get("L3")
        require(isinstance(l1, dict) and isinstance(l2, list) and isinstance(l3, dict), "AGENTMEM_EPISODE_INVALID")
        for part in omitted:
            packet.gaps.append({"code": f"AGENTMEM_{part}_TOO_LARGE", "episode_id": eid})
        for field in ("request", "summary", "final_reply", "decisions"):
            kind = "decision" if field == "decisions" else "conversation"
            add(kind, l1.get(field), episode, "/messages/L1/" + field, args=args,
                metadata={"record_kind": field, "truncated": l1.get("final_reply_truncated") if field == "final_reply" else None})
        decisions = l1.get("decisions", [])
        require(isinstance(decisions, list))
        for decision in decisions:
            require(isinstance(decision, dict) and isinstance(decision.get("id"), str) and isinstance(decision.get("text"), str))
            known_decisions.setdefault(decision["id"], []).append((decision["text"], episode))
        add("conversation", l2, episode, "/messages/L2", args=args,
            metadata={"record_kind": "historical_code_changes", "current_code": False})
        add("execution", episode.get("modifications"), episode, "/modifications", args=args,
            metadata={"record_kind": "historical_modifications"})
        offset, total, pages = 0, l3.get("total"), 0
        require(type(total) is int and total >= 0, "AGENTMEM_EPISODE_INVALID")
        while True:
            items = l3.get("items")
            require(l3.get("offset") == offset and l3.get("total") == total and isinstance(items, list)
                    and len(items) <= page_size and offset + len(items) <= total
                    and (bool(items) or offset == total), "AGENTMEM_EPISODE_INVALID")
            add("execution", items, episode, "/messages/L3/items", args=args,
                metadata={"record_kind": "historical_tool_records", "offset": offset, "total": total})
            offset += len(items)
            pages += 1
            if offset == total or pages >= max_pages or used_bytes >= limits.history_bytes or used_items >= limits.history_items:
                break
            args = {"episode_id": eid, "detail": ["L3"], "l3_offset": offset, "l3_limit": page_size}
            try:
                page = call("memory_episode", args)
            except DocumentError as error:
                if error.code != "HISTORY_TOO_LARGE":
                    raise
                packet.gaps.append({"code": "AGENTMEM_L3_PAGE_TOO_LARGE", "episode_id": eid, "offset": offset})
                break
            require(page.get("episode_id") == eid and page.get("session_id") == session and project_scope(page) == scope,
                    "HISTORY_SCOPE_MISMATCH")
            episode = page
            page_messages = page.get("messages")
            require(isinstance(page_messages, dict) and isinstance(page_messages.get("L3"), dict), "AGENTMEM_EPISODE_INVALID")
            l3 = page_messages["L3"]
        history["episodes"].append({"episode_id": eid, "records_received": offset, "records_total": None if "L3" in omitted else total,
                                    "pages": pages, "pages_complete": offset == total and "L3" not in omitted, "omitted": omitted})
        if offset < total:
            packet.gaps.append({"code": "AGENTMEM_PAGE_LIMIT", "episode_id": eid, "received": offset, "total": total})
    for file in packet.target_files:
        args = {"file": file, "scope": scope, "question": request.question, "limit": 20}
        try:
            result = call("memory_file", args)
        except DocumentError as error:
            if error.code != "AGENTMEM_TOOL_ERROR" or getattr(error, "provider_code", None) not in {"INDEX_UNAVAILABLE", "NOT_FOUND"}:
                raise
            packet.gaps.append({"code": "AGENTMEM_FILE_DECISIONS_UNAVAILABLE", "path": file})
            continue
        decisions = result.get("decisions")
        require(result.get("file") == file and isinstance(decisions, list))
        rejected = 0
        for index, decision in enumerate(decisions[:20]):
            require(isinstance(decision, dict) and isinstance(decision.get("id"), str) and isinstance(decision.get("text"), str))
            matches = known_decisions.get(decision["id"], [])
            matched = next((ep for text, ep in matches if text == decision["text"]), None)
            if matched is None and not isolated:
                rejected += 1
                continue
            add("decision", decision, result, f"/decisions/{index}", call="memory_file", args=args,
                metadata={"record_kind": "decision_context", "related_episode_id": matched.get("episode_id") if matched else None,
                          "scope_basis": "matched_episode" if matched else "agentmem_project_store",
                          "reason_is_stored_explanation_not_quote": True})
        history["files"].append({"path": file, "decisions_received": len(decisions), "scope_unresolved": rejected,
                                  "limit_reached": len(decisions) >= 20})
        if rejected:
            packet.gaps.append({"code": "AGENTMEM_UNSCOPED_DECISIONS_EXCLUDED", "path": file, "count": rejected})
    history.update(accepted_items=used_items, bytes=used_bytes)
