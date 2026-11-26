#!/usr/bin/env python3
"""One pi plugin for harnesses, documents and specs, plus a rag server per project in Docker.

Every project has its own rag server (own episode DB, own harnesses). The project is the working directory's name
unless --project says otherwise.

    python3 run.py install                                       # pi 0.73.1 + unified plugin + Python engine
    python3 run.py install --dev                                 # also TypeScript / Python test dependencies
    cd <project> && python3 <pi-handoff>/run.py                  # pi here, with this project's rag server
    python3 run.py --scenario gir                                # GIR-shaped repo + the GIR project (needs ../handoff)
    python3 run.py ingest --project NAME <transcript.jsonl>...   # add claude-code / omp sessions to NAME's rag server
    python3 run.py build --project NAME                          # NAME's harnesses from its sessions (Codex, minutes)
    python3 run.py publish --project NAME --workspace <dir>      # NAME's harnesses from an existing handoff workspace
    python3 run.py projects                                      # projects, their servers and folders
    python3 run.py stop [--project NAME]                         # stop rag servers (data stays in .data/projects/)
    python3 run.py --dev                                         # developer mode: every stage and step shown (no model)
    python3 run.py --scenario gir --auto-approve -- --mode json -p "지시"   # args after -- go to pi

- pi: installed with npm; the extension is linked into pi's agent dir (~/.pi/agent/extensions/pi-handoff, or
  $PI_CODING_AGENT_DIR), so every pi loads it. `/login` once inside pi.
- `pi-handoff-rag-<project>` containers: rag_db dev branch (../rag_db or RAG_DB_SRC): episode API + harness MCP
  (/mcp). Data: .data/projects/<project>/{rag/episodes.db, harnesses/}; a fixed 127.0.0.1 port per project
  (.data/projects/<project>/port).
- Each run records the folder → server URL in <agent dir>/pi-handoff.json, so plain `pi` in that folder later finds
  the same project's server.
- Document and Spec cores ship in modules/. Python 3.11+ is installed in .venv; no sibling plugin repos needed.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
PROJECTS = ROOT / ".data" / "projects"
RAG_IMAGE = "pi-handoff-rag"
RAG_PORT = 8765  # inside the container
PI_VERSION = "0.73.1"
AGENT_DIR = Path(os.environ.get("PI_CODING_AGENT_DIR", "~/.pi/agent")).expanduser()  # pi's own setting
REGISTRY = AGENT_DIR / "pi-handoff.json"  # folder -> project server, read by the extension (extension/index.ts)
RAG_SRC = Path(os.environ.get("RAG_DB_SRC", ROOT.parent / "rag_db")).expanduser()
HANDOFF_SRC = Path(os.environ.get("HANDOFF_SRC", ROOT.parent / "handoff")).expanduser()  # harness generation (experiments)
DEFAULT_PI_ARGS = ["--provider", "openai-codex", "--model", "gpt-6-luna"]


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    """Setup commands log to stderr, so stdout carries only pi's output (e.g. --mode json)."""
    print("$", " ".join(cmd), file=sys.stderr)
    return subprocess.run(cmd, check=True, stdout=sys.stderr, **kw)


