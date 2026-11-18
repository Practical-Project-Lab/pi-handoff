#!/usr/bin/env python3
"""pi + a rag server per project, in Docker (standard library only; needs docker or colima).

Every project has its own rag server (own episode DB, own harnesses). The project is the working directory's name
unless --project says otherwise.

    cd <project> && python3 <pi-handoff>/run.py                  # pi here, with this project's rag server
    python3 run.py --scenario gir                                # GIR-shaped repo + the GIR project (needs ../handoff)
    python3 run.py ingest --project NAME <transcript.jsonl>...   # add claude-code / omp sessions to NAME's rag server
    python3 run.py build --project NAME                          # NAME's harnesses from its sessions (Codex, minutes)
    python3 run.py publish --project NAME --workspace <dir>      # NAME's harnesses from an existing handoff workspace
    python3 run.py projects                                      # projects and their servers
    python3 run.py stop [--project NAME]                         # stop rag servers (data stays in .data/projects/)
    python3 run.py --dev                                         # developer mode: every stage and step shown (no model)
    python3 run.py --rebuild --scenario gir --auto-approve -- --mode json -p "지시"   # args after -- go to pi

Containers (network `pi-handoff`):
- `pi-handoff-rag-<project>`: rag_db dev branch (../rag_db or RAG_DB_SRC): episode API + harness MCP (/mcp).
  Data: .data/projects/<project>/{rag/episodes.db, harnesses/}. Published on a free 127.0.0.1 port for this machine.
- `pi-handoff` (one per run): pi + extension/index.ts, pointed at the project's server. The working directory is
  mounted at the same absolute path; ~/.pi (PI_HOME) keeps pi's login and sessions (`/login` once inside pi).
"""

from __future__ import annotations

import argparse
import hashlib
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
PI_IMAGE, RAG_IMAGE, NETWORK = "pi-handoff", "pi-handoff-rag", "pi-handoff"
RAG_PORT = 8765
LOGIN_PORT = 1455  # pi's ChatGPT OAuth redirect (http://localhost:1455/auth/callback)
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


def ensure_images(rebuild: bool) -> bool:
    """Build missing images (all with `rebuild`); True if the rag server image was (re)built."""
    if rebuild or quiet(["docker", "image", "inspect", PI_IMAGE]).returncode:
        run(["docker", "build", "-t", PI_IMAGE, str(ROOT)])
    if not rebuild and quiet(["docker", "image", "inspect", RAG_IMAGE]).returncode == 0:
        return False
    if not (RAG_SRC / "Dockerfile").is_file() or not (RAG_SRC / "api" / "harness.py").is_file():
        sys.exit(f"rag 서버 소스가 없습니다: {RAG_SRC} (rag_db를 clone하고 dev 브랜치로, 또는 RAG_DB_SRC)")
    run(["docker", "build", "-t", RAG_IMAGE, str(RAG_SRC)])
    return True


def host_url(project: str) -> str:
    """The project's server as seen from this machine (docker picked the host port)."""
    out = quiet(["docker", "port", container(project), f"{RAG_PORT}/tcp"]).stdout.split()
    if not out:
        sys.exit(f"{container(project)}가 떠 있지 않습니다")
    return f"http://{out[0]}"


def ensure_rag(project: str, recreate: bool) -> None:
    name = container(project)
    if quiet(["docker", "network", "inspect", NETWORK]).returncode:
        run(["docker", "network", "create", NETWORK])
    state = quiet(["docker", "inspect", "-f", "{{.State.Running}}", name])
    if state.returncode == 0 and recreate:
        run(["docker", "rm", "-f", name])
        state = quiet(["docker", "inspect", "-f", "{{.State.Running}}", name])
    if state.returncode:
        data = PROJECTS / project
        for d in ("rag", "harnesses"):
            (data / d).mkdir(parents=True, exist_ok=True)
        run(["docker", "run", "-d", "--name", name, "--network", NETWORK, "--restart", "unless-stopped",
             "--label", f"pi-handoff.project={project}", "-p", f"127.0.0.1::{RAG_PORT}",
             "-v", f"{data / 'rag'}:/data", "-v", f"{data / 'harnesses'}:/harness:ro", RAG_IMAGE])
    elif state.stdout.strip() != "true":
        run(["docker", "start", name])
    url = host_url(project)
    for _ in range(40):
        try:
            urllib.request.urlopen(f"{url}/v1/categories", timeout=2).close()
            return
        except OSError:
            time.sleep(0.5)
    sys.exit(f"rag 서버가 응답하지 않습니다: docker logs {name}")


def up(project: str, rebuild: bool = False) -> None:
    ensure_docker()
    ensure_rag(project, recreate=ensure_images(rebuild))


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


