"""③ 상태 판정 — 승인된 spec 항목마다 구현 상태를 **증거로** 판정한다. LLM을 부르지 않는다.

편향 방지: 판정에 에이전트의 완료 보고("구현했습니다")를 쓰지 않는다. 쓰는 증거는 세 가지뿐이다.
  요청  : spec/_log.jsonl 에 남은 승인 기록의 근거 인용(사용자 발화 위치)
  수정  : 요청 이후 그 spec의 targets 파일에 적용된 file_change (오류 난 수정 제외)
  테스트: 마지막 수정 이후 실제로 테스트 러너를 실행한 command_run 과 그 종료 코드

상태 규칙 (위에서부터 먼저 맞는 것):
  violated    : 마지막 수정 이후의 불만 발화가 있다 (불만 연결은 에이전트가 complaints.json 에 쓰고, 인용은 원문과 기계로 대조)
  verified    : 수정이 있고, 마지막 수정 이후 가장 최근 테스트 실행이 통과했다
  implemented : 수정이 있지만 그 뒤 통과한 테스트가 없다 (실패했으면 note에 적는다)
  planned     : 요청 이후 targets 파일 수정이 없다. 또는 수정한 함수가 전부 미구현(stub)이다
덧붙임: 이전 판정 때 verified 였던 항목의 함수 본문 해시가 지금과 다르면 note 에 "검증 뒤 코드 바뀜"을 단다.

결과는 spec 본문이 아니라 spec/_status.json 에 쓴다 (구현 상태가 spec 본문에 들어가면 consumer 점수에 영향을 줄 수 있는 새 변수라서).

usage:
  python judge_status.py --events E.jsonl --spec spec/ [--project <루트>] [--complaints C.json] [--markdown] [--as-of ISO시각]
  complaints.json: [{"spec_file": "..", "item": "<항목 문장 일부>", "session_id": "..", "seq": 582, "quote": "<발화 원문 그대로>"}]
  spec/_config.json (선택): {"test_commands": ["make check", ...]}  — 기본 러너 목록에 더할 프로젝트 테스트 명령
"""
from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import detect_changes as D   # noqa: E402  (spec 항목 파싱·인용 정규화 재사용)
import symbols as S          # noqa: E402

STATUS_FILE = "_status.json"
RUNNERS = [r"python[0-9.]*\s+-m\s+pytest", r"py\.test", r"pytest", r"npm\s+(?:run\s+)?test", r"(?:npx|yarn|pnpm)\s+(?:run\s+)?(?:test|jest|vitest)",
           r"node\s+--test", r"jest", r"vitest", r"go\s+test", r"cargo\s+test", r"dotnet\s+test", r"mvn\s+test", r"\.?/?gradlew(?:\.bat)?\s+test",
           r"gradle\s+test", r"python[0-9.]*\s+-m\s+unittest"]
SEGMENT_SPLIT = re.compile(r"\s*(?:&&|\|\||;|\||\n)\s*")
PREFIX = re.compile(r"^(?:cd\s+\S+|set\s+\S+|export\s+\S+|\$env:\S+\s*=\s*\S+|[A-Z_]+=\S+)\s*")


def test_runner(cmd: str, extra: list[str]) -> bool:
    """명령을 &&·;·| 등으로 나눈 조각 중 하나가 테스트 러너로 **시작**하면 테스트 실행이다.
    (예: `pip list | Select-String pytest` 는 러너로 시작하는 조각이 없으므로 아니다)"""
    pats = [re.compile(r"^(?:" + p + r")\b") for p in RUNNERS] + [re.compile(r"^" + re.escape(x)) for x in extra]
    for seg in SEGMENT_SPLIT.split(cmd.strip()):
        seg = PREFIX.sub("", seg.strip())
        if any(p.match(seg) for p in pats): return True
    return False