def quiet(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


def project_name(name: str) -> str:
    """Docker container names allow [a-zA-Z0-9_.-]."""
    clean = re.sub(r"[^a-z0-9_.-]+", "-", name.lower()).strip("-.")
    if not clean:
        sys.exit(f"프로젝트 이름으로 쓸 수 없습니다: {name!r} (--project로 지정)")
    return clean


def container(project: str) -> str:
    return f"pi-handoff-rag-{project}"


# ---- docker ----------------------------------------------------------------------------------------

def ensure_docker() -> None:
    if quiet(["docker", "info"]).returncode == 0:
        return
    if not shutil.which("colima"):
        sys.exit("docker 데몬이 없습니다. colima(brew install colima docker)나 Docker Desktop을 켜 주세요.")
    run(["colima", "start"])


def ensure_image(rebuild: bool) -> bool:
    """Build the rag server image if missing (or with `rebuild`); True if it was (re)built."""
    if not rebuild and quiet(["docker", "image", "inspect", RAG_IMAGE]).returncode == 0:
        return False
    if not (RAG_SRC / "Dockerfile").is_file() or not (RAG_SRC / "api" / "harness.py").is_file():
        sys.exit(f"rag 서버 소스가 없습니다: {RAG_SRC} (rag_db를 clone하고 dev 브랜치로, 또는 RAG_DB_SRC)")
    run(["docker", "build", "-t", RAG_IMAGE, str(RAG_SRC)])
    return True


def host_port(project: str) -> int:
    """A fixed 127.0.0.1 port per project, so the URL recorded for plain `pi` stays valid across restarts."""
    f = PROJECTS / project / "port"
    if f.is_file():
        return int(f.read_text())
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(str(port))
    return port


def host_url(project: str) -> str:
    return f"http://127.0.0.1:{host_port(project)}"


def ensure_rag(project: str, recreate: bool) -> None:
    name, port = container(project), host_port(project)
    state = quiet(["docker", "inspect", "-f", "{{.State.Running}}", name])
    published = quiet(["docker", "port", name, f"{RAG_PORT}/tcp"]).stdout.split()
    if state.returncode == 0 and (recreate or published[:1] != [f"127.0.0.1:{port}"]):
        run(["docker", "rm", "-f", name])
        state = quiet(["docker", "inspect", "-f", "{{.State.Running}}", name])
    if state.returncode:
        data = PROJECTS / project
        for d in ("rag", "harnesses"):
            (data / d).mkdir(parents=True, exist_ok=True)
        run(["docker", "run", "-d", "--name", name, "--restart", "unless-stopped",
             "--label", f"pi-handoff.project={project}", "-p", f"127.0.0.1:{port}:{RAG_PORT}",
             "-v", f"{data / 'rag'}:/data", "-v", f"{data / 'harnesses'}:/harness:ro", RAG_IMAGE])
    elif state.stdout.strip() != "true":
        run(["docker", "start", name])
    for _ in range(40):
        try:
            urllib.request.urlopen(f"{host_url(project)}/v1/categories", timeout=2).close()
            return
        except OSError:
            time.sleep(0.5)
    sys.exit(f"rag 서버가 응답하지 않습니다: docker logs {name}")


def up(project: str, rebuild: bool = False) -> None:
    ensure_docker()
    ensure_rag(project, recreate=ensure_image(rebuild))



# ---- a project's rag server data ------------------------------------------------------------------

def handoff(*args: str) -> None:
    """The handoff experiments repo (harness generation / export, GIR fixture)."""
    if not (HANDOFF_SRC / "pyproject.toml").is_file():
        sys.exit(f"handoff 저장소가 없습니다: {HANDOFF_SRC} (HANDOFF_SRC로 지정)")
    run(["uv", "run", "--project", str(HANDOFF_SRC), *args])


def publish(project: str, workspace: Path) -> None:
    """handoff export-harnesses into the project's harness dir (the server reads it on every request)."""
    out = PROJECTS / project / "harnesses"
    handoff("handoff", "export-harnesses", "--workspace", str(workspace.expanduser().resolve()), "--out", str(out),
            "--repo", project)


def build(project: str) -> None:
    """Harnesses from every session in the project's rag server, then publish them."""
    workspace = PROJECTS / project / "workspace"
    handoff("handoff", "build", "--workspace", str(workspace), "--rag-url", host_url(project), "--source", project)
    publish(project, workspace)


def ingest(project: str, files: list[Path]) -> None:
    files = [f.expanduser().resolve() for f in files]
    cmd = ["docker", "run", "--rm", "-v", f"{PROJECTS / project / 'rag'}:/data"]
    for f in files:
        cmd += ["-v", f"{f}:{f}:ro"]
    run(cmd + ["--entrypoint", "python", RAG_IMAGE, "api/store.py", "ingest", "--db", "/data/episodes.db", *map(str, files)])


# ---- pi --------------------------------------------------------------------------------------------

def scenario_gir() -> Path:
    """The `gir` project: GIR sessions + harnesses (from ../handoff) and a fresh GIR-shaped repo whose train.py
    records the GPU it was given."""
    session, workspace = HANDOFF_SRC / ".handoff" / "sessions" / "gir.jsonl", HANDOFF_SRC / ".handoff" / "gir-ws"
    if not any((PROJECTS / "gir" / "harnesses").rglob("*.json")):
        ingest("gir", [session])
        publish("gir", workspace)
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


def register(project: str, workdir: Path) -> None:
    """Record workdir -> the project's server, so plain `pi` there later finds it (extension: serverFor)."""
    data = json.loads(REGISTRY.read_text()) if REGISTRY.is_file() else {}
    entry = data.setdefault("projects", {}).setdefault(project, {"paths": []})
    entry["url"] = f"{host_url(project)}/mcp"
    if str(workdir) not in entry["paths"]:
        entry["paths"].append(str(workdir))
    REGISTRY.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n")


def main_pi(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="run.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", help="프로젝트 이름 (기본: 작업 디렉터리 이름, 시나리오면 시나리오 이름)")
    ap.add_argument("--scenario", choices=("gir",), help="미리 준비된 테스트 프로젝트")
    ap.add_argument("--workdir", type=Path, help="pi가 작업할 디렉터리 (기본: 현재 디렉터리, 시나리오면 시나리오 저장소)")
    ap.add_argument("--rebuild", action="store_true", help="rag 서버 이미지를 다시 빌드 (rag_db를 바꾼 뒤)")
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
    project = project_name(args.project or args.scenario or workdir.name)
    up(project, args.rebuild)
    if args.scenario == "gir":
        workdir = (args.workdir or scenario_gir()).expanduser().resolve()
    register(project, workdir)
    env = {**os.environ, "HANDOFF_SERVER_URL": f"{host_url(project)}/mcp", "HANDOFF_PROJECT": project}
    if args.auto_approve:
        env["HANDOFF_AUTO_APPROVE"] = "1"
    if args.dev:
        env["HANDOFF_MODE"] = "dev"
    print(f"프로젝트: {project}  ({container(project)}, {env['HANDOFF_SERVER_URL']})  폴더: {workdir}", file=sys.stderr)
    sys.exit(subprocess.run(["pi", *pi_args], cwd=workdir, env=env).returncode)


def main() -> None:
    argv = sys.argv[1:]
    sub = argv[0] if argv and argv[0] in ("install", "ingest", "build", "publish", "projects", "stop") else None
    if sub is None:
        return main_pi(argv)
    if sub == "install":
        ap = argparse.ArgumentParser(prog="run.py install")
        ap.add_argument("--dev", action="store_true", help="타입 검사와 Python 테스트 의존성도 설치")
        return install(ap.parse_args(argv[1:]).dev)
    ap = argparse.ArgumentParser(prog=f"run.py {sub}")
    ap.add_argument("--project", required=sub in ("ingest", "build", "publish"), help="프로젝트 이름")
    if sub == "ingest":
        ap.add_argument("files", nargs="+", type=Path, help="claude-code / omp 세션 JSONL")
    if sub == "publish":
        ap.add_argument("--workspace", type=Path, required=True, help="handoff 작업공간")
    a = ap.parse_args(argv[1:])
    project = project_name(a.project) if a.project else None
    if sub == "projects":
        names = {p.name for p in PROJECTS.glob("*/")} if PROJECTS.is_dir() else set()
        running = set(quiet(["docker", "ps", "--filter", "label=pi-handoff.project", "--format",
                             '{{.Label "pi-handoff.project"}}']).stdout.split())
        folders = json.loads(REGISTRY.read_text()).get("projects", {}) if REGISTRY.is_file() else {}
        for name in sorted(names | running):
            n = sum(1 for _ in (PROJECTS / name / "harnesses").rglob("*.json")) if (PROJECTS / name).is_dir() else 0
            paths = ", ".join(folders.get(name, {}).get("paths", [])) or "-"
            url = host_url(name) if (PROJECTS / name / "port").is_file() else "-"
            print(f"{name:20} {'실행 중' if name in running else '정지':6} 하네스 {n}개  {url}  폴더: {paths}")
    elif sub == "stop":
        names = [container(project)] if project else quiet(
            ["docker", "ps", "-q", "--filter", "label=pi-handoff.project"]).stdout.split()
        if names:
            run(["docker", "stop", *names])
    else:
        up(project)
        if sub == "ingest":
            ingest(project, a.files)
        elif sub == "build":
            build(project)
        else:
            publish(project, a.workspace)


if __name__ == "__main__":
    main()
