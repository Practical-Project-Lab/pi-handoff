"""팀 공용 DB(과거 결정) 조회 — skill 코드가 DB 응답 구조에 직접 기대지 않도록 감싸는 **함수 하나**.

history.ask 응답 모양이 v0.1 → v0.2에서 이미 바뀌었으므로(인계 문서), skill의 다른 코드는 이 파일의
`past_decisions()` 반환 형식만 본다. DB 쪽이 바뀌면 여기만 고친다.

반환 항목 (공통 형식):
  {"id", "text", "decided_at", "status", "reason", "reason_missing", "history": [{"id","text","status","decided_at"}],
   "verified", "cite": {"session_id","seq"}, "source"}
  - reason: 구조화된 이유가 있을 때만 문자열. 없으면 None + reason_missing=True  (§4 왜에 넣을지 판단용)
  - history: 대체 이력(오래된 것 → 현재). id는 현재 결정

백엔드:
  none     (기본) 아무것도 돌려주지 않는다. DB가 없어도 skill은 돈다
  agentmem agentmem 서버의 MCP `memory_ask` (mcp도 같은 뜻). 검색한 후보를 서버 모델이 판정·검증하고, 확실한 결정이
           없으면 빈 목록(not_found)을 돌려준다. 관련 없는 질문에 결정을 붙이지 않는다. 서버에 LLM이 켜져 있어야 한다
  sqlite   결정 DB(SQLite)를 읽기 전용으로 직접 읽는 키워드 검색. 판정이 없어 항상 후보를 돌려주므로 결과는
           "검증 안 된 후보"(unverified=True)다. DB 구조에 직접 기대므로 agentmem DB가 바뀌면 깨질 수 있다

설정: 환경 변수 SPEC_DB_BACKEND=none|agentmem|sqlite, SPEC_DB_URL=<agentmem MCP 주소, 예: http://127.0.0.1:8765/mcp>,
      SPEC_DB_PATH=<sqlite 파일>, SPEC_DB_SCOPE=<프로젝트 이름(agentmem memory_status.projects; 여러 프로젝트면 필수)>
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
from urllib.request import ProxyHandler, Request, build_opener

PROTOCOL_VERSION = "2026-07-28"   # agentmem MCP (stateless HTTP)


def past_decisions(question: str, files: list[str] | None = None, k: int = 5, backend: str | None = None,
                   db_path: str | None = None, scope: str | None = None) -> list[dict]:
    backend = backend or os.environ.get("SPEC_DB_BACKEND", "none")
    if backend == "none": return []
    if backend == "sqlite":
        return _sqlite(question, files or [], k, db_path or os.environ.get("SPEC_DB_PATH"), scope or os.environ.get("SPEC_DB_SCOPE"))
    if backend in ("agentmem", "mcp"):
        return _agentmem(question, files or [], k, db_path or os.environ.get("SPEC_DB_URL"), scope or os.environ.get("SPEC_DB_SCOPE"))
    raise ValueError(f"알 수 없는 DB 백엔드: {backend}")


# ---------------------------------------------------------------- agentmem (MCP memory_ask)
class HistoryError(RuntimeError):
    """agentmem 연결·응답 실패. 호출하는 쪽은 과거 결정 없이 계속한다"""


def _mcp_call(url: str, name: str, arguments: dict, timeout: float = 90) -> dict:
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
        "_meta": {"io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION}, "name": name, "arguments": arguments}}
    req = Request(url, data=json.dumps(body).encode("utf-8"), method="POST",
                  headers={"Content-Type": "application/json", "Accept": "application/json"})
    try:
        with build_opener(ProxyHandler({})).open(req, timeout=timeout) as r:
            msg = json.loads(r.read(4_000_000).decode("utf-8"))
    except Exception as e:
        raise HistoryError(f"agentmem 연결 실패: {type(e).__name__}") from None
    if not isinstance(msg, dict) or "error" in msg or not isinstance(msg.get("result"), dict):
        raise HistoryError("agentmem 응답 오류: " + str((msg or {}).get("error", {}).get("message", "형식"))[:200])
    res = msg["result"]; data = res.get("structuredContent")
    if data is None:
        texts = [b.get("text") for b in res.get("content", []) if isinstance(b, dict) and b.get("type") == "text"]
        data = json.loads(texts[0]) if len(texts) == 1 else None
    if not isinstance(data, dict): raise HistoryError("agentmem 응답 형식 오류")
    if res.get("isError") or data.get("error"):
        raise HistoryError("agentmem 도구 오류: " + str(data.get("error", {}).get("message", ""))[:200])
    return data


def _agentmem(question: str, files: list[str], k: int, url: str | None, scope: str | None) -> list[dict]:
    if not url: raise HistoryError("SPEC_DB_URL(agentmem MCP 주소)이 없습니다")
    args = {"question": question}
    if files: args["purpose"] = "작업 파일: " + ", ".join(files[:10])
    if scope: args["scope"] = scope
    data = _mcp_call(url, "memory_ask", args)
    if data.get("status") not in ("found", "multiple"): return []      # not_found / partial_only: 답이 아님
    out = []
    for d in ([data.get("answer")] + list(data.get("alternatives") or []))[:k]:
        if not isinstance(d, dict) or not d.get("id"): continue
        why, ev = d.get("why") or {}, d.get("evidence") or {}
        reason = (why.get("reason") or "").strip() or None
        out.append({"id": d["id"], "text": d.get("text", ""), "decided_at": d.get("decided_at"), "status": d.get("status") or "active",
                    "reason": reason, "reason_missing": reason is None,
                    "history": [{"id": c.get("id"), "text": c.get("text"), "status": "superseded" if i < len(d.get("chain") or []) - 1 else (d.get("status") or "active"),
                                 "decided_at": c.get("decided_at")} for i, c in enumerate(d.get("chain") or [])],
                    "verified": bool(ev.get("quote")), "unverified": False,
                    "cite": {"session_id": ev.get("session_id"), "seq": ev.get("msg_seq"), "episode_id": ev.get("episode_id")},
                    "conflicts": d.get("conflicts") or [], "source": "agentmem"})
    return out


# ---------------------------------------------------------------- sqlite (DB 프로토타입 직접 읽기)
def _terms(q: str) -> list[str]:
    """rag_db query.py 와 같은 규칙: 영문 식별자 3자 이상, 한글 2자 이상(3자 넘으면 trigram 조각도)."""
    out = []
    for t in re.findall(r"[0-9A-Za-z_.\-/]{3,}|[가-힣]{2,}", q):
        if re.match(r"[가-힣]", t):
            if len(t) >= 3: out.append(t)
            if len(t) > 3: out += [t[i:i + 3] for i in range(len(t) - 2)]
        else: out.append(t)
    return list(dict.fromkeys(out))


def _chain(con, did: str) -> list[str]:
    path = [did]
    while len(path) <= 6:
        r = con.execute("SELECT status, superseded_by FROM decisions WHERE decision_id=?", (path[-1],)).fetchone()
        if not r or r[0] != "superseded" or not r[1] or r[1] in path: break
        path.append(r[1])
    return path


def _history(con, cur: str) -> list[str]:
    """cur 를 대체 체인의 끝으로 하는 이전 결정들 (오래된 것 → cur)."""
    back, x = [cur], cur
    while len(back) <= 6:
        r = con.execute("SELECT decision_id FROM decisions WHERE superseded_by=? AND status='superseded'", (x,)).fetchone()
        if not r or r[0] in back: break
        back.append(r[0]); x = r[0]
    return list(reversed(back))


PARTICLES = ("에서", "으로", "에게", "이는", "이다", "하는", "이", "가", "을", "를", "은", "는", "에", "의", "로", "도", "만", "와", "과")
STOP = {"문제", "고치기", "고치", "하기", "어떻게", "관련", "이것", "그것", "있는", "없는", "때"}


def _keywords(q: str) -> list[str]:
    """한글 2자 이상 단어(조사를 뗀 형태 포함)와 영문 식별자 3자 이상. 파일 이름은 확장자를 뗀다.
    FTS5 trigram 은 2자 단어(충돌·판정)를 못 찾으므로 trigram 대신 부분 문자열 포함으로 센다."""
    out = []
    for t in re.findall(r"[A-Za-z_][\w]{2,}|[가-힣]{2,}", re.sub(r"\.(py|js|ts|tsx|jsx|cs|java|md)\b", "", q)):
        if re.match(r"[가-힣]", t):
            for p in PARTICLES:
                if t.endswith(p) and len(t) - len(p) >= 2: t = t[: -len(p)]; break
        if t not in STOP: out.append(t)
    return list(dict.fromkeys(out))


def _sqlite(question: str, files: list[str], k: int, path: str | None, scope: str | None) -> list[dict]:
    if not path or not os.path.exists(path): raise FileNotFoundError(f"SQLite DB가 없습니다: {path}")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    q = question + " " + " ".join(os.path.basename(f) for f in files)       # 파일 이름도 검색어로 (결정↔파일 연결이 DB에 없음)
    kws = _keywords(q)
    if not kws: return []
    where = " OR ".join("(decision LIKE ? OR IFNULL(quote,'') LIKE ?)" for _ in kws)
    args = [x for kw in kws for x in (f"%{kw}%", f"%{kw}%")]
    sql = f"SELECT decision_id, decision, IFNULL(quote,''), decided_at FROM decisions WHERE ({where})" + (" AND scope=?" if scope else "")
    cands = con.execute(sql, args + ([scope] if scope else [])).fetchall()
    # 점수 = 맞은 검색어 길이의 합 (긴 식별자·여러 단어가 맞을수록 위). 같으면 최근 결정 먼저
    scored = sorted(((sum(len(kw) for kw in kws if kw.lower() in (dec + " " + qt).lower()), at or "", did) for did, dec, qt, at in cands), reverse=True)
    rows = [(did,) for _, _, did in scored]
    out, seen = [], set()
    for (did,) in rows:
        cur = _chain(con, did)[-1]
        if cur in seen: continue
        seen.add(cur)
        d = con.execute("SELECT decision_id, decision, decided_at, status, reason, quote_verified, session_id, msg_seq FROM decisions WHERE decision_id=?", (cur,)).fetchone()
        hist = []
        for h in _history(con, cur):
            r = con.execute("SELECT decision_id, decision, status, decided_at FROM decisions WHERE decision_id=?", (h,)).fetchone()
            if r: hist.append({"id": r[0], "text": r[1], "status": r[2], "decided_at": r[3]})
        reason = (d[4] or "").strip() or None
        out.append({"id": d[0], "text": d[1], "decided_at": d[2], "status": d[3], "reason": reason, "reason_missing": reason is None,
                    "history": hist, "verified": bool(d[5]), "unverified": True, "cite": {"session_id": d[6], "seq": d[7]}, "source": "sqlite"})
        if len(out) >= k: break
    con.close()
    return out
