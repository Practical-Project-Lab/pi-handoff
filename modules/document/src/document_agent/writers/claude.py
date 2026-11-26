"""Single-attempt Messages API Markdown writer. Uses no SDK retry defaults."""
from __future__ import annotations

from dataclasses import dataclass
import json
import math
import os
import re
import socket
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request as HttpRequest, build_opener

from ..errors import DocumentError
from ..models import Limits
from ..safety import clean, parse_json, sha

ENDPOINT = "https://api.anthropic.com/v1/messages"
API_VERSION = "2026-10-21"
DEFAULT_MODEL = "claude-haiku-5-5"
# Verified in official model documentation 2026-11-18; other models require explicit context_tokens.
KNOWN_CONTEXT = {DEFAULT_MODEL: 1_000_000}


@dataclass(frozen=True)
class WriterSettings:
    model: str = DEFAULT_MODEL
    max_tokens: int = 4096
    timeout: float = 120
    context_tokens: int | None = None

    def __post_init__(self):
        if not isinstance(self.model, str) or not re.fullmatch(r"claude-[A-Za-z0-9._-]{1,150}", self.model):
            raise DocumentError("WRITER_CONFIG_INVALID", "유효한 Claude 모델 이름이 필요합니다.")
        if type(self.max_tokens) is not int or not 1 <= self.max_tokens <= 4096:
            raise DocumentError("WRITER_CONFIG_INVALID", "출력 토큰 상한은 1~4096입니다.")
        if type(self.timeout) not in {int, float} or not math.isfinite(self.timeout) or not 0 < self.timeout <= 240:
            raise DocumentError("WRITER_CONFIG_INVALID", "timeout은 0~240초여야 합니다.")
        if self.context_tokens is not None and (type(self.context_tokens) is not int or self.context_tokens < 1):
            raise DocumentError("WRITER_CONFIG_INVALID", "입력 문맥 예산은 양의 정수여야 합니다.")


def build_request(messages: list[dict], settings: WriterSettings) -> dict:
    if (not isinstance(messages, list) or len(messages) != 2 or any(not isinstance(m, dict) for m in messages)
            or [m.get("role") for m in messages] != ["system", "user"]
            or not all(isinstance(m.get("content"), str) and m["content"].strip() for m in messages)):
        raise DocumentError("WRITER_MESSAGES_INVALID", "system/user 메시지 한 쌍이 필요합니다.")
    return {"model": settings.model, "max_tokens": settings.max_tokens, "system": messages[0]["content"],
            "messages": [messages[1]], "stream": False, "thinking": {"type": "disabled"}}


def budget_report(messages: list[dict], settings: WriterSettings) -> dict:
    build_request(messages, settings)
    context = settings.context_tokens or KNOWN_CONTEXT.get(settings.model)
    estimate = sum(len(m["content"].encode("utf-8")) for m in messages) + 1024
    required = estimate + settings.max_tokens + 2048
    if context is None:
        raise DocumentError("CONTEXT_BUDGET_UNKNOWN", "이 모델의 context-tokens를 명시해야 합니다.")
    if required > context:
        raise DocumentError("CONTEXT_BUDGET_EXCEEDED", "입력 추정량·출력 예약·여유분이 문맥 예산을 초과했습니다.")
    return {"context_tokens": context, "input_tokens_exact": None, "input_tokens_estimate": estimate,
            "estimate_method": "conservative_utf8_bytes_plus_1024_not_tokenizer_measurement",
            "output_tokens_reserved": settings.max_tokens, "margin_tokens": 2048,
            "context_source": "caller" if settings.context_tokens else "official_model_docs_2026-11-18"}


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise DocumentError("WRITER_REDIRECT_FORBIDDEN", "인증 정보를 다른 주소로 전달하지 않습니다.")


