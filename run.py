#!/usr/bin/env python3
"""pi + the rag server, in Docker (standard library only; needs docker or colima).

    python3 run.py                                   # pi in the current directory; harnesses scoped to this directory
    python3 run.py --project-repo jinsu/mac-dev      # ... scoped to a repo_id on the server instead
    python3 run.py --scenario gir                    # GIR-shaped repo + the GIR harnesses (needs ../handoff)
    python3 run.py publish --workspace <handoff workspace> --repo owner/name   # put harnesses on the rag server
    python3 run.py ingest <transcript.jsonl>... [--repo owner/name]            # add sessions to the rag server
    python3 run.py stop                              # stop the rag server (data stays in .data/)
    python3 run.py --rebuild --scenario gir --auto-approve -- --mode json -p "지시"   # args after -- go to pi

Containers (network `pi-handoff`):
- `pi-handoff-rag`: the rag server = rag_db dev branch (../rag_db or RAG_DB_SRC): episode API + harness MCP (/mcp).
  Data: .data/rag/episodes.db, harnesses: .data/harnesses/. Published on 127.0.0.1:8765 for this machine.
- `pi-handoff` (one per run): pi + extension/index.ts. The working directory is mounted at the same absolute path;
  ~/.pi (PI_HOME) keeps pi's login and sessions (`/login` once inside pi).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / ".data"
PI_IMAGE, RAG_IMAGE, RAG_NAME, NETWORK = "pi-handoff", "pi-handoff-rag", "pi-handoff-rag", "pi-handoff"
RAG_PORT = 8765
RAG_SRC = Path(os.environ.get("RAG_DB_SRC", ROOT.parent / "rag_db")).expanduser()
HANDOFF_SRC = Path(os.environ.get("HANDOFF_SRC", ROOT.parent / "handoff")).expanduser()  # harness generation (experiments)
DEFAULT_PI_ARGS = ["--provider", "openai-codex", "--model", "gpt-6-luna"]
GIR_REPO = "jinsu/gir"


def run(cmd: list[str], **kw) -> subprocess.CompletedProcess:
    """Setup commands log to stderr, so stdout carries only pi's output (e.g. --mode json)."""
    print("$", " ".join(cmd), file=sys.stderr)
    return subprocess.run(cmd, check=True, stdout=sys.stderr, **kw)


def quiet(cmd: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True)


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


def ensure_rag(recreate: bool) -> None:
    if quiet(["docker", "network", "inspect", NETWORK]).returncode:
        run(["docker", "network", "create", NETWORK])
    state = quiet(["docker", "inspect", "-f", "{{.State.Running}}", RAG_NAME])
    if state.returncode == 0 and recreate:
        run(["docker", "rm", "-f", RAG_NAME])
        state = quiet(["docker", "inspect", "-f", "{{.State.Running}}", RAG_NAME])
    if state.returncode:
        for d in ("rag", "harnesses"):
            (DATA / d).mkdir(parents=True, exist_ok=True)
        run(["docker", "run", "-d", "--name", RAG_NAME, "--network", NETWORK, "--restart", "unless-stopped",
             "-p", f"127.0.0.1:{RAG_PORT}:{RAG_PORT}", "-v", f"{DATA / 'rag'}:/data", "-v", f"{DATA / 'harnesses'}:/harness:ro",
             RAG_IMAGE])
    elif state.stdout.strip() != "true":
        run(["docker", "start", RAG_NAME])
    for _ in range(40):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{RAG_PORT}/v1/categories", timeout=2).close()
            return
        except OSError:
            time.sleep(0.5)
    sys.exit(f"rag 서버가 응답하지 않습니다: docker logs {RAG_NAME}")


def up(rebuild: bool = False) -> None:
    ensure_docker()
    ensure_rag(recreate=ensure_images(rebuild))


# ---- rag server data -------------------------------------------------------------------------------