def git_identity() -> list[str]:
    name = quiet(["git", "config", "user.name"]).stdout.strip() or "pi-handoff"
    email = quiet(["git", "config", "user.email"]).stdout.strip() or "pi-handoff@localhost"
    return [f"GIT_{who}_{what}={value}" for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", name), ("EMAIL", email))]


def pi_command(project: str, workdir: Path, env: dict[str, str], pi_args: list[str], shell: bool = False) -> list[str]:
    pi_home = Path(env.get("PI_HOME", Path.home() / ".pi")).expanduser()
    (pi_home / "agent").mkdir(parents=True, exist_ok=True)
    models = pi_home / "agent" / "models.json"
    if not models.exists():  # pi 0.73's ChatGPT model list predates the models a ChatGPT account serves now
        shutil.copy(ROOT / "models.json", models)
    handoff_env = {k: v for k, v in env.items() if k.startswith("HANDOFF_") and k != "HANDOFF_SRC"}
    handoff_env["HANDOFF_SERVER_URL"] = f"http://{container(project)}:{RAG_PORT}/mcp"
    tty = "-it" if sys.stdin.isatty() and sys.stdout.isatty() else "-i"
    cmd = ["docker", "run", "--rm", tty, "--network", NETWORK, "-w", str(workdir), "-v", f"{workdir}:{workdir}",
           "-v", f"{pi_home}:/root/.pi",
           # uv: downloaded Pythons and packages survive across runs; the project's venv lives in the volume, not in
           # the mounted checkout (a Linux .venv there would clobber the host's)
           "-v", "pi-handoff-uv:/root/.local/share/uv", "-v", "pi-handoff-cache:/root/.cache"]
    # /login OAuth callback; only one pi can hold the port (later ones paste the redirect URL into /login instead)
    with socket.socket() as s:
        if s.connect_ex(("127.0.0.1", LOGIN_PORT)) != 0:
            cmd += ["-p", f"127.0.0.1:{LOGIN_PORT}:{LOGIN_PORT}"]
        else:
            print(f"{LOGIN_PORT} 포트를 다른 pi가 쓰는 중: /login은 리다이렉트 URL을 붙여 넣는 방식으로 된다", file=sys.stderr)
    venv = f"/root/.local/share/uv/project-envs/{workdir.name}-{hashlib.sha256(str(workdir).encode()).hexdigest()[:8]}"
    for kv in git_identity() + [f"UV_PROJECT_ENVIRONMENT={venv}"] + [f"{k}={v}" for k, v in handoff_env.items()]:
        cmd += ["-e", kv]
    if shell:  # same container setup, bash instead of pi; start pi inside with `pi -e /opt/pi-handoff/extension/index.ts`
        return cmd + ["--entrypoint", "bash", PI_IMAGE]
    return cmd + [PI_IMAGE, *pi_args]


def main_pi(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="run.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--project", help="프로젝트 이름 (기본: 작업 디렉터리 이름, 시나리오면 시나리오 이름)")
    ap.add_argument("--scenario", choices=("gir",), help="미리 준비된 테스트 프로젝트")
    ap.add_argument("--workdir", type=Path, help="pi가 작업할 디렉터리 (기본: 현재 디렉터리, 시나리오면 시나리오 저장소)")
    ap.add_argument("--rebuild", action="store_true", help="이미지를 다시 빌드")
    ap.add_argument("--auto-approve", action="store_true",
                    help="적용 검사를 거친 하네스를 묻지 않고 적용 (UI 없는 -p 모드에서는 이게 없으면 작업 하네스가 있을 때 시작하지 않음)")
    ap.add_argument("--shell", action="store_true", help="pi 대신 같은 설정의 컨테이너에서 bash를 연다")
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

    workdir = (args.workdir or Path.cwd()).expanduser().resolve()
    project = project_name(args.project or args.scenario or workdir.name)
    up(project, args.rebuild)
    if args.scenario == "gir":
        workdir = (args.workdir or scenario_gir()).expanduser().resolve()
    env = dict(os.environ)
    if args.auto_approve:
        env["HANDOFF_AUTO_APPROVE"] = "1"
    if args.dev:
        env["HANDOFF_MODE"] = "dev"
    cmd = pi_command(project, workdir, env, pi_args, shell=args.shell)
    print(f"프로젝트: {project}  ({container(project)})", file=sys.stderr)
    print("$", " ".join(cmd), file=sys.stderr)
    sys.exit(subprocess.run(cmd).returncode)


def main() -> None:
    argv = sys.argv[1:]
    sub = argv[0] if argv and argv[0] in ("ingest", "build", "publish", "projects", "stop") else None
    if sub is None:
        return main_pi(argv)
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
        for name in sorted(names | running):
            n = sum(1 for _ in (PROJECTS / name / "harnesses").rglob("*.json")) if (PROJECTS / name).is_dir() else 0
            print(f"{name:20} {'실행 중' if name in running else '정지':6} 하네스 {n}개")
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
