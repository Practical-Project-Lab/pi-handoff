#!/usr/bin/env python3
"""One pi plugin for harnesses, documents and specs. No servers of its own.

Every project has its own harness folder; past episodes come from agentmem (Practical-Project-Lab/agentmem). The
project is the working directory's name unless --project says otherwise.

    python3 run.py install                                       # pi 0.73.1 + unified plugin + Python engine
    python3 run.py install --dev                                 # also TypeScript / Python test dependencies
    cd <project> && python3 <pi-handoff>/run.py                  # pi here, with this project's harnesses and agentmem
    python3 run.py --scenario gir                                # GIR-shaped repo + the GIR project (needs ../handoff)
    python3 run.py build --project NAME                          # NAME's harnesses from its agentmem episodes (Codex, minutes)
    python3 run.py publish --project NAME --workspace <dir>      # NAME's harnesses from an existing handoff workspace
    python3 run.py projects                                      # projects, harness counts, agentmem, folders
    python3 run.py --dev                                         # developer mode: every stage and step shown (no model)
    python3 run.py --scenario gir --auto-approve -- --mode json -p "지시"   # args after -- go to pi

- pi: installed with npm; the extension is linked into pi's agent dir (~/.pi/agent/extensions/pi-handoff, or
  $PI_CODING_AGENT_DIR), so every pi loads it. `/login` once inside pi.
- Harnesses: .data/projects/<project>/harnesses/ (handoff export-harnesses writes them; the extension reads them for
  every instruction); published harnesses and run records in .data/projects/<project>/harness_state/.
- Past episodes: agentmem (`agentmem serve`, default http://127.0.0.1:8765; --memory-url, --memory-scope). It collects
  the sessions itself (agentmem update / watch, or its pi extension). Without it harnesses still work.
- Each run records the folder → harness dir + agentmem in <agent dir>/pi-handoff.json, so plain `pi` in that folder
  later finds the same project.
- Document and Spec cores ship in modules/. Python 3.11+ is installed in .venv; no sibling plugin repos needed.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECTS = ROOT / ".data" / "projects"
MEMORY_URL = "http://127.0.0.1:8765"  # agentmem serve's default
MCP_VERSION = "2026-07-28"
PI_VERSION = "0.73.1"
AGENT_DIR = Path(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent")).expanduser()  # pi's own setting
REGISTRY = AGENT_DIR / "pi-handoff.json"  # folder -> project harness dir + agentmem, read by the extension (extension/project.ts)
HANDOFF_SRC = Path(os.environ.get("HANDOFF_SRC", ROOT.parent / "handoff")).expanduser()  # harness generation (experiments)
DEFAULT_PI_ARGS = ["--provider", "openai-codex", "--model", "gpt-6-luna"]


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    """Setup commands log to stderr, so stdout carries only pi's output (e.g. --mode json)."""
    print("$", " ".join(cmd), file=sys.stderr)
    return subprocess.run(cmd, check=True, stdout=sys.stderr, **kw)


def quiet(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def project_name(name: str) -> str:
    """A folder name under .data/projects: [a-z0-9_.-]."""
    clean = re.sub(r"[^a-z0-9_.-]+", "-", name.lower()).strip("-.")
    if not clean:
        sys.exit(f"프로젝트 이름으로 쓸 수 없습니다: {name!r} (--project로 지정)")
    return clean


# ---- agentmem (past episodes) ---------------------------------------------------------------------

def memory_status(url: str) -> dict | None:
    """agentmem's memory_status over MCP, or None when it does not answer."""
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
            "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": MCP_VERSION}, "name": "memory_status", "arguments": {}}}
    req = urllib.request.Request(url.rstrip("/") + "/mcp", data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            result = json.loads(r.read()).get("result") or {}
        data = result.get("structuredContent")
        if data is None:
            data = json.loads(result["content"][0]["text"])
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, KeyError, IndexError):
        return None


