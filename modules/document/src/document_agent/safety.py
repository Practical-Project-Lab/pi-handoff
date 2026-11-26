from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import stat

from .errors import DocumentError

PROTECTED = {".git", ".agents", ".codex", ".aws", "rag_prototype", "rag-prototype"}


def sha(value: str | bytes) -> str:
    return hashlib.sha256(value.encode("utf-8") if isinstance(value, str) else value).hexdigest()


def redact(text: str) -> str:
    text = re.sub(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----",
                  lambda m: "[MASKED_PRIVATE_KEY]" + "\n" * m[0].count("\n"), text)
    text = re.sub(r"\b(?:sk-[A-Za-z0-9_-]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|hf_[A-Za-z0-9]{30,})",
                  "[MASKED]", text)
    return re.sub(r"(?im)(\b(?:api[_-]?key|secret|password|access_token)\b\s*[:=]\s*)[^\r\n]+",
                  r"\1[MASKED]", text)


def clean(value):
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, list):
        return [clean(item) for item in value]
    if isinstance(value, dict):
        return {key: clean(item) for key, item in value.items()}
    return value


def relative_path(value: str) -> str:
    if not isinstance(value, str):
        raise DocumentError("INVALID_PATH", "저장소 상대경로 문자열이 필요합니다.")
    text = value.replace("\\", "/")
    parts = PurePosixPath(text).parts
    if (not text or text in {".", ".."} or text.startswith("/") or ":" in text
            or any(ord(c) < 32 or c == "`" for c in text) or ".." in parts):
        raise DocumentError("INVALID_PATH", "인용 가능한 저장소 상대경로가 필요합니다.")
    if any(p.lower() in PROTECTED or p.lower() == ".env" or p.lower().startswith(".env.") for p in parts):
        raise DocumentError("PROTECTED_INPUT", "보호 경로와 환경 비밀 파일은 수집하지 않습니다.")
    return PurePosixPath(text).as_posix()


def safe_local(root: Path, relative: str) -> Path:
    relative = relative_path(relative)
    root = root.resolve()
    current = root
    for part in PurePosixPath(relative).parts:
        current = current / part
        attrs = getattr(current.lstat(), "st_file_attributes", 0) if current.exists() else 0
        if current.is_symlink() or attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
            raise DocumentError("SYMLINK_INPUT", "심볼릭 링크·junction 입력은 지원하지 않습니다.")
    path = current.resolve()
    if not path.is_relative_to(root):
        raise DocumentError("PATH_OUTSIDE_ROOT", "입력 경로가 저장소 밖을 가리킵니다.")
    return path


def read_bounded(path: Path, limit: int, code: str = "INPUT_TOO_LARGE") -> bytes:
    try:
        if not path.is_file():
            raise DocumentError("INPUT_UNAVAILABLE", "입력 파일을 읽을 수 없습니다.")
        with path.open("rb") as stream:
            raw = stream.read(limit + 1)
    except OSError:
        raise DocumentError("INPUT_UNAVAILABLE", "입력 파일을 읽을 수 없습니다.") from None
    if len(raw) > limit:
        raise DocumentError(code, "입력 크기 상한을 초과했습니다.")
    return raw


def decode_text(raw: bytes) -> str:
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeError:
        raise DocumentError("INVALID_ENCODING", "UTF-8 텍스트 파일이 필요합니다.") from None
    if "\x00" in text:
        raise DocumentError("BINARY_INPUT", "바이너리 파일은 수집하지 않습니다.")
    return text


def parse_json(raw: str) -> object:
    def unique(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result
    try:
        value = json.loads(raw, object_pairs_hook=unique, parse_constant=lambda _: (_ for _ in ()).throw(ValueError()))
        pending = [(value, 0)]
        while pending:
            item, depth = pending.pop()
            if depth > 50:
                raise ValueError("JSON nesting limit")
            if isinstance(item, dict):
                pending.extend((child, depth + 1) for child in item.values())
            elif isinstance(item, list):
                pending.extend((child, depth + 1) for child in item)
        return value
    except (ValueError, TypeError, RecursionError):
        raise DocumentError("INVALID_JSON", "중복 필드 없는 유효한 JSON이 필요합니다.") from None
