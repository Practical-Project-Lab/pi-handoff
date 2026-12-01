from __future__ import annotations

import re

from ..errors import DocumentError
from ..models import Limits, Packet, Request, Source
from ..safety import clean, decode_text, parse_json, read_bounded, redact, sha


def _locator_valid(locator: dict) -> bool:
    session = isinstance(locator.get("session_id"), str) and bool(locator["session_id"].strip())
    seq = locator.get("message_seq")
    line = locator.get("native_line")
    return bool((session and type(seq) is int and seq >= 0 and isinstance(locator.get("seq_space"), str)
                 and locator["seq_space"].strip())
                or (session and type(line) is int and line > 0)
                or (isinstance(locator.get("source_uri"), str) and locator["source_uri"].strip()))


def load_export(request: Request, packet: Packet, limits: Limits = Limits()) -> None:
    if request.history_mode == "none":
        packet.gaps.append({"code": "HISTORY_NOT_REQUESTED"})
        return
    packet.history = {"status": "error", "live_rag_connected": False, "retrieval_performed": False,
                      "origin_verification": "not_performed"}
    try:
        raw = read_bounded(request.history_path, limits.history_bytes, "HISTORY_TOO_LARGE")
        data = parse_json(decode_text(raw))
        if not isinstance(data, dict) or set(data) - {"schema_version", "repo_id", "sources"}:
            raise DocumentError("HISTORY_SCHEMA_INVALID", "history export의 최상위 형식이 잘못되었습니다.")
        if data.get("schema_version") != "1.0" or data.get("repo_id") != request.repo_id:
            raise DocumentError("HISTORY_SCOPE_MISMATCH", "history export의 버전·저장소가 일치하지 않습니다.")
        items = data.get("sources")
        if not isinstance(items, list) or len(items) > limits.history_items:
            raise DocumentError("HISTORY_ITEMS_INVALID", "history export 항목 개수·형식이 잘못되었습니다.")
        packet.history["export_sha256"] = sha(raw)
        ids = [item.get("source_id") for item in items if isinstance(item, dict)]
        duplicate_ids = {sid for sid in ids if isinstance(sid, str) and ids.count(sid) > 1}
        rejected, accepted = 0, 0
        for index, item in enumerate(items):
            try:
                if not isinstance(item, dict):
                    raise DocumentError("HISTORY_ITEM_INVALID", "과거 기록 항목이 잘못되었습니다.")
                sid, kind, text, locator = (item.get(k) for k in ("source_id", "source_type", "content", "locator"))
                if not isinstance(sid, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{0,79}", sid) or sid in duplicate_ids:
                    raise DocumentError("HISTORY_ID_INVALID", "과거 기록 ID가 중복되거나 잘못되었습니다.")
                if not isinstance(kind, str) or kind not in {"conversation", "decision", "execution"} or item.get("temporal_status") != "historical":
                    raise DocumentError("HISTORY_TEMPORAL_INVALID", "과거 기록은 historical로 제공해야 합니다.")
                if not isinstance(text, str) or not text.strip() or "\x00" in text:
                    raise DocumentError("HISTORY_CONTENT_INVALID", "과거 기록 본문이 잘못되었습니다.")
                if not isinstance(locator, dict) or locator.get("repo_relative_path") or not _locator_valid(locator):
                    raise DocumentError("HISTORY_LOCATOR_INVALID", "원문 좌표가 없거나 코드 좌표와 혼용되었습니다.")
                if locator.get("content_hash") is not None and locator["content_hash"] != sha(text):
                    raise DocumentError("HISTORY_HASH_MISMATCH", "과거 기록 본문 hash가 일치하지 않습니다.")
                provenance = item.get("provenance", {})
                if not isinstance(provenance, dict) or not isinstance(item.get("lifecycle", {}), dict):
                    raise DocumentError("HISTORY_ITEM_INVALID", "과거 기록 metadata 형식이 잘못되었습니다.")
                content = redact(text)
                prefix = "E" if kind == "execution" else "H"
                number = sum(s.source_id.startswith(prefix) for s in packet.sources) + 1
                packet.sources.append(Source(f"{prefix}{number:03d}", kind, content, "historical",
                    {**clean(locator), "content_hash": sha(content), "line_basis": "supplied_historical_content"},
                    {**clean(provenance), "provider_item_id": sid, "export_item_index": index,
                     "origin_verification": "not_performed", "integrity_method": "supplied_content_hash",
                     "lifecycle": clean(item.get("lifecycle", {})), "commands_are_data": True,
                     "redacted": content != text}))
                accepted += 1
            except DocumentError as error:
                rejected += 1
                packet.excluded.append({"history_item_index": index, "reason": error.code})
        packet.history.update(status="partial" if rejected else "loaded", accepted_items=accepted,
                              rejected_items=rejected, supplied_items=len(items))
        if rejected:
            packet.gaps.append({"code": "HISTORY_PARTIALLY_EXCLUDED", "items": rejected})
        packet.history["execution_links"] = execution_links(packet.sources)
    except DocumentError as error:
        packet.history["error"] = error.to_dict()
        packet.gaps.append({"code": error.code, "source_type": "history"})


def execution_links(sources: list[Source]) -> list[dict]:
    """Exact, unique recorded associations only; successful historical logs are not current tests."""
    starts, completions, commands = [], [], []
    for source in sources:
        if source.source_type != "execution":
            continue
        session = source.locator.get("session_id")
        tool = source.provenance.get("tool_call_id") or source.locator.get("tool_call_id")
        start = re.search(r"background with ID:\s*([\w-]+)", source.content)
        task = re.search(r"<task-id>([^<]+)</task-id>", source.content)
        if start and session:
            starts.append((source, session, tool, start[1]))
        if task and session:
            completions.append((source, session, task[1]))
        if source.locator.get("native_component") == "tool_input.command" and session and tool:
            commands.append((source, session, tool))
    links = []
    for source, session, tool, task in starts:
        matching_starts = [x for x in starts if x[1] == session and x[3] == task]
        notes = [x for x in completions if x[1] == session and x[2] == task]
        calls = [x for x in commands if x[1] == session and x[2] == tool]
        exact = bool(tool) and len(matching_starts) == len(notes) == len(calls) == 1
        note = notes[0][0] if exact else None
        code = re.search(r"exit code (-?\d+)", note.content) if note else None
        links.append({"session_id": session, "task_id": task, "start_source_id": source.source_id,
                      "command_source_id": calls[0][0].source_id if exact else None,
                      "completion_source_id": note.source_id if note else None,
                      "association": "exact_unique_session_tool_task" if exact else "unresolved_or_ambiguous",
                      "reported_exit_code": int(code[1]) if code else None,
                      "executed_tree_sha": None, "current_tests_passed": None})
    return links