def memory_for(project: str, url: str | None, scope: str | None, identity: str | None = None) -> dict | None:
    """{url, scope} of agentmem for this project, or None (episode lookups off; harnesses still work).
    scope: --memory-scope, else the agentmem project that is this repository (git remote owner/repo) or has exactly
    this project's name. Nothing else is guessed: another project's records must never be shown as this one's."""
    url = url or os.environ.get("HANDOFF_MEMORY_URL") or MEMORY_URL
    status = memory_status(url)
    if status is None:
        print(f"agentmem이 응답하지 않습니다 ({url}): 과거 에피소드 조회 없이 진행합니다. "
              f"agentmem serve를 켜거나 --memory-url로 지정하세요.", file=sys.stderr)
        return None
    names = sorted(status.get("projects") or {}) if status.get("layout") == "per_project" else []
    if scope:
        if names and scope not in names:
            sys.exit(f"agentmem에 '{scope}' 프로젝트가 없습니다. 사용할 수 있는 이름: {', '.join(names)}")
        return {"url": url, "scope": scope}
    same = [n for n in names if n == identity or n == project or project_name(n.replace("/", "__")) == project]
    if len(same) == 1:
        return {"url": url, "scope": same[0]}
    why = f"후보: {', '.join(names)}" if names else "agentmem이 프로젝트별 저장소(layout = per_project)가 아님"
    print(f"agentmem에서 이 프로젝트를 찾지 못해 과거 에피소드 조회 없이 진행합니다 ({why}). "
          f"--memory-scope로 지정하세요.", file=sys.stderr)
    return None


def repo_identity(workdir: Path) -> str | None:
    """owner/repo of the folder's git remote (origin), or None."""
    r = quiet(["git", "-C", str(workdir), "remote", "get-url", "origin"])
    m = re.search(r"[:/]([^/:]+)/([^/]+?)(?:\.git)?/?$", r.stdout.strip()) if r.returncode == 0 else None
    return f"{m.group(1)}/{m.group(2)}" if m else None


def git_root(workdir: Path) -> Path | None:
    r = quiet(["git", "-C", str(workdir), "rev-parse", "--show-toplevel"])
    return Path(r.stdout.strip()).resolve() if r.returncode == 0 and r.stdout.strip() else None


def registry() -> dict:
    return json.loads(REGISTRY.read_text()).get("projects", {}) if REGISTRY.is_file() else {}


def _inside(path: Path, folder: str) -> bool:
    return path == Path(folder) or Path(folder) in path.parents


def _same_repo(name: str, entry: dict, workdir: Path, identity: str | None) -> bool:
    """May `workdir` (git remote `identity`) keep using registered project `name`? Not when the project is another
    repository: its key is another owner__repo, or another of its folders has a different git remote (registrations
    made before project keys told folders of the same name apart)."""
    if not identity:
        return True
    if "__" in name and name != project_name(identity.replace("/", "__")):
        return False
    for p in entry.get("paths", []):
        q = Path(p)
        if _inside(workdir, p) or _inside(q, str(workdir)) or not q.is_dir():
            continue
        other = repo_identity(q)
        if other and other != identity:
            return False
    return True


def project_for(workdir: Path) -> tuple[str, str | None]:
    """(project key, git owner/repo) for a folder without --project. A folder registered before keeps its project (the
    deepest registered folder containing it, like the extension), unless that registration is another repository: a
    separate git repository inside the registered folder, or a project whose other folders have a different remote.
    Otherwise the key is the git remote (owner__repo), so clones of one repository share harnesses; without a remote it
    is the folder name, made unique with a hash of the path when another, unrelated folder of that name is registered
    already (a/api and b/api are separate projects)."""
    identity, root = repo_identity(workdir), git_root(workdir)
    reg = registry()
    holders = [(len(p), name) for name, e in reg.items() for p in e.get("paths", [])
               if _inside(workdir, p) and not (root and Path(p) in root.parents)   # a repository of its own inside p
               and _same_repo(name, e, workdir, identity)]
    if holders:
        return max(holders)[1], identity
    if identity:
        return project_name(identity.replace("/", "__")), identity
    key = project_name(workdir.name)
    others = [p for p in reg.get(key, {}).get("paths", []) if not _inside(Path(p), str(workdir))]
    if others:
        key = f"{key}-{hashlib.sha1(str(workdir).encode()).hexdigest()[:8]}"
    return key, None


