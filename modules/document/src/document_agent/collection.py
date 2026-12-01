"""Local source collection, adapted from the reviewed read-only Git provider."""
from __future__ import annotations

import ast
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile

from .errors import DocumentError
from .models import Limits, Packet, Request, Source
from .safety import decode_text, read_bounded, redact, relative_path, safe_local, sha
from .target import resolve_target


class GitReader:
    def __init__(self, root: Path, limits: Limits):
        self.root, self.limits = root.resolve(), limits
        self.executable = shutil.which("git")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        self.env.update(LC_ALL="C", GIT_LITERAL_PATHSPECS="1", GIT_TERMINAL_PROMPT="0")

    def command(self, *args: str, allow_nonrepo=False, allow_unborn=False) -> bytes | None:
        if not self.executable:
            raise DocumentError("GIT_UNAVAILABLE", "Git 실행 파일이 없습니다.")
        try:
            with tempfile.TemporaryFile() as output:
                result = subprocess.run([self.executable, "--no-optional-locks", "-c", "core.quotepath=false",
                                         "-c", "core.fsmonitor=false",
                                         "-C", str(self.root), *args], stdout=output, stderr=subprocess.PIPE,
                                        timeout=15, env=self.env, shell=False)
                if result.returncode:
                    if allow_nonrepo and b"not a git repository" in result.stderr.lower():
                        return None
                    if allow_unborn and b"needed a single revision" in result.stderr.lower():
                        return None
                    raise DocumentError("GIT_READ_FAILED", "Git 객체·저장소 읽기에 실패했습니다.")
                output.seek(0)
                raw = output.read(max(self.limits.git_bytes, self.limits.file_bytes) + 1)
                if len(raw) > max(self.limits.git_bytes, self.limits.file_bytes):
                    raise DocumentError("GIT_OUTPUT_TOO_LARGE", "Git 출력 크기 상한을 초과했습니다.")
                return raw
        except subprocess.TimeoutExpired:
            raise DocumentError("GIT_TIMEOUT", "Git 읽기 제한 시간을 초과했습니다.") from None
        except OSError:
            raise DocumentError("GIT_UNAVAILABLE", "Git 명령을 시작할 수 없습니다.") from None

    def snapshot(self, request: Request) -> dict:
        metadata_exists = any((p / ".git").exists() for p in [self.root, *self.root.parents])
        if not self.executable:
            if metadata_exists or request.snapshot_mode == "commit":
                raise DocumentError("GIT_UNAVAILABLE", "Git 저장소 또는 commit을 읽으려면 Git이 필요합니다.")
            return {"mode": "working_tree", "revision": None, "dirty": None, "git_status": "unavailable", "file_hashes": {}}
        top = self.command("rev-parse", "--show-toplevel", allow_nonrepo=True)
        if top is None:
            if metadata_exists:
                raise DocumentError("GIT_READ_FAILED", "Git 메타데이터가 있지만 저장소 읽기에 실패했습니다.")
            if request.snapshot_mode == "commit":
                raise DocumentError("REVISION_UNAVAILABLE", "Git 없는 입력은 working_tree로 명시해야 합니다.")
            return {"mode": "working_tree", "revision": None, "dirty": None, "git_status": "not_a_repository", "file_hashes": {}}
        if Path(decode_text(top).strip()).resolve() != self.root:
            raise DocumentError("REPO_ROOT_MISMATCH", "repo_root는 Git 저장소 최상위 경로여야 합니다.")
        ref = (request.revision or "HEAD") if request.snapshot_mode == "commit" else "HEAD"
        raw_revision = self.command("rev-parse", "--verify", "--end-of-options", ref + "^{commit}",
                                    allow_unborn=request.snapshot_mode == "working_tree")
        revision = raw_revision.decode("ascii").strip() if raw_revision is not None else None
        dirty = bool(self.command("status", "--porcelain=v1", "-z"))
        return {"mode": request.snapshot_mode, "revision": revision, "dirty": dirty,
                "git_status": "available" if revision else "unborn_head", "file_hashes": {}}

    def read(self, path: str, snapshot: dict) -> bytes:
        path = relative_path(path)
        if snapshot["mode"] == "commit":
            revision = snapshot["revision"]
            entry = self.command("ls-tree", "-z", revision, "--", path)
            if not entry or entry.split(b" ", 1)[0] not in {b"100644", b"100755"}:
                raise DocumentError("UNSUPPORTED_GIT_OBJECT", "일반 Git 파일이 없거나 링크·submodule 입력입니다.")
            size = int(self.command("cat-file", "-s", f"{revision}:{path}"))
            if size > self.limits.file_bytes:
                raise DocumentError("SOURCE_TOO_LARGE", "파일 크기 상한을 초과했습니다.")
            return self.command("show", f"{revision}:{path}")
        return read_bounded(safe_local(self.root, path), self.limits.file_bytes, "SOURCE_TOO_LARGE")

    def history(self, paths: tuple[str, ...], snapshot: dict) -> Source | None:
        revision = snapshot["revision"]
        if not revision:
            return None
        log = self.command("log", "-5", "--format=%H %P %cI %s", revision, "--", *paths)
        patch = self.command("show", "--format=fuller", "--no-ext-diff", "--no-textconv", revision, "--", *paths)
        if len(log) + len(patch) > self.limits.git_bytes:
            raise DocumentError("GIT_HISTORY_TOO_LARGE", "Git 변경 근거가 입력 상한을 초과했습니다.")
        if not log.strip() and not patch.strip():
            return None
        text = redact(decode_text(log) + "\n" + decode_text(patch))
        return Source("G001", "git", text, "historical",
                      {"revision": revision, "line_basis": "git_log_and_target_commit_patch", "content_hash": sha(text)},
                      {"provider": "local_git", "method": "git_log_5_and_show", "paths": list(paths),
                       "patch_scope": "target_commit_only", "all_recent_commit_diffs_collected": False})


