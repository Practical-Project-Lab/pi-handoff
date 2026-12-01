"""④ 색인·조회 — 작업을 시작하는 에이전트에게 **관련 spec 항목과 구현 상태만** 돌려준다. LLM을 부르지 않는다.

입력: 지시문(무엇을 하려는지)과 작업할 파일 목록.
순위: 1) 작업 파일과 spec frontmatter targets 가 겹치는 spec 파일의 항목 (파일 겹침 우선)
      2) 지시문과 글자 trigram이 많이 겹치는 항목 (의미 검색의 축소판 — spec/이 작을 때는 이걸로 충분하다)
상태는 spec/_status.json (judge_status.py 결과)에서 붙인다: [x] verified · [~] implemented · [ ] planned · [!] violated
과거 결정은 db_adapter.past_decisions() 하나로만 가져온다 (기본은 꺼짐).

출력은 에이전트가 바로 읽는 마크다운(기본) 또는 JSON.

usage:
  python query.py --spec spec/ "빈칸 힌트를 초성으로 바꿔줘" [--files static/typing.js ...] [--k 8] [--json]
                  [--db sqlite --db-path <exp_swe.db> [--db-scope monodreams]]
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import db_adapter                 # noqa: E402
import detect_changes as D        # noqa: E402
import judge_status as J          # noqa: E402

MARK = J.MARK
SKIP_SECTIONS = ("2. 공개 표면",)  # §2는 코드에서 뽑은 것이라 조회 결과에서는 파일 단위로만 알려 준다


def load_status(spec_dir: str) -> dict:
    p = os.path.join(spec_dir, J.STATUS_FILE)
    if not os.path.exists(p): return {}
    return {(it["spec_file"], D.norm(it["text"])): it for it in json.load(open(p, encoding="utf-8")).get("items", [])}


def search(spec_dir: str, instruction: str, files: list[str] | None = None, k: int = 8) -> dict:
    files = files or []
    status = load_status(spec_dir)
    q = D.trigrams(instruction)
    hits, by_file = [], {}
    for f in D.spec_files(spec_dir):
        txt = D.read(os.path.join(spec_dir, f)); fm = D.frontmatter(txt)
        targets = fm.get("targets") or []
        overlap = [t for t in targets for w in files if J.same_file(t, w)]
        by_file[f] = {"name": fm.get("name"), "targets": targets, "file_overlap": overlap}
        for it in D.items(txt):
            if any(s in it["section"] for s in SKIP_SECTIONS) or it["text"].startswith("<!--"): continue
            g = D.trigrams(it["text"])
            lex = len(q & g) / max(1, min(len(q), len(g))) if q and g else 0.0
            st = status.get((f, D.norm(it["text"])))
            score = (1.0 if overlap else 0.0) + lex
            if score <= 0.05: continue
            hits.append({"spec_file": f, "section": it["section"], "text": it["text"], "score": round(score, 3),
                         "file_overlap": bool(overlap), "status": st["status"] if st else None,
                         "status_notes": st["notes"] if st else [], "code": [f"{t['file']}:{t['name']}" for t in (st or {}).get("touched_symbols", [])][:4]})
    hits.sort(key=lambda h: (-h["score"], h["spec_file"]))
    # 위반·미구현은 작업 시작 시 먼저 알아야 하므로 상위 k 밖에 있어도 파일이 겹치면 넣는다
    top = hits[:k] + [h for h in hits[k:] if h["file_overlap"] and h["status"] in ("violated", "planned")]
    return {"instruction": instruction, "files": files, "items": top,
            "spec_files": {f: v for f, v in by_file.items() if v["file_overlap"] or any(h["spec_file"] == f for h in top)}}


def render(res: dict, decisions: list[dict] | None) -> str:
    out = ["## 관련 spec"]
    if not res["items"]: out.append("- 관련 spec 항목이 없습니다. 새 기능이면 작업 끝에 spec 추가 수정안을 만드세요.")
    cur = None
    for h in res["items"]:
        if h["spec_file"] != cur:
            cur = h["spec_file"]; meta = res["spec_files"].get(cur, {})
            tag = " ← 작업 파일과 겹침" if meta.get("file_overlap") else ""
            out += ["", f"### spec/{cur} ({meta.get('name') or ''}){tag}"]
        mark = MARK.get(h["status"], "[?]") if h["status"] else "[?]"
        first = h["text"].split("\n")[0][:120]
        extra = ""
        if h["code"]: extra += " (" + ", ".join(h["code"]) + ")"
        if h["status"] == "violated": extra += " — **위반 보고 있음, 먼저 확인**"
        elif h["status_notes"]: extra += " — " + "; ".join(h["status_notes"])
        out.append(f"- {mark} {first}{extra}  ·  {h['section']}")
    out += ["", "상태: [x] 검증됨 · [~] 구현됨(테스트 통과 없음) · [ ] 요청만 있음 · [!] 위반 · [?] 판정 전",
            "spec과 다르게 구현해야 하면 멈추고 사용자에게 확인한다. §2 공개 표면은 spec 파일을 직접 연다."]
    if decisions is not None:
        out += ["", "## 과거 결정 (팀 DB)"]
        if not decisions: out.append("- 없음")
        elif any(d.get("unverified") for d in decisions):
            out.append("- 키워드가 겹친 **검증 안 된 후보**다. 관련 없을 수 있으니 이 작업과 맞는지 확인한 뒤에만 근거로 쓴다.")
        for d in decisions:
            hist = " → ".join(x["id"] for x in d["history"]) if len(d["history"]) > 1 else ""
            why = f" — 이유: {d['reason'][:80]}" if d.get("reason") else " — (이유 기록 없음)"
            out.append(f"- {d['id']} [{d['status']}] {d['text'][:120]}{why}" + (f"  · 이력 {hist}" if hist else ""))
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("instruction"); ap.add_argument("--spec", required=True)
    ap.add_argument("--files", nargs="*", default=[]); ap.add_argument("--k", type=int, default=8)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--db", choices=["none", "agentmem", "sqlite", "mcp"]); ap.add_argument("--db-path", help="sqlite 파일 또는 agentmem MCP 주소")
    ap.add_argument("--db-scope")
    a = ap.parse_args(argv)
    res = search(a.spec, a.instruction, a.files, a.k)
    decisions = None
    if a.db and a.db != "none":
        try: decisions = db_adapter.past_decisions(a.instruction, a.files, 5, a.db, a.db_path, a.db_scope)
        except (db_adapter.HistoryError, FileNotFoundError) as e:
            print(f"과거 결정 조회 생략: {e}", file=sys.stderr)
    if a.json: print(json.dumps({**res, "decisions": decisions}, ensure_ascii=False, indent=1))
    else: print(render(res, decisions))


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
    main()