FAIL_PATS = [r"\b([1-9]\d*) failed", r"\b([1-9]\d*) errors?\b", r"^# fail ([1-9]\d*)", r"^FAILED\b", r"^FAIL\b", r"Tests:\s+([1-9]\d*) failed", r"\bFAILED \((?:failures|errors)="]
PASS_PATS = [r"\b\d+ passed", r"^# fail 0\b", r"^OK\b", r"Tests:\s+\d+ passed", r"^ok\s"]


def test_outcome(e: dict, extra: list[str]) -> tuple[bool, str]:
    """(통과 여부, 근거). 러너 하나만 실행한 명령은 종료 코드를 믿는다.
    러너 뒤에 파이프·다른 명령이 이어지면 종료 코드가 마지막 명령(필터)의 것이므로, 출력 끝의 테스트 요약을 읽는다."""
    if e.get("cancelled"): return False, "cancelled"
    segs = [s for s in SEGMENT_SPLIT.split((e.get("cmd") or "").strip()) if s.strip()]
    if len(segs) <= 1: return bool(e.get("ok")), "exit_code"
    out = e.get("out_tail") or ""
    if any(re.search(p, out, re.M) for p in FAIL_PATS): return False, "output"
    if any(re.search(p, out, re.M) for p in PASS_PATS): return True, "output"
    return bool(e.get("ok")), "exit_code(필터 뒤라 불확실)"


def norm_path(p: str) -> str:
    return (p or "").replace("\\", "/").lstrip("./").lower()


def same_file(a: str, b: str) -> bool:
    """이벤트 경로(세션 cwd 기준이거나 절대 경로)와 spec targets(프로젝트 기준)를 맞춘다.
    정확히 같거나, 한쪽이 절대 경로라 다른 쪽이 그 끝부분일 때만 같다고 본다."""
    a, b = norm_path(a), norm_path(b)
    if a == b: return True
    absl = lambda p: p.startswith("/") or re.match(r"^[a-z]:/", p) is not None
    return (absl(a) and a.endswith("/" + b)) or (absl(b) and b.endswith("/" + a))


def order(e: dict) -> tuple:
    return (e.get("ts") or "", e.get("seq") or 0)


def current_items(spec_dir: str) -> dict[str, list[dict]]:
    out = {}
    for f in D.spec_files(spec_dir):
        txt = D.read(os.path.join(spec_dir, f))
        out[f] = {"fm": D.frontmatter(txt), "items": D.items(txt), "text": txt}
    return out


def approved_items(spec_dir: str, spec: dict) -> list[dict]:
    """승인 기록 중 새 문장이 지금 spec에 그대로 남아 있는 것. 같은 문장이 여러 번 승인됐으면 마지막 것."""
    p = os.path.join(spec_dir, D.LOG)
    found = {}
    if not os.path.exists(p): return []
    for line in open(p, encoding="utf-8"):
        r = json.loads(line)
        if r.get("event") != "proposal" or r.get("decision") != "approved": continue
        pr = r["proposal"]
        if pr.get("op") not in ("add", "modify"): continue
        sf, new = pr["spec_file"], (pr.get("new_text") or "").strip()
        if sf not in spec or D.norm(new) not in D.norm(spec[sf]["text"]): continue
        found[(sf, D.norm(new))] = {"spec_file": sf, "section": pr.get("section"), "text": new, "evidence": pr.get("evidence") or [],
                                    "targets": spec[sf]["fm"].get("targets") or [], "tests": spec[sf]["fm"].get("tests") or []}
    return list(found.values())


def target_hashes(project, targets):
    """Capture actual target contents so off-transcript edits also stale old proof."""
    if not project:
        return {}
    hashes = {}
    for target in targets:
        try:
            path = D.safe_path(project, target)
            with open(path, 'rb') as source:
                hashes[target] = hashlib.sha256(source.read()).hexdigest()
        except (OSError, ValueError):
            hashes[target] = None
    return hashes