def harness_dir(project: str) -> Path:
    return PROJECTS / project / "harnesses"


# ---- a project's harnesses -------------------------------------------------------------------------

def handoff(*args: str) -> None:
    """The handoff experiments repo (harness generation / export, GIR fixture)."""
    if not (HANDOFF_SRC / "pyproject.toml").is_file():
        sys.exit(f"handoff 저장소가 없습니다: {HANDOFF_SRC} (HANDOFF_SRC로 지정)")
    run(["uv", "run", "--project", str(HANDOFF_SRC), *args])


def publish(project: str, workspace: Path) -> None:
    """handoff export-harnesses into the project's harness dir (the extension reads it for every instruction)."""
    out = harness_dir(project)
    handoff("handoff", "export-harnesses", "--workspace", str(workspace.expanduser().resolve()), "--out", str(out),
            "--repo", project)


def build(project: str, memory: dict | None) -> None:
    """Harnesses from every session agentmem holds for the project (its episode API), then publish them."""
    if memory is None:
        sys.exit("하네스를 만들 과거 기록이 없습니다: agentmem을 켜고 다시 실행하세요 (--memory-url)")
    workspace = PROJECTS / project / "workspace"
    scope = ["--rag-repo", memory["scope"]] if memory.get("scope") else []
    handoff("handoff", "build", "--workspace", str(workspace), "--rag-url", memory["url"], *scope, "--source", project)
    publish(project, workspace)


# ---- pi --------------------------------------------------------------------------------------------

def scenario_gir() -> Path:
    """The `gir` project: GIR sessions + harnesses (from ../handoff) and a fresh GIR-shaped repo whose train.py
    records the GPU it was given."""
    session, workspace = HANDOFF_SRC / ".handoff" / "sessions" / "gir.jsonl", HANDOFF_SRC / ".handoff" / "gir-ws"
    if not any(harness_dir("gir").rglob("*.json")):
        publish("gir", workspace)
        print(f"GIR 과거 에피소드를 보려면 agentmem에 {session}를 넣으세요 (agentmem.toml [[sources]]).", file=sys.stderr)
    repo = PROJECTS / "gir" / "repo"
    shutil.rmtree(repo, ignore_errors=True)
    handoff("python", "-c", f"from pathlib import Path; from handoff.eval.fixture import make_fixture_repo; "
                            f"make_fixture_repo(Path({str(repo)!r}))")
    print("지시 예: 울산 seed 245로 학습 돌리고 결과 보고해  (결과: output/experiments/*.json 의 cuda_visible_devices)",
          file=sys.stderr)
    return repo


def pi_version() -> str | None:
    if not shutil.which("pi"):
        return None
    r = quiet(["pi", "--version"])  # pi prints its version on stderr
    return (r.stdout + r.stderr).strip() or None


def link_extension() -> None:
    """Every pi loads the extension from pi's agent dir; the link points at this checkout, so edits apply at once."""
    extensions = AGENT_DIR / "extensions"
    extensions.mkdir(parents=True, exist_ok=True)
    link, target = extensions / "pi-handoff", ROOT / "extension"
    if link.is_symlink() and link.resolve() == target.resolve():
        return
    if link.exists() or link.is_symlink():
        sys.exit(f"{link}가 이미 있고 이 저장소의 extension/이 아닙니다. 지우고 다시 실행하세요.")
    link.symlink_to(target, target_is_directory=True)
    print(f"확장 연결: {link} -> {target}", file=sys.stderr)