class ClaudeWriter:
    name = "anthropic-messages-markdown"
    is_mock = False

    def __init__(self, settings: WriterSettings, limits: Limits = Limits()):
        self.settings, self.limits = settings, limits
        self.attempted = False
        self.response = None
        self.text = None
        self.receipt = {"status": "not_started", "requests": 0, "automatic_retries": 0,
                        "provider": self.name, "model": settings.model, "api_version": API_VERSION,
                        "usage": None, "stop_reason": None, "transport_is_mock": False}

    def preflight(self, messages) -> dict:
        report = budget_report(messages, self.settings)
        if not os.environ.get("ANTHROPIC_API_KEY", "").strip():
            raise DocumentError("API_KEY_MISSING", "현재 프로세스에 ANTHROPIC_API_KEY가 없습니다.")
        return report

    def complete(self, messages: list[dict]) -> str:
        if self.attempted:
            raise DocumentError("SINGLE_ATTEMPT_ONLY", "동일 writer는 한 번만 호출할 수 있습니다.")
        budget = self.preflight(messages)
        body = build_request(messages, self.settings)
        key = os.environ["ANTHROPIC_API_KEY"].strip()
        request = HttpRequest(ENDPOINT, data=json.dumps(body, ensure_ascii=False).encode("utf-8"), method="POST",
                              headers={"Authorization": "Bearer " + key, "anthropic-version": API_VERSION,
                                       "Content-Type": "application/json"})
        self.attempted = True
        self.receipt.update(status="failed", requests=1, budget=budget,
                            request_body_sha256=sha(request.data))
        try:
            opener = build_opener(ProxyHandler({}), NoRedirect())
            with opener.open(request, timeout=self.settings.timeout) as stream:
                raw = stream.read(self.limits.response_bytes + 1)
            if len(raw) > self.limits.response_bytes:
                raise DocumentError("WRITER_RESPONSE_TOO_LARGE", "API 응답 크기 상한을 초과했습니다.")
            response = parse_json(raw.decode("utf-8").replace(key, "[MASKED_API_KEY]"))
            if not isinstance(response, dict):
                raise DocumentError("WRITER_RESPONSE_INVALID", "API 응답 객체가 없습니다.")
            self.response = clean(response)
            self.receipt.update(response_id=self.response.get("id"), response_model=self.response.get("model"),
                                stop_reason=self.response.get("stop_reason"), usage=self.response.get("usage"))
            blocks = self.response.get("content")
            if not isinstance(blocks, list):
                raise DocumentError("WRITER_RESPONSE_INVALID", "API content 배열이 없습니다.")
            self.text = "".join(b["text"] for b in blocks if isinstance(b, dict) and b.get("type") == "text"
                                and isinstance(b.get("text"), str))
            if self.response.get("stop_reason") != "end_turn":
                self.receipt["status"] = "incomplete"
                raise DocumentError("WRITER_INCOMPLETE", "잘림·거부·도구 요청 응답을 정상 완료로 처리하지 않습니다.")
            if not self.text.strip():
                raise DocumentError("WRITER_EMPTY_DOCUMENT", "API 응답에 Markdown 문서가 없습니다.")
            self.receipt["status"] = "succeeded"
            return self.text
        except DocumentError:
            raise
        except HTTPError as error:
            self.receipt["http_status"] = error.code
            raise DocumentError("WRITER_HTTP_ERROR", "API HTTP 오류가 발생했습니다. 자동 재시도하지 않습니다.") from None
        except (TimeoutError, socket.timeout):
            raise DocumentError("WRITER_TIMEOUT", "API 호출 제한 시간이 지났습니다. 자동 재시도하지 않습니다.") from None
        except (URLError, OSError):
            raise DocumentError("WRITER_NETWORK_ERROR", "API 네트워크 호출에 실패했습니다.") from None
        except (UnicodeError, ValueError, TypeError):
            raise DocumentError("WRITER_RESPONSE_INVALID", "API 응답을 해석할 수 없습니다.") from None
        except Exception:
            raise DocumentError("WRITER_TRANSPORT_ERROR", "API 전송에 실패했습니다.") from None