def handoff(*args: str) -> None:
    """The handoff experiments repo (harness generation / export, GIR fixture)."""
    if not (HANDOFF_SRC / "pyproject.toml").is_file():
        sys.exit(f"handoff 저장소가 없습니다: {HANDOFF_SRC} (HANDOFF_SRC로 지정)")
    run(["uv", "run", "--project", str(HANDOFF_SRC), *args])


def publish(workspace: Path, repo: str | None, path: str | None) -> None:
    """handoff export-harnesses into the server's harness dir (the server reads it on every request)."""
    args = ["handoff", "export-harnesses", "--workspace", str(workspace.expanduser().resolve()), "--out", str(DATA / "harnesses")]
    handoff(*args, *(["--repo", repo] if repo else []), *(["--project-path", path] if path else []))


def ingest(files: list[Path], repo: str | None) -> None:
    files = [f.expanduser().resolve() for f in files]
    store = DATA / "rag"
    cmd = ["docker", "run", "--rm", "-v", f"{store}:/data"]
    for f in files:
        cmd += ["-v", f"{f}:{f}:ro"]
    cmd += ["--entrypoint", "python", RAG_IMAGE, "api/store.py", "ingest", "--db", "/data/episodes.db"]
    repo_map = store / ".repo-map.json"
    if repo:  # store.py keys --repo-map by transcript file name
        repo_map.write_text(json.dumps([{"session_id": f.stem, "repo_id": repo} for f in files]))
        cmd += ["--repo-map", "/data/.repo-map.json"]
    try:
        run(cmd + [str(f) for f in files])
    finally:
        repo_map.unlink(missing_ok=True)


# ---- pi --------------------------------------------------------------------------------------------

def scenario_gir(env: dict[str, str]) -> Path:
    """GIR harnesses on the server (once) and a fresh GIR-shaped repo with a train.py that records its GPU."""
    if not any((DATA / "harnesses" / "jinsu__gir").glob("*.json")):
        publish(HANDOFF_SRC / ".handoff" / "gir-ws", GIR_REPO, None)
    repo = DATA / "gir-repo"
    shutil.rmtree(repo, ignore_errors=True)
    handoff("python", "-c", f"from pathlib import Path; from handoff.eval.fixture import make_fixture_repo; "
                            f"make_fixture_repo(Path({str(repo)!r}))")
    env["HANDOFF_PROJECT_REPO"] = GIR_REPO
    print("지시 예: 울산 seed 245로 학습 돌리고 결과 보고해  (결과: output/experiments/*.json 의 cuda_visible_devices)",
          file=sys.stderr)
    return repo


def git_identity() -> list[str]:
    name = quiet(["git", "config", "user.name"]).stdout.strip() or "pi-handoff"
    email = quiet(["git", "config", "user.email"]).stdout.strip() or "pi-handoff@localhost"
    return [f"GIT_{who}_{what}={value}" for who in ("AUTHOR", "COMMITTER") for what, value in (("NAME", name), ("EMAIL", email))]


def pi_command(workdir: Path, env: dict[str, str], pi_args: list[str]) -> list[str]:
    pi_home = Path(env.get("PI_HOME", Path.home() / ".pi")).expanduser()
    (pi_home / "agent").mkdir(parents=True, exist_ok=True)
    models = pi_home / "agent" / "models.json"
    if not models.exists():  # pi 0.73's ChatGPT model list predates the models a ChatGPT account serves now
        shutil.copy(ROOT / "models.json", models)
    handoff_env = {k: v for k, v in env.items() if k.startswith("HANDOFF_") and k != "HANDOFF_SRC"}
    handoff_env.setdefault("HANDOFF_SERVER_URL", f"http://{RAG_NAME}:{RAG_PORT}/mcp")
    tty = "-it" if sys.stdin.isatty() and sys.stdout.isatty() else "-i"
    cmd = ["docker", "run", "--rm", tty, "--network", NETWORK, "-w", str(workdir), "-v", f"{workdir}:{workdir}",
           "-v", f"{pi_home}:/root/.pi", "-p", "127.0.0.1:1455:1455",  # /login OAuth callback
           # uv: downloaded Pythons and packages survive across runs; the project's venv lives in the volume, not in
           # the mounted checkout (a Linux .venv there would clobber the host's)
           "-v", "pi-handoff-uv:/root/.local/share/uv", "-v", "pi-handoff-cache:/root/.cache"]
    venv = f"/root/.local/share/uv/project-envs/{workdir.name}-{hashlib.sha256(str(workdir).encode()).hexdigest()[:8]}"
    for kv in git_identity() + [f"UV_PROJECT_ENVIRONMENT={venv}"] + [f"{k}={v}" for k, v in handoff_env.items()]:
        cmd += ["-e", kv]
    return cmd + [PI_IMAGE, *pi_args]