def judge(events: list[dict], spec_dir: str, project: str | None = None, complaints: list[dict] | None = None,
          extra_tests: list[str] | None = None, skip_unrequested: bool = False) -> dict:
    """skip_unrequested: 요청 발화가 이벤트에 없는 항목(--as-of 로 본 과거 시점엔 아직 요청 전)은 결과에서 뺀다."""
    extra_tests = extra_tests or []
    spec = current_items(spec_dir)
    items = approved_items(spec_dir, spec)
    ev_index = D.index_events(events)
    by_pos = {(e["session_id"], e["seq"]): e for e in events if e["kind"] != "session"}
    changes = sorted([e for e in events if e["kind"] == "file_change" and e.get("status") != "error"], key=order)
    tests = sorted([e for e in events if e["kind"] == "command_run" and test_runner(e.get("cmd", ""), extra_tests)], key=order)
    for t in tests: t["test_ok"], t["test_basis"] = test_outcome(t, extra_tests)
    syms = S.scan(project)["symbols"] if project else []
    prev = {}
    sp = os.path.join(spec_dir, STATUS_FILE)
    if os.path.exists(sp):
        for it in json.load(open(sp, encoding="utf-8")).get("items", []): prev[(it["spec_file"], D.norm(it["text"]))] = it

    # 불만: 인용을 원문과 대조해 통과한 것만 쓴다
    comp_ok, comp_bad = [], []
    for c in complaints or []:
        src = ev_index.get((c.get("session_id"), c.get("seq")))
        if src and src["kind"] == "user_message" and len(D.norm(c.get("quote"))) >= D.MIN_QUOTE and D.norm(c["quote"]) in D.norm(src["text"]):
            comp_ok.append({**c, "ts": src.get("ts")})
        else: comp_bad.append(c)

    out = []
    for it in items:
        reqs = [by_pos.get((e.get("session_id"), e.get("seq"))) for e in it["evidence"]]
        reqs = [r for r in reqs if r and r["kind"] == "user_message"]
        req = min(reqs, key=order) if reqs else None
        notes = []
        if req is None:
            if skip_unrequested: continue
            notes.append("요청 위치를 이벤트에서 못 찾음")
        # 요청과 코드의 연결 = 같은 턴의 수정 (인계 문서 "DB에서 가져올 것" 표).
        # 요청 턴에 targets 수정이 없으면(되묻기 뒤 다음 턴에 구현하는 경우) 바로 다음 턴까지 본다.
        on_target = [c for c in changes if any(same_file(c["file"], t) for t in it["targets"])]
        p = prev.get((it["spec_file"], D.norm(it["text"])))
        hashes = target_hashes(project, it["targets"])
        if req is None and p:
            # A branch/session without the original request cannot re-prove it.
            # Keep historical violations unresolved; never erase their complaint.
            cutoff = p.get("last_test") or (p.get("changes") or [p.get("request") or {}])[-1]
            recent = [c for c in on_target if order(c) > order(cutoff)]
            changed = bool(p.get("target_hashes") and hashes != p["target_hashes"])
            if not p.get("target_hashes") and project:
                current = {(s["file"], s["name"]): s.get("body_hash") for s in syms}
                changed = any(current.get((s["file"], s["name"])) != s.get("body_hash")
                              for s in p.get("touched_symbols", []))
            stale = recent or changed
            historical = {**p, "notes": list(p.get("notes", [])),
                          "target_hashes": hashes, "evidence_scope": "stale" if p.get("evidence_scope") == "stale" else "historical"}
            note = "Historical evidence retained; original request absent from active branch/session; not fresh proof."
            if note not in historical["notes"]:
                historical["notes"].append(note)
            if stale:
                historical["evidence_scope"] = "stale"
                if p["status"] == "verified":
                    historical["status"] = "implemented" if recent else "planned"
                stale_note = "Current target edits invalidate historical verification; collect request-linked evidence and re-test."
                if stale_note not in historical["notes"]:
                    historical["notes"].append(stale_note)
            current_complaints = [c for c in comp_ok if c.get("spec_file") == it["spec_file"]
                                  and D.norm(c.get("item")) in D.norm(it["text"])]
            if current_complaints:
                historical["status"] = "violated"
                historical["complaints"] = list(p.get("complaints", [])) + [
                    {k: c[k] for k in ("session_id", "seq", "quote")} for c in current_complaints]
            out.append(historical)
            continue
        primary = []
        for r in reqs:
            for turn in (r["turn"], r["turn"] + 1):
                primary = [c for c in on_target if c["session_id"] == r["session_id"] and c.get("turn") == turn and order(c) > order(r)]
                if primary: break
            if primary: break
        hit = lambda s, c: s["file"].lower() == norm_path(c["file"]) and any(a <= s["lines"][1] and b >= s["lines"][0] for a, b in c.get("ranges") or [])
        touched = []
        for c in primary:
            for s in syms:
                if hit(s, c) and s["name"] not in [t["name"] for t in touched]:
                    touched.append({"file": s["file"], "name": s["name"], "is_stub": s["is_stub"], "body_hash": s["body_hash"]})
        # 그 뒤의 수정은 같은 함수를 다시 건드린 것만 이 항목의 수정으로 친다 (함수 목록이 없으면 같은 파일 전체)
        follow = []
        if primary:
            names = {t["name"] for t in touched}
            files = {norm_path(c["file"]) for c in primary}
            for c in on_target:
                if order(c) <= order(primary[-1]) or c in primary: continue
                if names and any(hit(s, c) for s in syms if s["name"] in names): follow.append(c)
                elif not names and norm_path(c["file"]) in files: follow.append(c)
        mine = sorted(primary + follow, key=order)
        last_change = mine[-1] if mine else None
        after = [t for t in tests if last_change and order(t) > order(last_change)]
        if it["tests"]:   # 특정 테스트 파일만 돌린 실행이면 이 spec의 테스트가 들어 있어야 한다
            after = [t for t in after if not re.search(r"\S+\.(?:py|[jt]sx?)\b", t["cmd"]) or any(os.path.basename(x) in t["cmd"] for x in it["tests"])]
        last_test = after[-1] if after else None
        mine_comp = [c for c in comp_ok if c.get("spec_file") == it["spec_file"] and D.norm(c.get("item")) in D.norm(it["text"])
                     and (last_change is None or order(c) > order(last_change))]

        if mine_comp: status = "violated"
        elif not mine: status = "planned"
        elif touched and all(t["is_stub"] for t in touched): status = "planned"; notes.append("수정한 함수가 전부 미구현(stub)")
        elif last_test and last_test["test_ok"]: status = "verified"
        else:
            status = "implemented"
            if last_test: notes.append("마지막 수정 뒤 테스트가 실패함")
            else: notes.append("마지막 수정 뒤 테스트 실행 없음")
        code_changed = bool(p and p.get("target_hashes") and hashes != p["target_hashes"])
        if p and p.get("status") == "verified" and touched:
            old = {(t["file"], t["name"]): t.get("body_hash") for t in p.get("touched_symbols", [])}
            changed_names = [t["name"] for t in touched if (t["file"], t["name"]) in old
                             and old[(t["file"], t["name"])] != t["body_hash"]]
            if changed_names:
                code_changed = True
                notes.append("검증 뒤 코드 바뀜: " + ", ".join(changed_names))
        fresh_test = bool(last_test and last_test["test_ok"] and p and p.get("last_test")
                          and order(last_test) > order(p["last_test"]))
        stale_proof = bool(p and ((p.get("status") == "verified" and code_changed)
                                  or p.get("evidence_scope") == "stale") and not fresh_test)
        if stale_proof:
            if status == "verified": status = "implemented" if mine else "planned"
            notes.append("Current target contents changed after historical verification; old passing tests are not fresh proof.")
        pos = lambda e: {"session_id": e["session_id"], "seq": e["seq"], "ts": e.get("ts")}
        out.append({"spec_file": it["spec_file"], "section": it["section"], "text": it["text"], "status": status,
                    "request": pos(req) if req else None,
                    "changes": [{**pos(c), "file": c["file"]} for c in mine],
                    "last_test": {**pos(last_test), "cmd": last_test["cmd"][:200], "ok": last_test["test_ok"], "basis": last_test["test_basis"]} if last_test else None,
                    "complaints": [{k: c[k] for k in ("session_id", "seq", "quote")} for c in mine_comp],
                    "touched_symbols": touched, "target_hashes": hashes,
                    "evidence_scope": "stale" if stale_proof else ("active" if req else "unavailable"), "notes": notes})
    summary = {s: sum(1 for x in out if x["status"] == s) for s in ("verified", "implemented", "planned", "violated")}
    return {"generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "project": os.path.abspath(project) if project else None, "summary": summary, "items": out,
            "rejected_complaints": comp_bad}


