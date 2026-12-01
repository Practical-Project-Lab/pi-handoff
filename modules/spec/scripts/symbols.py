"""파일·함수 목록 추출 (③ 상태 판정과 spec §2 공개 표면에서 쓴다). LLM을 부르지 않는다. 표준 라이브러리만 쓴다.

두 가지를 한다.
  scan    : 프로젝트의 심볼 목록 — 파일, 전체 이름(Cart.total), 종류, 줄 범위, 미구현 여부(is_stub), 본문 해시(body_hash)
  surface : 파일 하나의 spec §2 공개 표면 코드 블록 — import 문 + 모듈 수준 상수(실제 값) + 시그니처(본문은 자리 표시)
            (spec-format-exp 08·09: §2에 import와 모듈 상수가 있어야 생성 코드가 이름을 정의한다)

지원 언어: Python(ast), JavaScript/TypeScript(.js .mjs .jsx .ts .tsx — 가벼운 구조 스캐너. 문자열·주석·템플릿·정규식을 가린 뒤 중괄호 짝으로 범위를 잡는다)

usage:
  python symbols.py scan <프로젝트 루트> [-o symbols.json] [--include-tests]
  python symbols.py surface <파일> [--root <프로젝트 루트>]
"""
from __future__ import annotations

import argparse
import ast
import datetime
import hashlib
import json
import os
import re
import subprocess
import sys

SKIP_DIRS = {".git", "node_modules", "dist", "build", ".venv", "venv", "__pycache__", ".pytest_cache", ".next", "coverage", ".spec_work", "spec"}
PY_EXT = {".py"}
JS_EXT = {".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx"}
BODY_NOTE = "본문은 §3 참조"


def h(text: str) -> str:
    return hashlib.sha1(re.sub(r"\s+", " ", text).strip().encode("utf-8")).hexdigest()[:8]


def is_test_path(rel: str) -> bool:
    b = os.path.basename(rel)
    return (rel.replace("\\", "/").split("/")[0] in ("tests", "test", "__tests__") or b.startswith("test_")
            or b.endswith("_test.py") or re.search(r"\.(test|spec)\.[jt]sx?$", b) is not None)


# ================================================================ Python
def _py_stub(node) -> bool:
    body = list(node.body)
    if body and isinstance(body[0], ast.Expr) and isinstance(getattr(body[0], "value", None), ast.Constant) and isinstance(body[0].value.value, str):
        body = body[1:]                                   # docstring 제외
    if not body: return True
    for s in body:
        if isinstance(s, ast.Pass): continue
        if isinstance(s, ast.Expr) and isinstance(s.value, ast.Constant) and s.value.value is Ellipsis: continue
        if isinstance(s, ast.Raise) and "NotImplementedError" in ast.unparse(s): continue
        return False
    return True


def _py_sig(node) -> list[str]:
    out = ["@" + ast.unparse(d) for d in node.decorator_list]
    if isinstance(node, ast.ClassDef):
        bases = [ast.unparse(b) for b in node.bases] + [ast.unparse(k) for k in node.keywords]
        return out + [f"class {node.name}" + (f"({', '.join(bases)})" if bases else "") + ":"]
    ret = f" -> {ast.unparse(node.returns)}" if node.returns else ""
    pre = "async def" if isinstance(node, ast.AsyncFunctionDef) else "def"
    return out + [f"{pre} {node.name}({ast.unparse(node.args)}){ret}:"]


def py_scan(src: str, rel: str) -> dict:
    tree = ast.parse(src)
    lines = src.split("\n")
    seg = lambda n: "\n".join(lines[n.lineno - 1:n.end_lineno])
    syms, imports, consts = [], [], []
    doc = ast.get_docstring(tree, clean=False)

    def add(node, qual, kind):
        start = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
        body_src = "\n".join(lines[node.body[0].lineno - 1:node.end_lineno]) if node.body else ""
        syms.append({"file": rel, "name": qual, "kind": kind, "lines": [start, node.end_lineno],
                     "is_stub": _py_stub(node) if kind != "class" else False, "body_hash": h(body_src),
                     "exported": not node.name.startswith("_")})

    for n in tree.body:
        if isinstance(n, (ast.Import, ast.ImportFrom)): imports.append(seg(n))
        elif isinstance(n, (ast.Assign, ast.AnnAssign)) or (isinstance(n, ast.Expr) is False and isinstance(n, ast.AugAssign)):
            consts.append(seg(n))
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)): add(n, n.name, "function")
        elif isinstance(n, ast.ClassDef):
            add(n, n.name, "class")
            for m in n.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)): add(m, f"{n.name}.{m.name}", "method")
    return {"lang": "python", "docstring": doc, "imports": imports, "constants": consts, "symbols": syms, "_tree": tree, "_lines": lines}