def main_pi(argv: list[str]) -> None:
    ap = argparse.ArgumentParser(prog="run.py", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--scenario", choices=("gir",), help="미리 준비된 테스트 환경")
    ap.add_argument("--workdir", type=Path, help="pi가 작업할 디렉터리 (기본: 현재 디렉터리, 시나리오면 시나리오 저장소)")
    ap.add_argument("--rebuild", action="store_true", help="이미지를 다시 빌드")
    ap.add_argument("--auto-approve", action="store_true", help="UI 없는 -p 모드용: 실행 불가 핵심 단계가 있어도 시작")
    ap.add_argument("--project-repo", help="서버에서 이 repo_id의 하네스를 쓴다 (기본: 작업 디렉터리 경로로 찾음)")
    ap.add_argument("pi_args", nargs=argparse.REMAINDER, help="-- 뒤의 인자는 pi에 그대로 (기본: --provider openai-codex --model gpt-6-luna)")
    args = ap.parse_args(argv)
    pi_args = args.pi_args[1:] if args.pi_args[:1] == ["--"] else args.pi_args
    if not any(a in ("--model", "--provider") for a in pi_args):
        pi_args = DEFAULT_PI_ARGS + pi_args

    up(args.rebuild)
    env = dict(os.environ)
    if args.auto_approve:
        env["HANDOFF_AUTO_APPROVE"] = "1"
    if args.project_repo:
        env["HANDOFF_PROJECT_REPO"] = args.project_repo
    workdir = scenario_gir(env) if args.scenario == "gir" else Path.cwd()
    cmd = pi_command((args.workdir or workdir).expanduser().resolve(), env, pi_args)
    print("$", " ".join(cmd), file=sys.stderr)
    sys.exit(subprocess.run(cmd).returncode)


def main() -> None:
    argv = sys.argv[1:]
    if argv[:1] == ["publish"]:
        ap = argparse.ArgumentParser(prog="run.py publish", description="handoff 작업공간의 승인된 하네스를 rag 서버에 올린다")
        ap.add_argument("--workspace", type=Path, required=True)
        scope = ap.add_mutually_exclusive_group(required=True)
        scope.add_argument("--repo", help="프로젝트 repo_id (owner/name)")
        scope.add_argument("--project-path", help="프로젝트 작업 디렉터리")
        a = ap.parse_args(argv[1:])
        publish(a.workspace, a.repo, a.project_path)
    elif argv[:1] == ["ingest"]:
        ap = argparse.ArgumentParser(prog="run.py ingest", description="claude-code / omp 세션을 rag 서버에 넣는다")
        ap.add_argument("files", nargs="+", type=Path)
        ap.add_argument("--repo", help="repo_id로 저장 (omp 세션은 작업 디렉터리가 기록되지 않아 --repo로 범위를 정한다)")
        a = ap.parse_args(argv[1:])
        up()
        ingest(a.files, a.repo)
    elif argv[:1] == ["stop"]:
        run(["docker", "stop", RAG_NAME])
    else:
        main_pi(argv)


if __name__ == "__main__":
    main()