def python_facts(content: str, source_id: str, kind: str) -> tuple[list[dict], str]:
    """Observe exact source spans. Never execute, infer runtime types, or claim a test pass."""
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        return [], "syntax_unavailable"
    lines, facts, seen = content.splitlines(), [], set()
    for node in ast.walk(tree):
        observation, symbol = None, None
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            observation, symbol = "declaration", node.name
        elif isinstance(node, (ast.If, ast.Return, ast.Raise)):
            observation = type(node).__name__.lower() + "_source"
        elif kind == "test" and (isinstance(node, ast.Assert) or isinstance(node, ast.Call)
                                  and isinstance(node.func, ast.Attribute) and node.func.attr.startswith("assert")):
            observation = "test_expectation_not_run"
        if observation:
            start = node.lineno
            # Keep a declaration/condition line as an observation, not the complete body as proof.
            end = node.end_lineno if observation == "test_expectation_not_run" else start
            quote = "\n".join(lines[start - 1:end])
            key = (start, end, observation)
            if key not in seen:
                facts.append({"kind": observation, "quote": quote, "line_start": start,
                              "line_end": end, "symbol": symbol})
                seen.add(key)
    facts.sort(key=lambda f: (f["line_start"], f["line_end"], f["kind"]))
    for index, fact in enumerate(facts, 1):
        fact["fact_id"] = f"{source_id}:F{index:03d}"
    return facts, "python_syntax_only"