def py_surface(info: dict, rel: str) -> str:
    tree, lines = info["_tree"], info["_lines"]
    out = [f"# {rel}"]
    if info["docstring"] is not None: out.append('"""' + info["docstring"] + '"""')
    if info["imports"]: out += ([""] if len(out) > 1 else []) + info["imports"]
    for n in tree.body:
        if isinstance(n, (ast.Assign, ast.AnnAssign)):
            out += ["", "\n".join(lines[n.lineno - 1:n.end_lineno])]
        elif isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out += ["", *_py_sig(n), f"    # {BODY_NOTE}"]
        elif isinstance(n, ast.ClassDef):
            out += ["", ""] + _py_sig(n)
            inner = []
            d = ast.get_docstring(n, clean=False)
            if d is not None: inner.append(f'    """{d}"""')
            for m in n.body:
                if isinstance(m, (ast.Assign, ast.AnnAssign)):
                    inner += ["    " + l.strip() if i == 0 else l for i, l in enumerate(lines[m.lineno - 1:m.end_lineno])]
                elif isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    inner += [""] + ["    " + s for s in _py_sig(m)] + [f"        # {BODY_NOTE}"]
            out += inner or ["    pass"]
    return re.sub(r"\n{3,}", "\n\n\n", "\n".join(out)).strip("\n")


# ================================================================ JS / TS
def js_mask(src: str) -> str:
    """문자열·주석·템플릿·정규식 내용을 공백으로 가린다(줄바꿈은 남겨 줄 번호를 지킨다)."""
    out, i, n = list(src), 0, len(src)
    prev = ""                                            # 직전 의미 있는 문자 (정규식 판별용)

    def blank(a, b):
        for k in range(a, b):
            if out[k] != "\n": out[k] = " "

    while i < n:
        c = src[i]
        if src.startswith("//", i):
            j = src.find("\n", i); j = n if j < 0 else j; blank(i, j); i = j; continue
        if src.startswith("/*", i):
            j = src.find("*/", i + 2); j = n if j < 0 else j + 2; blank(i, j); i = j; continue
        if c in "'\"`":
            j = i + 1
            while j < n and src[j] != c:
                j += 2 if src[j] == "\\" else 1
            blank(i + 1, min(j, n)); i = j + 1; prev = c; continue
        if c == "/" and (prev == "" or prev in "(,=:[!&|?{};+-*%<>~^" or re.search(r"\b(return|typeof|case)\s*$", src[max(0, i - 8):i])):
            j, in_cls = i + 1, False
            while j < n and src[j] != "\n":
                if src[j] == "\\": j += 2; continue
                if src[j] == "[": in_cls = True
                elif src[j] == "]": in_cls = False
                elif src[j] == "/" and not in_cls: break
                j += 1
            if j < n and src[j] == "/":
                blank(i + 1, j); i = j + 1; prev = "/"; continue
        if not c.isspace(): prev = c
        i += 1
    return "".join(out)


def _match(masked: str, open_idx: int) -> int:
    """masked[open_idx]의 여는 괄호와 짝인 닫는 괄호 위치."""
    pairs = {"{": "}", "(": ")", "[": "]"}
    stack = []
    for k in range(open_idx, len(masked)):
        ch = masked[k]
        if ch in pairs: stack.append(pairs[ch])
        elif stack and ch == stack[-1]:
            stack.pop()
            if not stack: return k
    return len(masked) - 1


def _stmt_end(masked: str, start: int) -> int:
    """괄호 깊이 0에서 ; 또는 (괄호가 다 닫힌 뒤의) 줄바꿈이 나오는 위치."""
    depth, k = 0, start
    while k < len(masked):
        ch = masked[k]
        if ch in "{([": depth += 1
        elif ch in "})]": depth -= 1
        elif depth <= 0 and ch == ";": return k + 1
        elif depth <= 0 and ch == "\n":
            rest = masked[k + 1:].lstrip()
            if not rest.startswith((".", "?", ":", "+", "-", "*", "/", "&", "|", "=", ",")) and not masked[:k].rstrip().endswith(("=", "=>", ",", "(", "+", "&&", "||", "?", ":")):
                return k
        k += 1
    return len(masked)


