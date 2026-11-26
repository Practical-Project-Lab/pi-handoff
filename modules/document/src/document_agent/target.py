"""Bounded lexical code discovery. Reads the same snapshot as evidence collection."""
from __future__ import annotations

import ast
import os
from pathlib import Path, PurePosixPath
import re

from .errors import DocumentError
from .safety import PROTECTED, decode_text, redact, relative_path, safe_local, sha

EXTENSIONS = {".py", ".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx", ".cs", ".java",
              ".kt", ".go", ".rs", ".rb", ".php", ".c", ".h", ".cpp", ".hpp", ".vue", ".svelte"}
EXCLUDED = PROTECTED | {"node_modules", "__pycache__", ".venv", "venv", "dist", "build",
                        "artifacts", "outputs", "verification", ".runtime", "coverage", ".cache"}
STOP = {"the", "a", "an", "is", "are", "of", "to", "and", "in", "for", "how", "does", "do",
        "explain", "please", "code", "function", "flow", "implementation", "현재", "구현", "코드",
        "함수", "기능", "흐름", "설명", "설명해", "설명해줘", "알려줘", "어떻게", "처리", "동작", "해줘"}
# Search expansions find candidates only; they never assert what the code does.
ALIASES = {"결제": ["payment", "checkout"], "취소": ["cancel", "cancellation"],
           "주문": ["order"], "환불": ["refund"], "로그인": ["login", "signin"],
           "인증": ["auth", "authentication"], "로그": ["logger", "logging"],
           "필터": ["filter"], "검색": ["search", "retrieve"], "문서": ["document"],
           "저장": ["save", "store"], "검증": ["validate", "validation"], "업로드": ["upload"]}


def query_terms(question: str) -> list[str]:
    terms = []
    for token in re.findall(r"[A-Za-z_][A-Za-z0-9_]*|[가-힣]{2,}", question):
        if re.fullmatch(r"[가-힣]+", token):
            token = re.sub(r"(?:에서는|에서|으로|이란|이랑|하고|하는|은|는|이|가|을|를|의|과|와|도)$", "", token)
        token = token.casefold()
        if len(token) > 1 and token not in STOP:
            terms.append(token)
    for word, alternatives in ALIASES.items():
        if word in terms:
            terms.extend(alternatives)
    return list(dict.fromkeys(terms))


def eligible(path: str) -> bool:
    p = PurePosixPath(path)
    return (p.suffix.lower() in EXTENSIONS and not any(part.lower() in EXCLUDED or part.startswith(".") for part in p.parts)
            and not any(part.lower().startswith(".env") for part in p.parts))


def candidates(reader, snapshot: dict) -> list[str]:
    limits = reader.limits
    paths = []
    if snapshot["mode"] == "commit":
        raw = reader.command("ls-tree", "-r", "-z", snapshot["revision"])
        for record in raw.split(b"\0"):
            if not record:
                continue
            header, name = record.split(b"\t", 1)
            if header.split(b" ", 1)[0] in {b"100644", b"100755"}:
                path = decode_text(name)
                if eligible(path):
                    paths.append(relative_path(path))
    else:
        count = 0
        def failed(_error):
            raise DocumentError("TARGET_SEARCH_UNAVAILABLE", "일부 디렉터리를 읽을 수 없어 대상을 확정할 수 없습니다.")
        for root, directories, files in os.walk(reader.root, followlinks=False, onerror=failed):
            count += len(directories) + len(files)
            if count > limits.search_entries:
                raise DocumentError("TARGET_SEARCH_LIMIT", "탐색 경로 상한을 초과했습니다. 프로젝트 범위를 좁혀 주세요.")
            allowed = []
            for name in sorted(directories):
                if name.lower() in EXCLUDED or name.startswith("."):
                    continue
                path = (Path(root) / name).relative_to(reader.root).as_posix()
                try:
                    safe_local(reader.root, path)
                except DocumentError:
                    continue
                allowed.append(name)
            directories[:] = allowed
            for name in sorted(files):
                path = (Path(root) / name).relative_to(reader.root).as_posix()
                if eligible(path):
                    try:
                        safe_local(reader.root, path)
                    except DocumentError:
                        continue
                    paths.append(relative_path(path))
    if len(paths) > limits.search_files:
        raise DocumentError("TARGET_SEARCH_LIMIT", "탐색 코드 파일 상한을 초과했습니다. 프로젝트 범위를 좁혀 주세요.")
    return sorted(paths)