def collect(request: Request, limits: Limits = Limits()) -> Packet:
    from .remote import fetch_snapshot, source_url
    reader = GitReader(request.repo_root, limits)
    snapshot = fetch_snapshot(request) if request.remote else reader.snapshot(request)
    files, resolution = resolve_target(request, reader, snapshot)
    packet = Packet(redact(request.feature), redact(request.question), request.repo_id, list(files), snapshot,
                    target_resolution=resolution)
    if not snapshot["revision"]:
        packet.gaps.append({"code": "GIT_HISTORY_UNAVAILABLE", "git_status": snapshot["git_status"]})
    elif snapshot["dirty"]:
        packet.gaps.append({"code": "DIRTY_WORKTREE", "documented_mode": snapshot["mode"]})
    if request.remote:
        packet.gaps.append({"code": "REMOTE_GIT_SHALLOW_HISTORY", "fetch_depth": 5,
                            "history_complete": False})
    total = 0
    for path, kind in [(p, "code") for p in files] + list(request.sources):
        try:
            raw = reader.read(path, snapshot)
            text = decode_text(raw)
            if not text.strip():
                raise DocumentError("EMPTY_SOURCE", "비어 있는 근거 파일입니다.")
            if total + len(raw) > limits.local_bytes:
                raise DocumentError("EVIDENCE_TOO_LARGE", "전체 로컬 입력 크기 상한을 초과했습니다.")
        except (DocumentError, OSError) as error:
            if kind == "code":
                if isinstance(error, DocumentError):
                    raise
                raise DocumentError("INPUT_UNAVAILABLE", "필수 코드 파일을 읽을 수 없습니다.") from None
            packet.excluded.append({"path": path, "source_type": kind,
                                    "reason": error.code if isinstance(error, DocumentError) else "INPUT_UNAVAILABLE"})
            continue
        total += len(raw)
        expected = resolution.get("selected_hashes", {}).get(path)
        if expected and sha(raw) != expected:
            raise DocumentError("SNAPSHOT_CHANGED", "대상 탐색 이후 코드가 변경되었습니다.")
        content = redact(text)
        prefix = "E" if kind == "execution" else "S"
        number = sum(s.source_id.startswith(prefix) for s in packet.sources) + 1
        sid = f"{prefix}{number:03d}"
        facts, analysis = python_facts(content, sid, kind) if path.endswith(".py") else ([], "not_supported")
        temporal = "historical" if kind == "execution" else "current"
        snapshot["file_hashes"][path] = sha(raw)
        packet.sources.append(Source(sid, kind, content, temporal,
            {"repo_relative_path": path, "revision": snapshot["revision"], "raw_sha256": sha(raw),
             "content_hash": sha(content), "line_start": 1, "line_end": len(content.splitlines()),
             "line_basis": "supplied_historical_file" if temporal == "historical" else "target_snapshot_file"},
            {"provider": "local", "read_method": "git_blob" if snapshot["mode"] == "commit" else "file_bytes",
             "redacted": content != text, "analysis": analysis, "runtime_execution": "not_performed"}, facts))
        if request.remote:
            source = packet.sources[-1]
            source.locator.update(remote_url=request.remote["url"],
                                 source_url=source_url(request.remote["url"], snapshot["revision"], path))
            source.provenance.update(provider="remote_git", requested_ref=request.remote["ref"])
    try:
        git = reader.history(files, snapshot)
        if git:
            if request.remote:
                git.locator["remote_url"] = request.remote["url"]
                git.provenance.update(provider="remote_git", history_complete=False, fetch_depth=5)
            packet.sources.append(git)
        elif snapshot["revision"]:
            packet.gaps.append({"code": "GIT_TARGET_HISTORY_EMPTY", "source_type": "git"})
    except DocumentError as error:
        packet.gaps.append({"code": error.code, "source_type": "git"})
    for kind in ("test", "spec", "api_spec", "convention"):
        if not any(s.source_type == kind for s in packet.sources):
            packet.gaps.append({"code": "SOURCE_NOT_PROVIDED", "source_type": kind})
    recheck(request, packet, limits)
    return packet


def recheck(request: Request, packet: Packet, limits: Limits = Limits()) -> None:
    if sha(read_bounded(request.request_file, 64_000)) != request.request_sha256:
        raise DocumentError("REQUEST_CHANGED", "실행 중 요청 파일이 변경되었습니다.")
    reader = GitReader(request.repo_root, limits)
    for path, digest in packet.snapshot["file_hashes"].items():
        if sha(reader.read(path, packet.snapshot)) != digest:
            raise DocumentError("SNAPSHOT_CHANGED", "수집·생성 중 입력 파일이 변경되었습니다.")
    if request.history_path and packet.history.get("export_sha256"):
        if sha(read_bounded(request.history_path, limits.history_bytes)) != packet.history["export_sha256"]:
            raise DocumentError("HISTORY_EXPORT_CHANGED", "과거 기록 export가 실행 중 변경되었습니다.")
