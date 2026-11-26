from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path

from .errors import DocumentError
from .safety import decode_text, parse_json, read_bounded, relative_path, sha


@dataclass(frozen=True)
class Limits:
    file_bytes: int = 200_000
    local_bytes: int = 400_000
    history_bytes: int = 400_000
    history_items: int = 100
    git_bytes: int = 200_000
    prompt_chars: int = 150_000
    search_files: int = 1000
    search_entries: int = 20000
    search_bytes: int = 8_000_000
    response_bytes: int = 2_000_000


@dataclass(frozen=True)
class Request:
    repo_root: Path
    repo_id: str | None
    feature: str
    question: str
    files: tuple[str, ...]
    snapshot_mode: str
    revision: str | None
    sources: tuple[tuple[str, str], ...]
    history_mode: str
    history_path: Path | None
    output_dir: Path
    request_file: Path
    request_sha256: str
    history_config: dict = field(default_factory=dict)
    remote: dict = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "Request":
        path = path.resolve()
        raw = read_bounded(path, 64_000)
        data = parse_json(decode_text(raw))
        allowed = {"schema_version", "repo_root", "repo_id", "feature", "question", "target",
                   "snapshot", "sources", "history", "output_dir", "remote"}
        def require(ok, message="요청 형식이 잘못되었습니다."):
            if not ok:
                raise DocumentError("INVALID_REQUEST", message)
        def obj(value, keys):
            require(isinstance(value, dict) and not set(value) - set(keys))
            return value
        def string(value, limit=4000):
            require(isinstance(value, str) and bool(value.strip()) and len(value) <= limit
                    and not any(ord(c) < 32 and c not in "\n\t" for c in value))
            return value
        obj(data, allowed)
        require(data.get("schema_version") == "1.0")
        remote = {}
        if "remote" in data:
            from .remote import remote_config, remote_root
            require("repo_root" not in data, "remote와 repo_root 중 하나를 지정하세요.")
            remote = remote_config(data["remote"])
            repo = remote_root(path)
        else:
            repo = (path.parent / string(data.get("repo_root"))).resolve()
            require(repo.is_dir(), "repo_root 디렉터리가 없습니다.")
        question = string(data.get("question"))
        feature = string(data.get("feature", question[:200]), 200)
        repo_id = data.get("repo_id")
        if repo_id is not None:
            string(repo_id, 200)
        target = obj(data.get("target", {}), {"files"})
        files = target.get("files", [])
        require(isinstance(files, list) and len(files) <= 5, "대상 코드 파일은 최대 5개까지 지정할 수 있습니다.")
        files = tuple(relative_path(p) for p in files)
        require(len(set(p.casefold() for p in files)) == len(files), "대상 파일이 중복되었습니다.")
        snapshot = obj(data.get("snapshot"), {"mode", "revision"})
        mode = snapshot.get("mode")
        require(isinstance(mode, str) and mode in {"commit", "working_tree"}, "snapshot.mode를 명시해야 합니다.")
        revision = snapshot.get("revision")
        if revision is not None:
            string(revision, 200)
        if remote:
            require(mode == "commit", "원격 Git 입력은 snapshot.mode=commit을 사용합니다.")
            require(revision is None or revision == remote["ref"], "remote.ref와 snapshot.revision이 다릅니다.")
            revision = remote["ref"]
        require(mode != "working_tree" or revision is None, "작업 트리에 별도 revision을 지정할 수 없습니다.")
        extras = data.get("sources", [])
        require(isinstance(extras, list) and len(extras) <= 50)
        sources = []
        for source in extras:
            obj(source, {"path", "source_type"})
            kind = source.get("source_type")
            require(isinstance(kind, str) and kind in {"test", "spec", "api_spec", "convention", "execution"})
            item = (relative_path(source.get("path")), kind)
            if item not in sources:
                sources.append(item)
        history = obj(data.get("history", {"mode": "none"}), {"mode", "path", "endpoint", "scope"})
        hmode = history.get("mode")
        require(isinstance(hmode, str) and hmode in {"none", "export", "agentmem"})
        hpath = None
        hconfig = {}
        if hmode == "export":
            require(bool(repo_id), "history export에는 repo_id가 필요합니다.")
            hpath = (path.parent / string(history.get("path"))).resolve()
            require(hpath.name.lower() != ".env" and not hpath.name.lower().startswith(".env."))
            require("endpoint" not in history and "scope" not in history)
        elif hmode == "agentmem":
            require(bool(repo_id), "agentmem에는 명시적인 repo_id가 필요합니다.")
            require("path" not in history)
            hconfig = {"endpoint": string(history.get("endpoint")), "scope": string(history.get("scope"), 200)}
        else:
            require(set(history) == {"mode"})
        output = (path.parent / string(data.get("output_dir"))).resolve()
        protected = {".git", ".agents", ".codex", ".aws", "rag_prototype", "rag-prototype"}
        require(not any(p.lower() in protected for p in output.parts), "보호된 출력 경로입니다.")
        require(output != repo and output != path.parent and not repo.is_relative_to(output), "출력 폴더가 입력 위치와 겹칩니다.")
        inputs = [path, *(repo / p for p in files), *(repo / p for p, _ in sources)] + ([hpath] if hpath else [])
        require(not any(p.resolve().is_relative_to(output) for p in inputs), "입력 파일 안쪽에 출력할 수 없습니다.")
        return cls(repo, repo_id, feature, question, files, mode, revision, tuple(sources),
                   hmode, hpath, output, path, sha(raw), hconfig, remote)


@dataclass
class Source:
    source_id: str
    source_type: str
    content: str
    temporal_status: str
    locator: dict
    provenance: dict = field(default_factory=dict)
    facts: list[dict] = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Packet:
    feature: str
    question: str
    repo_id: str | None
    target_files: list[str]
    snapshot: dict
    sources: list[Source] = field(default_factory=list)
    gaps: list[dict] = field(default_factory=list)
    excluded: list[dict] = field(default_factory=list)
    history: dict = field(default_factory=lambda: {"status": "not_requested", "live_rag_connected": False})
    target_resolution: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {"schema_version": "1.0", **asdict(self), "test_execution": {"status": "not_run"}}