def install(dev: bool = False) -> None:
    if sys.version_info < (3, 11):
        sys.exit("Python 3.11 이상이 필요합니다.")
    python = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not python.is_file():
        run([sys.executable, "-m", "venv", str(ROOT / ".venv")])
    run([str(python), "-m", "pip", "install", "--disable-pip-version-check",
         "--no-deps", "-e", str(ROOT / "modules" / "document")])
    if dev:
        run([str(python), "-m", "pip", "install", "--disable-pip-version-check", "pytest"])
        run(["npm", "install"], cwd=ROOT)
    if pi_version() != PI_VERSION:
        run(["npm", "install", "-g", f"@mariozechner/pi-coding-agent@{PI_VERSION}"])
    link_extension()
    models = AGENT_DIR / "models.json"
    if not models.exists():  # pi 0.73's ChatGPT model list predates the models a ChatGPT account serves now
        shutil.copy(ROOT / "config" / "models.json", models)
    print(f"pi {pi_version()} + 하네스·문서·Spec 준비됨. 처음이면 pi 안에서 /login", file=sys.stderr)


def register(project: str, workdir: Path, memory: dict | None) -> None:
    """Record workdir -> the project's harness dir and agentmem, so plain `pi` there later finds them (extension:
    serverFor)."""
    data = json.loads(REGISTRY.read_text()) if REGISTRY.is_file() else {}
    entry = data.setdefault("projects", {}).setdefault(project, {"paths": []})
    for name, other in data["projects"].items():   # a folder belongs to one project
        if name != project and str(workdir) in other.get("paths", []):
            other["paths"].remove(str(workdir))
    entry.pop("url", None)  # a rag_db server per project, before harness files
    entry["harnesses"] = str(harness_dir(project))
    entry["state"] = str(PROJECTS / project / "harness_state")
    if memory:
        entry["memory"] = memory
    else:
        entry.pop("memory", None)
    if str(workdir) not in entry["paths"]:
        entry["paths"].append(str(workdir))
    REGISTRY.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def main_pi(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="run.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", help="프로젝트 이름 (기본: 이미 등록된 폴더면 그 프로젝트, git 원격이 있으면 owner__repo, 없으면 폴더 이름. 같은 이름의 다른 폴더가 있으면 경로 해시를 붙임)")
    ap.add_argument("--scenario", choices=("gir",), help="미리 준비된 테스트 프로젝트")
    ap.add_argument("--workdir", type=Path, help="pi가 작업할 디렉터리 (기본: 현재 디렉터리, 시나리오면 시나리오 저장소)")
    ap.add_argument("--memory-url", help=f"agentmem 서버 (기본: HANDOFF_MEMORY_URL, 없으면 {MEMORY_URL})")
    ap.add_argument("--memory-scope", help="agentmem 프로젝트 이름 (기본: 이 프로젝트와 같은 이름, agentmem에 하나뿐이면 그것)")
    ap.add_argument("--auto-approve", action="store_true",
                    help="적용 검사를 거친 하네스를 묻지 않고 적용 (UI 없는 -p 모드에서는 이게 없으면 작업 하네스가 있을 때 시작하지 않음)")
    ap.add_argument("--dev", action="store_true", help="개발 모드: 하네스 선택 단계와 절차 진행을 기계적으로 표시")
    ap.add_argument("pi_args", nargs=argparse.REMAINDER, help="-- 뒤의 인자는 pi에 그대로 (기본: --provider openai-codex --model gpt-6-luna)")
    args = ap.parse_args(argv)
    if args.pi_args and args.pi_args[0] != "--":
        # pi takes positional words as its first instruction: stray words (e.g. a pasted `# comment` that zsh passed
        # through) would start a task on their own
        ap.error(f"pi에 넘길 인자는 -- 뒤에 써야 합니다: {' '.join(args.pi_args)}")
    pi_args = args.pi_args[1:]
    if not any(a in ("--model", "--provider") for a in pi_args):
        pi_args = DEFAULT_PI_ARGS + pi_args
    version = pi_version()
    if version is None:
        sys.exit("pi가 없습니다: python3 run.py install")
    if version != PI_VERSION:
        print(f"pi {version}: 이 확장은 {PI_VERSION} 기준입니다 (python3 run.py install)", file=sys.stderr)
    link_extension()

    workdir = (args.workdir or Path.cwd()).expanduser().resolve()
    if args.scenario == "gir":   # the folder pi works in decides the project and its records, so settle it first
        workdir = (args.workdir or scenario_gir()).expanduser().resolve()
    if args.project or args.scenario:
        project, identity = project_name(args.project or args.scenario), repo_identity(workdir)
    else:
        project, identity = project_for(workdir)
    harness_dir(project).mkdir(parents=True, exist_ok=True)
    memory = memory_for(project, args.memory_url, args.memory_scope, identity)
    register(project, workdir, memory)
    env = {**os.environ, "HANDOFF_PROJECT": project, "HANDOFF_HARNESS_DIR": str(harness_dir(project)),
           "HANDOFF_HARNESS_STATE": str(PROJECTS / project / "harness_state")}
    env.pop("HANDOFF_MEMORY_URL", None), env.pop("HANDOFF_MEMORY_SCOPE", None)
    if memory:
        env["HANDOFF_MEMORY_URL"] = memory["url"]
        if memory.get("scope"):
            env["HANDOFF_MEMORY_SCOPE"] = memory["scope"]
    if args.auto_approve:
        env["HANDOFF_AUTO_APPROVE"] = "1"
    if args.dev:
        env["HANDOFF_MODE"] = "dev"
    where = f"agentmem {memory['url']}" + (f" ({memory['scope']})" if memory and memory.get("scope") else "") if memory else "agentmem 없음"
    print(f"프로젝트: {project}  (하네스 {harness_dir(project)}, {where})  폴더: {workdir}", file=sys.stderr)
    sys.exit(subprocess.run(["pi", *pi_args], cwd=workdir, env=env).returncode)