def rank(path: str, content: str, terms: list[str]) -> tuple[int, list[str]]:
    identifiers = set(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", content))
    if path.endswith(".py"):
        try:
            identifiers.update(node.name for node in ast.walk(ast.parse(content))
                               if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)))
        except (SyntaxError, ValueError, RecursionError):
            pass
    names = {name.casefold() for name in identifiers}
    names.update(part for name in identifiers
                 for part in re.sub(r"([a-z])([A-Z])", r"\1_\2", name).casefold().split("_") if part)
    body, location = content.casefold(), path.casefold()
    hits, score = [], 0
    for term in terms:
        points = 12 if term in names else 0
        points += 8 if term in location else 0
        points += 1 if term in body else 0
        if points:
            hits.append(term)
            score += points
    return score, hits


def resolve_target(request, reader, snapshot: dict) -> tuple[tuple[str, ...], dict]:
    if request.files:
        return request.files, {"method": "explicit", "selected_files": list(request.files)}
    query = request.feature + "\n" + request.question if request.remote else request.question
    terms = query_terms(redact(query))
    ranked, skipped, hashes = [], [], {}
    total = 0
    paths = candidates(reader, snapshot)
    test_query = bool(re.search(r"\btests?\b|테스트", request.question, re.I))
    for path in paths:
        p = PurePosixPath(path)
        if not test_query and (any(part.lower() in {"test", "tests", "__tests__"} for part in p.parts)
                               or re.search(r"(^test_|[._]test\.|[._]spec\.|_test\.)", p.name, re.I)):
            continue
        try:
            raw = reader.read(path, snapshot)
            total += len(raw)
            if total > reader.limits.search_bytes:
                raise DocumentError("TARGET_SEARCH_LIMIT", "탐색 입력 상한을 초과했습니다. 프로젝트 범위를 좁혀 주세요.")
            content = decode_text(raw)
        except DocumentError as error:
            if error.code not in {"INVALID_ENCODING", "BINARY_INPUT", "SOURCE_TOO_LARGE"}:
                raise
            skipped.append({"path": path, "reason": error.code})
            continue
        score, hits = rank(path, content, terms)
        if score:
            ranked.append({"path": path, "score": score, "matched_terms": hits})
            hashes[path] = sha(raw)
    ranked.sort(key=lambda c: (-c["score"], c["path"]))
    report = {"method": "lexical", "terms": terms, "candidates": ranked[:5], "scanned_files": len(paths),
              "skipped_files": skipped, "snapshot_revision": snapshot["revision"],
              "limitations": ["키워드·식별자 기반 후보 탐색이며 의미 검색·호출 그래프 분석은 수행하지 않습니다."]}
    if not ranked:
        error = DocumentError("TARGET_NOT_FOUND", "질문과 연결되는 코드를 찾지 못했습니다. 기능명·함수명 또는 대상 파일을 알려 주세요.")
    elif len(ranked) > 1 and ranked[1]["score"] >= ranked[0]["score"] * 0.85:
        error = DocumentError("TARGET_AMBIGUOUS", "비슷한 코드 후보가 여러 개입니다. 대상 파일이나 기능을 선택해 주세요.")
    else:
        selected = ranked[0]["path"]
        report.update(selected_files=[selected], selected_hashes={selected: hashes[selected]})
        return (selected,), report
    error.clarification = {"question": str(error), "options": ranked[:5], "resolution": report}
    raise error
