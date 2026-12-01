"""Fetch a remote Git snapshot without checking out or executing repository code."""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from urllib.parse import urlsplit, urlunsplit

from .errors import DocumentError
from .safety import safe_local, sha


def remote_config(value: object) -> dict:
    if not isinstance(value, dict) or set(value) - {"url", "ref"}:
        raise DocumentError("REMOTE_CONFIG_INVALID", "remote에는 Git URL과 선택적인 ref를 지정하세요.")
    url, ref = value.get("url"), value.get("ref", "HEAD")
    if not isinstance(url, str) or len(url) > 2000 or any(c.isspace() for c in url):
        raise DocumentError("REMOTE_URL_INVALID", "HTTPS 또는 SSH Git 저장소 URL이 필요합니다.")
    # Accept the familiar GitHub SSH spelling, but never a local path or ext:: command.
    match = re.fullmatch(r"([A-Za-z0-9_-]+)@([A-Za-z0-9.-]+):(.+)", url)
    if match:
        url = f"ssh://{match[1]}@{match[2]}/{match[3]}"
    try:
        parsed = urlsplit(url)
        valid = (parsed.scheme in {"https", "ssh"} and parsed.hostname and parsed.path not in {"", "/"}
                 and not parsed.password and not parsed.query and not parsed.fragment
                 and (parsed.scheme != "https" or not parsed.username)
                 and not any(ord(c) < 32 for c in url))
        parsed.port  # Reject malformed ports before starting Git.
    except ValueError:
        valid = False
    if not valid:
        raise DocumentError("REMOTE_URL_INVALID", "인증 비밀을 포함하지 않는 HTTPS 또는 SSH Git URL이 필요합니다.")
    if (not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,199}", ref)
            or ".." in ref or "//" in ref or ref.endswith(("/", ".", ".lock"))):
        raise DocumentError("REMOTE_REF_INVALID", "유효한 Git 브랜치·태그·커밋을 지정하세요.")
    return {"url": url, "ref": ref}


def remote_root(request_file: Path) -> Path:
    # Each request has its own object store; never fetch into the user's checkout.
    return safe_local(request_file.parent, ".document-agent/git/" + sha(str(request_file))[:24])


def fetch_snapshot(request) -> dict:
    config = remote_config(request.remote)
    git = shutil.which("git")
    if not git:
        raise DocumentError("GIT_UNAVAILABLE", "원격 코드를 가져오려면 Git이 필요합니다.")
    root = remote_root(request.request_file)
    if root != request.repo_root:
        raise DocumentError("REMOTE_CONFIG_INVALID", "원격 코드 저장 위치가 요청과 다릅니다.")
    root.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_TERMINAL_PROMPT="0", GCM_INTERACTIVE="never",
               GIT_SSH_COMMAND="ssh -oBatchMode=yes", LC_ALL="C")
    hooks = root / "disabled-hooks"
    hooks.mkdir(exist_ok=True)
    prefix = [git, "--no-optional-locks", "-c", "core.hooksPath=" + str(hooks),
              "-c", "core.fsmonitor=false", "-c", "protocol.file.allow=never",
              "-c", "protocol.ext.allow=never", "-C", str(root)]

    def command(*args):
        try:
            # Git progress/errors may contain private URLs. Never echo stderr.
            with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
                result = subprocess.run([*prefix, *args], stdout=output, stderr=errors,
                                        timeout=90, env=env, shell=False)
                if result.returncode:
                    raise DocumentError("REMOTE_FETCH_FAILED", "Git 저장소·ref·접근 권한을 확인하세요. 원격 코드 수집에 실패했습니다.")
                output.seek(0)
                raw = output.read(4097)
                if len(raw) > 4096:
                    raise DocumentError("REMOTE_FETCH_FAILED", "원격 Git 응답이 상한을 초과했습니다.")
                return raw
        except subprocess.TimeoutExpired:
            raise DocumentError("REMOTE_FETCH_TIMEOUT", "원격 Git 수집 제한 시간을 초과했습니다.") from None
        except OSError:
            raise DocumentError("GIT_UNAVAILABLE", "Git 명령을 시작할 수 없습니다.") from None

    if not (root / ".git").exists():
        command("init", "--quiet")
    command("fetch", "--quiet", "--depth=5", "--no-tags", "--no-recurse-submodules", "--no-auto-maintenance",
            "--", config["url"], config["ref"])
    revision = command("rev-parse", "--verify", "FETCH_HEAD^{commit}").decode("ascii").strip()
    if not re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", revision):
        raise DocumentError("REMOTE_FETCH_FAILED", "원격 커밋을 확정하지 못했습니다.")
    return {"mode": "commit", "revision": revision, "dirty": False, "git_status": "available",
            "file_hashes": {}, "remote": {**config, "resolved_commit": revision,
                "fetch_depth": 5, "history_complete": False, "checkout_performed": False}}


def source_url(url: str, revision: str, path: str) -> str | None:
    from urllib.parse import quote
    parsed = urlsplit(url)
    if parsed.hostname != "github.com":
        return None
    repository = parsed.path.removesuffix(".git").rstrip("/")
    return urlunsplit(("https", "github.com", repository + "/blob/" + revision + "/" + quote(path, safe="/"), "", ""))
