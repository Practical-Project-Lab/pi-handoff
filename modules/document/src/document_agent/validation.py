"""Mechanical Markdown/citation checks, never general semantic fact verification."""
from __future__ import annotations

import re

from .models import Packet
from .prompts import HEADINGS, OPTIONAL_HEADINGS
from .safety import sha


_PROCESS_NOTE = re.compile(
    r"\b(?:HISTORY_NOT_REQUESTED|GIT_HISTORY_UNAVAILABLE|SOURCE_NOT_PROVIDED|not_run|test_execution)\b"
    r"|(?:이번 (?:작업|문서 작성)에서|현재)\s*테스트(?:는|를)?\s*(?:실행하지 않았|실행되지 않았|미실행)"
    r"|(?:이력|조회).{0,24}(?:조회하지 않았|요청되지 않았|사용할 수 없)"
    r"|(?:제공된|주어진|수집된) (?:자료|소스|기록|정보)(?:에|에서)\s*(?:없|확인(?:할 수 없|되지 않))"
    r"|(?:자료|정보)(?:가|는|를)\s*제공되지 않"
    r"|(?:이 문서(?:의)? 범위에서|이 문서로) 보장되지 않"
    r"|이 문서는 (?:해당|이) 내용을 설명하지 않"
)


def prose_lines(text: str) -> list[tuple[int, str]]:
    result, fence = [], None
    for number, line in enumerate(text.splitlines(), 1):
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker:
            token = marker[1]
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence is None:
            result.append((number, line))
    return result


def omit_process_notes(text: str) -> str:
    """Keep the model's grounded prose and leave collection diagnostics in metadata."""
    prose = {number for number, _ in prose_lines(text)}
    output = []
    for number, line in enumerate(text.splitlines(keepends=True), 1):
        if number not in prose or line.lstrip().startswith(("#", "|")) or not _PROCESS_NOTE.search(line):
            output.append(line)
            continue
        body = line.rstrip("\r\n")
        ending = line[len(body):]
        prefix = re.match(r"\s*(?:[-*+] |\d+[.)] )?", body)[0]
        sentences = re.split(r"(?<=[.!?])\s+", body[len(prefix):])
        kept = [sentence for sentence in sentences if not _PROCESS_NOTE.search(sentence)]
        if kept:
            output.append(prefix + " ".join(kept) + ending)
    return "".join(output)


def inspect_markdown(text: str, packet: Packet, view: dict) -> dict:
    lines = prose_lines(text)
    body = "\n".join(line for _, line in lines)
    issues, reviews, citations = [], [], []
    h1 = re.findall(r"^# (.+?)\s*$", body, re.M)
    h2 = re.findall(r"^## (.+?)\s*$", body, re.M)
    if len(h1) != 1 or not body.lstrip().startswith("# "):
        issues.append({"code": "H1_INVALID"})
    if [h for h in h2 if h in HEADINGS] != HEADINGS:
        issues.append({"code": "REQUIRED_HEADINGS_INVALID"})
    if len(h2) != len(set(h2)) or any(h not in HEADINGS + OPTIONAL_HEADINGS for h in h2):
        issues.append({"code": "UNEXPECTED_OR_DUPLICATE_HEADINGS"})
    words = len(text.split())
    if words > 900:
        reviews.append({"code": "WORD_TARGET", "actual": words, "maximum": 900})
    sources = {s.source_id: s for s in packet.sources}
    available = {s["path"]: sources[s["source_id"]] for s in view["SOURCE"]}
    used = set()
    # Backticks permit Unicode and spaces without guessing a basename's full path.
    tick_pattern = r"`([^`\n]+):L(\d+)(?:-L?(\d+))?`"
    bare_pattern = r"(?<![\w/`])([\w./-]+):L(\d+)(?:-L?(\d+))?(?![\w/-])"
    core_sections = set(HEADINGS[:3])
    populated = set()
    seen_prose = {}
    section = None
    for number, line in lines:
        if line.startswith("## "):
            section = line[3:].strip()
        spans = []
        matches = list(re.finditer(tick_pattern, line))
        spans.extend((m.start(), m.end()) for m in matches)
        matches += [m for m in re.finditer(bare_pattern, line) if not any(lo <= m.start() < hi for lo, hi in spans)]
        if section and not line.lstrip().startswith("#"):
            prose = line
            for match in sorted(matches, key=lambda m: m.start(), reverse=True):
                prose = prose[:match.start()] + prose[match.end():]
            prose = re.sub(r"^\s*(?:[-*+] |\d+[.)] )", "", prose)
            prose = " ".join(re.sub(r"\(\s*\)", "", prose).split())
            if re.search(r"\w", prose):
                populated.add(section)
            if len(prose.split()) >= 6 and not prose.startswith(("|", ">")):
                first_section, first_line = seen_prose.setdefault(prose, (section, number))
                if first_section != section:
                    reviews.append({"code": "REPEATED_PROSE_REVIEW", "document_line": number,
                                    "first_document_line": first_line})
        for match in matches:
            key, lo = match[1], int(match[2])
            hi = int(match[3]) if match[3] else lo
            cite = {"citation": match[0], "document_line": number, "path": key, "line_start": lo, "line_end": hi}
            source = available.get(key)
            if source is None:
                issues.append({"code": "CITATION_SOURCE_UNAVAILABLE", **cite})
                cite["state"] = "unavailable"
            elif not 1 <= lo <= hi <= len(source.content.splitlines()):
                issues.append({"code": "CITATION_LINES_INVALID", **cite})
                cite["state"] = "invalid_lines"
            else:
                used.add(source.source_id)
                cite.update(state="locator_resolved_only", source_id=source.source_id,
                            temporal_status=source.temporal_status,
                            quote="\n".join(source.content.splitlines()[lo - 1:hi]), native_locator=source.locator)
            citations.append(cite)
        if re.search(r"테스트|\btests?\b", line, re.I) and re.search(r"통과|성공|\bpassed\b|\bsuccess\b", line, re.I):
            # This finds review candidates, including negative/historical wording.
            reviews.append({"code": "TEST_OUTCOME_REVIEW", "document_line": number,
                            "reason": "현재 성공·과거 기록·부정 표현의 의미를 사람이 구분해야 함"})
        if line.strip() and not line.lstrip().startswith(("#", "|", ">")) and not matches:
            reviews.append({"code": "UNCITED_PROSE_REVIEW", "document_line": number})
    empty_sections = [h for h in h2 if h in core_sections and h not in populated]
    if empty_sections:
        issues.append({"code": "EMPTY_CORE_SECTIONS", "headings": empty_sections})
    if not citations:
        issues.append({"code": "NO_CITATIONS"})
    required_code = {s.source_id for s in packet.sources if s.source_type == "code"}
    if not used & required_code:
        issues.append({"code": "TARGET_CODE_NOT_CITED"})
    omitted = sorted(required_code - used)
    if omitted:
        reviews.append({"code": "TARGET_FILES_NOT_CITED", "source_ids": omitted})
    for source in packet.sources:
        if sha(source.content) != source.locator["content_hash"]:
            issues.append({"code": "PACKET_CONTENT_CHANGED", "source_id": source.source_id})
    return {"mechanical_passed": not issues, "issues": issues, "review_required": True,
            "review_reasons": reviews, "citations": citations, "used_source_ids": sorted(used),
            "word_count": words, "word_count_method": "markdown_whitespace_tokens_not_Korean_morphology",
            "semantic_validation": {"status": "not_performed"}, "major_claim_citation_coverage": "not_verified",
            "citation_relevance": "not_verified", "current_tests_passed": None}