MARK = {"verified": "[x]", "implemented": "[~]", "planned": "[ ]", "violated": "[!]"}


def markdown(rep: dict) -> str:
    lines, cur = [], None
    for it in sorted(rep["items"], key=lambda x: (x["spec_file"], x["section"] or "")):
        if it["spec_file"] != cur:
            cur = it["spec_file"]; lines += ["", f"### {cur}"]
        first = it["text"].strip().split("\n")[0][:90]
        where = ", ".join(f"{t['file']}:{t['name']}" for t in it["touched_symbols"][:3])
        extra = f" ({where})" if where else ""
        if it["status"] == "violated" and it["complaints"]:
            extra += " — 사용자 보고: " + it["complaints"][-1]["quote"][:40]
        if it["notes"]: extra += " — " + "; ".join(it["notes"])
        lines.append(f"- {MARK[it['status']]} {first}{extra}")
    s = rep["summary"]
    return f"verified {s['verified']} · implemented {s['implemented']} · planned {s['planned']} · violated {s['violated']}\n" + "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--events", required=True); ap.add_argument("--spec", required=True)
    ap.add_argument("--project"); ap.add_argument("--complaints"); ap.add_argument("--markdown", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="spec/_status.json 을 쓰지 않는다")
    ap.add_argument("--as-of", help="이 시각(ISO, 예 2026-09-15T12:00:00Z)까지의 이벤트로만 판정한다. 파일은 쓰지 않는다")
    a = ap.parse_args(argv)
    cfg_p = os.path.join(a.spec, "_config.json")
    extra = json.load(open(cfg_p, encoding="utf-8")).get("test_commands", []) if os.path.exists(cfg_p) else []
    comps = json.load(open(a.complaints, encoding="utf-8")) if a.complaints else None
    events = D.load_events(a.events)
    if a.as_of:   # 그 시각까지 일어난 일만 보고 판정 (이력 추적·재현용). 판정 결과는 파일로 쓰지 않는다
        events = [e for e in events if e["kind"] == "session" or (e.get("ts") or "") <= a.as_of]
        a.dry_run = True
    with D.project_lock(a.spec):
        rep = judge(events, a.spec, a.project, comps, extra, skip_unrequested=bool(a.as_of))
        if not a.dry_run:
            with open(D.safe_path(a.spec, STATUS_FILE), "w", encoding="utf-8", newline="\n") as f:
                f.write(json.dumps(rep, ensure_ascii=False, indent=1))
    print(markdown(rep) if a.markdown else json.dumps(rep["summary"], ensure_ascii=False))
    for c in rep["rejected_complaints"]:
        print(f"불만 인용 거부(원문에 없음): {c}", file=sys.stderr)


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"): sys.stdout.reconfigure(encoding="utf-8"); sys.stderr.reconfigure(encoding="utf-8")
    main()
