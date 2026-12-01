from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path
import sys
import tempfile
from uuid import uuid4

from .errors import DocumentError
from .models import Request
from .pipeline import generate_run, prepare_run
from .writers.claude import DEFAULT_MODEL, WriterSettings


def main(argv=None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="실제 코드·Git·제공 기록 기반 한국어 인수인계 문서")
    sub = parser.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="API 호출 없이 실제 자료 수집·SOURCE·T3 입력 저장")
    generate = sub.add_parser("generate", help="실제 Claude API 1회로 T3 Markdown 생성·검사·저장")
    server = sub.add_parser("serve", help="Pi·Claude Code·Codex가 공유하는 MCP stdio 도구 서버")
    server.add_argument("--repo-root", type=Path, default=Path.cwd())
    server.add_argument("--output-root", type=Path)
    server.add_argument("--host", choices=["pi", "claude-code", "codex", "mcp"], default="mcp")
    server.add_argument("--git-url", default=os.environ.get("DOCUMENT_GIT_URL"), help="호스트가 문서화할 원격 Git 저장소 URL")
    server.add_argument("--revision", default=os.environ.get("DOCUMENT_GIT_REF"), help="원격 브랜치·태그·커밋. 기본 HEAD")
    for command in (prepare, generate):
        source = command.add_mutually_exclusive_group()
        source.add_argument("--request", type=Path)
        source.add_argument("--repo-root", type=Path)
        source.add_argument("--git-url", help="로컬에 없는 코드의 원격 Git 저장소 URL")
        command.add_argument("--question")
        command.add_argument("--feature")
        command.add_argument("--repo-id")
        command.add_argument("--file", action="append")
        command.add_argument("--snapshot-mode", choices=["commit", "working_tree"])
        command.add_argument("--revision")
        command.add_argument("--history-export", type=Path)
        command.add_argument("--output-dir", type=Path)
    generate.add_argument("--model", default=os.environ.get("ANTHROPIC_MODEL") or DEFAULT_MODEL)
    generate.add_argument("--max-tokens", type=int, default=4096)
    generate.add_argument("--timeout", type=float, default=120)
    generate.add_argument("--context-tokens", type=int)
    args = parser.parse_args(argv)
    try:
        if args.command == "serve":
            from .mcp import serve
            if args.revision and not args.git_url:
                raise DocumentError("INVALID_REQUEST", "serve의 --revision에는 --git-url이 필요합니다.")
            return serve(args.repo_root, host=args.host, output_root=args.output_root,
                         remote_config={"url": args.git_url, "ref": args.revision or "HEAD"} if args.git_url else None)
        with ExitStack() as stack:
            if args.request:
                overrides = [args.question, args.feature, args.repo_id, args.file, args.snapshot_mode,
                             args.revision, args.history_export, args.output_dir]
                if any(value is not None for value in overrides):
                    raise DocumentError("INVALID_REQUEST", "--request와 직접 입력 옵션은 함께 사용할 수 없습니다.")
                path = args.request
            else:
                if not args.question:
                    raise DocumentError("INVALID_REQUEST", "--question 또는 --request가 필요합니다.")
                root = (args.repo_root or Path.cwd()).resolve()
                output = args.output_dir.resolve() if args.output_dir else root / "outputs" / ("handoff-" + uuid4().hex)
                data = {"schema_version": "1.0", "repo_root": str(root), "question": args.question,
                        "repo_id": args.repo_id, "target": {"files": args.file or []},
                        "snapshot": {"mode": args.snapshot_mode or ("commit" if args.revision else "working_tree")},
                        "output_dir": str(output)}
                if args.git_url:
                    data.pop("repo_root")
                    data["remote"] = {"url": args.git_url, "ref": args.revision or "HEAD"}
                    data["snapshot"]["mode"] = args.snapshot_mode or "commit"
                if args.feature is not None:
                    data["feature"] = args.feature
                if args.revision is not None:
                    data["snapshot"]["revision"] = args.revision
                if args.history_export is not None:
                    data["history"] = {"mode": "export", "path": str(args.history_export.resolve())}
                temporary = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="document-request-")))
                path = temporary / "request.json"
                path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            request = Request.load(path)
            if args.command == "prepare":
                result, code = prepare_run(request), 0
            else:
                settings = WriterSettings(args.model, args.max_tokens, args.timeout, args.context_tokens)
                code, result = generate_run(request, settings)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return code
    except (DocumentError, OSError) as error:
        detail = error.to_dict() if isinstance(error, DocumentError) else {"code": "IO_ERROR", "message": "파일 처리에 실패했습니다."}
        clarification = getattr(error, "clarification", None)
        print(json.dumps({"status": "needs_clarification" if clarification else "failed", "error": detail,
                          **({"clarification": clarification} if clarification else {})}, ensure_ascii=False),
              file=sys.stderr if args.command == "serve" else sys.stdout)
        return 1