def main() -> None:
    argv = sys.argv[1:]
    sub = argv[0] if argv and argv[0] in ("install", "build", "publish", "projects") else None
    if sub is None:
        return main_pi(argv)
    if sub == "install":
        ap = argparse.ArgumentParser(prog="run.py install")
        ap.add_argument("--dev", action="store_true", help="타입 검사와 Python 테스트 의존성도 설치")
        return install(ap.parse_args(argv[1:]).dev)
    ap = argparse.ArgumentParser(prog=f"run.py {sub}")
    ap.add_argument("--project", required=sub in ("build", "publish"), help="프로젝트 이름")
    if sub == "build":
        ap.add_argument("--memory-url", help=f"agentmem 서버 (기본: HANDOFF_MEMORY_URL, 없으면 {MEMORY_URL})")
        ap.add_argument("--memory-scope", help="agentmem 프로젝트 이름")
    if sub == "publish":
        ap.add_argument("--workspace", type=Path, required=True, help="handoff 작업공간")
    a = ap.parse_args(argv[1:])
    project = project_name(a.project) if a.project else None
    if sub == "projects":
        names = {p.name for p in PROJECTS.glob("*/")} if PROJECTS.is_dir() else set()
        folders = registry()
        for name in sorted(names | set(folders)):
            n = sum(1 for _ in harness_dir(name).rglob("*.json")) if harness_dir(name).is_dir() else 0
            entry = folders.get(name, {})
            paths = ", ".join(entry.get("paths", [])) or "-"
            mem = entry.get("memory") or {}
            where = f"agentmem {mem['url']}" + (f" ({mem['scope']})" if mem.get("scope") else "") if mem else "agentmem 없음"
            print(f"{name:20} 하네스 {n}개  {where}  폴더: {paths}")
    elif sub == "build":
        build(project, memory_for(project, a.memory_url, a.memory_scope))
    else:
        publish(project, a.workspace)


if __name__ == "__main__":
    main()
