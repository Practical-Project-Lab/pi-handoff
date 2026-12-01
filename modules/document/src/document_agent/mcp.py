"""Small, bounded MCP stdio endpoint. All document work belongs to HostService."""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from .errors import DocumentError
from .host import HostService
from .safety import clean, parse_json

PROTOCOLS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
TOOLS = json.loads(Path(__file__).with_name("host-tools.json").read_text(encoding="utf-8"))
MAX_MESSAGE_BYTES = 3_000_000


def validate_arguments(value, schema):
    """Validate the small JSON Schema vocabulary used by our shipped tool schemas."""
    kind = schema["type"]
    valid = ((kind == "object" and isinstance(value, dict)) or (kind == "array" and isinstance(value, list))
             or (kind == "string" and isinstance(value, str)))
    if not valid:
        raise DocumentError("INVALID_ARGUMENTS", "도구 인자의 JSON 형식이 잘못되었습니다.")
    if "enum" in schema and value not in schema["enum"]:
        raise DocumentError("INVALID_ARGUMENTS", "허용되지 않은 인자 값입니다.")
    if kind == "object":
        fields = schema.get("properties", {})
        if set(schema.get("required", [])) - set(value) or set(value) - set(fields):
            raise DocumentError("INVALID_ARGUMENTS", "필수 인자가 없거나 알 수 없는 인자가 있습니다.")
        for name, item in value.items():
            validate_arguments(item, fields[name])
    elif kind == "array":
        if len(value) > schema.get("maxItems", len(value)):
            raise DocumentError("INVALID_ARGUMENTS", "배열 인자 수가 상한을 초과했습니다.")
        for item in value:
            validate_arguments(item, schema["items"])
    elif not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", MAX_MESSAGE_BYTES):
        raise DocumentError("INVALID_ARGUMENTS", "문자열 인자 길이가 잘못되었습니다.")


class MCPServer:
    def __init__(self, service: HostService):
        self.service = service
        self.initialized = False

    @staticmethod
    def error(request_id, code, message):
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}

    def handle(self, message):
        if (not isinstance(message, dict) or message.get("jsonrpc") != "2.0"
                or not isinstance(message.get("method"), str)
                or ("id" in message and (type(message["id"]) not in (str, int)))):
            return self.error(None, -32600, "Invalid Request")
        request_id, method = message.get("id"), message["method"]
        if "id" not in message:
            return None  # Notifications, including cancellation, have no response.
        params = message.get("params", {})
        if not isinstance(params, dict):
            return self.error(request_id, -32602, "Invalid params")
        if method == "initialize":
            version = params.get("protocolVersion")
            if not isinstance(version, str) or not isinstance(params.get("capabilities"), dict) or not isinstance(params.get("clientInfo"), dict):
                return self.error(request_id, -32602, "Invalid initialize params")
            self.initialized = True
            result = {"protocolVersion": version if version in PROTOCOLS else PROTOCOLS[0],
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "handoff-document-agent", "version": "0.3.0rc1"},
                      "instructions": "문서 요청에는 document_prepare → 호스트 모델 작성 → document_complete 순서로 실행합니다. "
                                      "목차·출처 검사와 의미적 사실성 검증을 구분하고 review=required를 알리세요."}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return self.error(request_id, -32002, "Server not initialized")
        elif method == "tools/list":
            result = {"tools": TOOLS}
        elif method == "tools/call":
            tool = next((item for item in TOOLS if item["name"] == params.get("name")), None)
            if tool is None:
                return self.error(request_id, -32602, "Unknown tool")
            try:
                arguments = params.get("arguments", {})
                validate_arguments(arguments, tool["inputSchema"])
                operation = {"document_prepare": self.service.prepare, "document_complete": self.service.complete,
                             "document_discard": self.service.discard}[tool["name"]]
                data = clean(operation(arguments))
                result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}],
                          "structuredContent": data, "isError": data.get("exit_code", 0) != 0}
            except (DocumentError, OSError) as exc:
                detail = exc.to_dict() if isinstance(exc, DocumentError) else {"code": "IO_ERROR", "message": "로컬 파일 처리에 실패했습니다."}
                clarification = getattr(exc, "clarification", None)
                data = {"status": "needs_clarification" if clarification else "failed", "error": detail,
                        **({"clarification": clarification} if clarification else {})}
                result = {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}], "isError": True}
        else:
            return self.error(request_id, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}


def serve(repo_root, *, host="mcp", output_root=None, stdin=None, stdout=None, remote_config=None):
    source = stdin if stdin is not None else sys.stdin.buffer
    sink = stdout if stdout is not None else sys.stdout
    history_config = None
    if os.environ.get("DOCUMENT_AGENTMEM_URL"):
        history_config = {"endpoint": os.environ["DOCUMENT_AGENTMEM_URL"],
                          "scope": os.environ.get("DOCUMENT_MEMORY_SCOPE"), "repo_id": os.environ.get("DOCUMENT_REPO_ID")}
        if not history_config["scope"] or not history_config["repo_id"]:
            raise DocumentError("AGENTMEM_SCOPE_REQUIRED", "agentmem 주소와 함께 DOCUMENT_MEMORY_SCOPE·DOCUMENT_REPO_ID를 설정하세요.")
    service = HostService(Path(repo_root), host=host, output_root=output_root, history_config=history_config,
                          remote_config=remote_config)
    server = MCPServer(service)
    try:
        while True:
            raw = source.readline(MAX_MESSAGE_BYTES + 1)
            if not raw:
                break
            if len(raw) > MAX_MESSAGE_BYTES:
                reply = server.error(None, -32700, "Message too large")
                # Terminate rather than misparse fragments as additional messages.
                sink.write(json.dumps(reply) + "\n")
                sink.flush()
                break
            try:
                message = parse_json(raw.decode("utf-8"))
                reply = server.handle(message)
            except (DocumentError, UnicodeError):
                reply = server.error(None, -32700, "Parse error")
            except Exception:
                # No tracebacks or source/credential fragments on the wire.
                reply = server.error(message.get("id") if isinstance(message, dict) else None, -32603, "Internal error")
            if reply is not None:
                sink.write(json.dumps(reply, ensure_ascii=False) + "\n")
                sink.flush()
    finally:
        service.close()
    return 0