TOP_FN = re.compile(r"(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*([A-Za-z_$][\w$]*)?\s*(?:<[^>]*>)?\s*\(")
TOP_CLASS = re.compile(r"(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+([A-Za-z_$][\w$]*)")
TOP_VAR = re.compile(r"(?:export\s+)?(?:declare\s+)?(?:const|let|var)\s+([A-Za-z_$][\w$]*)")
TOP_TYPE = re.compile(r"(?:export\s+)?(?:declare\s+)?(?:interface|type|enum)\s+([A-Za-z_$][\w$]*)")
METHOD = re.compile(r"(?:(?:public|private|protected|static|readonly|async|override|get|set)\s+)*\*?\s*([A-Za-z_$#][\w$]*)\s*(?:<[^>]*>)?\s*\(")


def js_scan(src: str, rel: str) -> dict:
    masked = js_mask(src)
    line_of = lambda idx: src.count("\n", 0, idx) + 1
    syms, imports, consts, parts = [], [], [], []      # parts: surface 조각 (원문 순서)
    i, n = 0, len(src)

    def body_stub(a, b):
        inner = masked[a + 1:b].strip()
        raw = src[a + 1:b]
        return inner == "" or re.fullmatch(r"\s*throw\s+new\s+Error\s*\([^)]*\)\s*;?\s*", raw) is not None and re.search(r"(?i)not\s*implemented|todo", raw) is not None

    while i < n:
        if masked[i].isspace(): i += 1; continue
        rest = masked[i:]
        exported = rest.startswith("export")
        if rest.startswith("import") and re.match(r"import\b", rest):
            e = _stmt_end(masked, i); imports.append(src[i:e].strip()); parts.append(("import", src[i:e].strip())); i = e; continue
        m = TOP_FN.match(rest)
        if m:
            p_open = i + m.end() - 1; p_close = _match(masked, p_open)
            b_open = masked.find("{", p_close)
            b_close = _match(masked, b_open)
            name = m.group(1) or "default"
            syms.append({"file": rel, "name": name, "kind": "function", "lines": [line_of(i), line_of(b_close)],
                         "is_stub": body_stub(b_open, b_close), "body_hash": h(src[b_open + 1:b_close]), "exported": exported})
            parts.append(("sig", src[i:b_open].rstrip() + " { /* " + BODY_NOTE + " */ }"))
            i = b_close + 1; continue
        m = TOP_CLASS.match(rest)
        if m:
            b_open = masked.find("{", i + m.end()); b_close = _match(masked, b_open)
            name = m.group(1)
            syms.append({"file": rel, "name": name, "kind": "class", "lines": [line_of(i), line_of(b_close)],
                         "is_stub": False, "body_hash": h(src[b_open + 1:b_close]), "exported": exported})
            members, k = [], b_open + 1
            while k < b_close:
                if masked[k].isspace() or masked[k] == ";": k += 1; continue
                mm = METHOD.match(masked, k)
                po = mm.end() - 1 if mm else -1          # match(masked, k)의 위치는 절대 위치다
                pc = _match(masked, po) if mm else -1
                bo = masked.find("{", pc) if mm else -1
                semi = masked.find(";", pc) if mm else -1
                is_method = mm is not None and 0 <= bo < b_close and (semi < 0 or bo < semi) and masked[pc + 1:bo].strip()[:1] in ("", ":")
                if is_method:
                    bc = _match(masked, bo)
                    syms.append({"file": rel, "name": f"{name}.{mm.group(1)}", "kind": "method", "lines": [line_of(k), line_of(bc)],
                                 "is_stub": body_stub(bo, bc), "body_hash": h(src[bo + 1:bc]), "exported": exported and not mm.group(1).startswith("#")})
                    members.append("  " + src[k:bo].strip() + " { /* " + BODY_NOTE + " */ }")
                    k = bc + 1; continue
                e = _stmt_end(masked, k); members.append("  " + src[k:min(e, b_close)].strip()); k = max(e, k + 1)
            parts.append(("sig", src[i:b_open].rstrip() + " {\n" + "\n".join(members) + "\n}"))
            i = b_close + 1; continue
        m = TOP_TYPE.match(rest)
        if m:
            e = _stmt_end(masked, i); parts.append(("type", src[i:e].strip())); i = e; continue
        m = TOP_VAR.match(rest)
        if m:
            e = _stmt_end(masked, i)
            stmt_m = masked[i:e]
            arrow = re.search(r"=\s*(?:async\s*)?(?:\([^)]*\)|[A-Za-z_$][\w$]*)\s*(?::[^=]*)?=>\s*{", stmt_m) or re.search(r"=\s*(?:async\s+)?function\b[^{]*{", stmt_m)
            if arrow:
                b_open = i + arrow.end() - 1; b_close = _match(masked, b_open)
                syms.append({"file": rel, "name": m.group(1), "kind": "function", "lines": [line_of(i), line_of(b_close)],
                             "is_stub": body_stub(b_open, b_close), "body_hash": h(src[b_open + 1:b_close]), "exported": exported})
                tail = src[b_close + 1:_stmt_end(masked, b_close + 1)].strip()
                parts.append(("sig", src[i:b_open].rstrip() + " {\n  // " + BODY_NOTE + "\n}" + (tail if tail.startswith((")", ";")) else ";")))
                i = max(_stmt_end(masked, b_close + 1), b_close + 1); continue
            consts.append(src[i:e].strip()); parts.append(("const", src[i:e].strip())); i = e; continue
        if rest.startswith("export"):                    # export default X; export { a, b };
            e = _stmt_end(masked, i); parts.append(("export", src[i:e].strip())); i = e; continue
        e = _stmt_end(masked, i); i = max(e, i + 1)      # 그 밖의 최상위 문장(호출 등)은 표면이 아니다
    return {"lang": "js", "imports": imports, "constants": consts, "symbols": syms, "_parts": parts}


def js_surface(info: dict, rel: str) -> str:
    out, last = [f"// {rel}"], None
    for kind, text in info["_parts"]:
        if kind != last or kind in ("sig", "type"): out.append("")
        out.append(text); last = kind
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip("\n")


# ================================================================ 공통
def analyze(path: str, rel: str) -> dict | None:
    ext = os.path.splitext(path)[1].lower()
    try: src = open(path, encoding="utf-8").read()
    except (UnicodeDecodeError, OSError): return None
    try:
        if ext in PY_EXT: return py_scan(src, rel)
        if ext in JS_EXT: return js_scan(src, rel)
    except SyntaxError as e:
        return {"lang": ext, "error": f"SyntaxError: {e}", "symbols": [], "imports": [], "constants": []}
    return None


def git_head(root: str) -> str | None:
    try:
        r = subprocess.run(["git", "-C", root, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def scan(root: str, include_tests: bool = False) -> dict:
    files, syms, errors = [], [], []
    for d, dirs, fs in os.walk(root):
        dirs[:] = sorted(x for x in dirs if x not in SKIP_DIRS and not x.startswith("."))
        for f in sorted(fs):
            p = os.path.join(d, f); rel = os.path.relpath(p, root).replace("\\", "/")
            if os.path.splitext(f)[1].lower() not in PY_EXT | JS_EXT: continue
            test = is_test_path(rel)
            if test and not include_tests: continue
            info = analyze(p, rel)
            if info is None: continue
            if info.get("error"): errors.append({"file": rel, "error": info["error"]})
            files.append({"file": rel, "lang": info["lang"], "is_test": test, "constants": len(info["constants"]), "imports": len(info["imports"])})
            for s in info["symbols"]: syms.append({**s, "is_test": test})
    return {"root": os.path.abspath(root), "commit": git_head(root), "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
            "files": files, "symbols": syms, "errors": errors}


def visible(text: str) -> str:
    """보이지 않는 문자(제어·서식·사용자 영역)를 \\uXXXX로 적는다. spec을 읽는 쪽이 값을 볼 수 있어야 한다."""
    import unicodedata
    return "".join(c if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cf", "Co", "Cs") else "\\u%04X" % ord(c) for c in text)


def surface(path: str, root: str | None = None) -> str:
    rel = os.path.relpath(path, root).replace("\\", "/") if root else os.path.basename(path)
    info = analyze(path, rel)
    if info is None: raise SystemExit(f"지원하지 않는 파일: {path}")
    if info.get("error"): raise SystemExit(f"{rel}: {info['error']}")
    body = visible(py_surface(info, rel) if info["lang"] == "python" else js_surface(info, rel))
    fence = "python" if info["lang"] == "python" else ("ts" if path.endswith((".ts", ".tsx")) else "js")
    return f"```{fence}\n{body}\n```"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("root"); s.add_argument("-o", "--out"); s.add_argument("--include-tests", action="store_true")
    f = sub.add_parser("surface"); f.add_argument("file"); f.add_argument("--root")
    a = ap.parse_args(argv)
    if a.cmd == "scan":
        r = scan(a.root, a.include_tests)
        text = json.dumps(r, ensure_ascii=False, indent=1)
        if a.out: open(a.out, "w", encoding="utf-8", newline="\n").write(text)
        else: print(text)
        stubs = sum(1 for x in r["symbols"] if x["is_stub"])
        print(f"파일 {len(r['files'])}개, 심볼 {len(r['symbols'])}개 (미구현 {stubs}개), 파싱 오류 {len(r['errors'])}개", file=sys.stderr)
    else:
        print(surface(a.file, a.root))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
    main()
