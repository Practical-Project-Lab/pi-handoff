/**
 * The harness report as a diff: the loaded harness against the one applied to this instruction.
 *   "  " kept · "- " excluded, or changed (red) · "+ " the changed form (green) · "@@" one harness
 */

import { type Harness, PI_TOOL, type Rule, type Step } from "../harness/format.ts";
import type { Checked, StepCheck } from "../pipeline/check.ts";
import { added, ctxLine, type DiffLine, header, hunk, lineDiff, removed } from "./diff.ts";

const ruleText = (r: Pick<Rule, "kind" | "rule">) => `${r.kind === "prohibition" ? "금지" : "필수"}: ${r.rule}`;
const stepText = (s: StepCheck) => `S${s.id} ${s.step.core ? "[핵심] " : ""}${s.step.step}`;

function example(s: StepCheck): string {
	const b = s.step.binding;
	const how = b?.command ?? b?.path;
	return b && how ? ` — ${PI_TOOL[b.kind] ?? b.kind}: ${how.replace(/\s+/g, " ").slice(0, 90)}` : "";
}

/** What the applicability check looked at, one line each. */
function summary(checked: Checked): DiffLine[] {
	const programs = [...checked.programs].map(([p, ok]) => `${p} ${ok ? "✓" : "✗"}`);
	const ins = checked.instruction;
	return [
		ctxLine(`적용 검사 · 환경: 프로그램 ${programs.join(", ") || "없음"}`),
		ctxLine(
			`적용 검사 · 지시: ${ins.error ? `검사 실패 (${ins.error.slice(0, 120)}), 제외 없음` : `규칙 ${ins.excludedRules}개, 단계 ${ins.excludedSteps}개 제외, 충돌 ${ins.conflicts}개`}`,
		),
	];
}

/** `label`: what to show after a harness's name (category, origin, uses). */
export function reportDiff(checked: Checked, label: (h: Harness) => string = () => ""): DiffLine[] {
	const out: DiffLine[] = [header("--- 불러온 하네스"), header("+++ 이번 지시에 적용"), ...summary(checked)];
	for (const h of checked.harnesses) {
		out.push(hunk(`[${h.scope === "global" ? "전역" : "작업"}] ${h.name} v${h.version}${label(h)}`));
		for (const s of checked.steps.filter((x) => x.harness === h)) {
			const notes = s.notes.length ? ` (참고: ${s.notes.join(", ")})` : "";
			if (s.exclude) out.push(removed(`${stepText(s)}${example(s)}  ← 제외: ${s.exclude}`));
			else if (s.blockers.length)
				out.push(removed(`${stepText(s)}${example(s)}`), added(`${stepText(s)} ⚠ ${s.blockers.join(", ")} → 대체하지 말고 handoff_ask${notes}`));
			else out.push(ctxLine(`${stepText(s)}${example(s)}${notes}`));
		}
		for (const r of h.rules) {
			const c = checked.rules.find((x) => x.rule === r);
			const id = c ? `R${c.id}` : "R-";
			if (!c) out.push(removed(`${id} ${ruleText(r)}  ← 서버: 비활성`));
			else if (c.exclude) out.push(removed(`${id} ${ruleText(r)}  ← ${c.exclude.startsWith("지시") ? `제외: ${c.exclude.slice(4)}` : c.exclude}${c.conflict ? ` (${c.conflict.reason}, ${c.conflict.by})` : ""}`));
			else if (c.conflict) out.push(ctxLine(`${id} ${ruleText(r)}  ← 지시와 충돌: ${c.conflict.reason} → 규칙 유지 (${c.conflict.by})`));
			else out.push(ctxLine(`${id} ${ruleText(r)}`));
		}
	}
	return out;
}

/** A harness pi just authored: every line is new; what the code dropped from pi's call is shown removed. */
export function authoredDiff(h: Harness, label: string, dropped: string[]): DiffLine[] {
	return [
		header("+++ pi가 작성한 하네스"),
		hunk(`[작업] ${h.name} v${h.version} · ${label}`),
		added(`적용 조건: ${h.trigger}`),
		...h.procedure.map((s, i) => added(`S${i + 1} ${s.core ? "[핵심] " : ""}${s.step}${s.kind ? ` (${s.kind})` : ""}`)),
		...h.rules.map((r) => added(`${r.id} ${ruleText(r)} (적용: ${r.condition})`)),
		...h.done_when.map((d) => added(`완료 조건: ${d}`)),
		...dropped.map((n) => removed(`코드가 뺌: ${n}`)),
	];
}

/** A harness changed during the run: its name, step titles and rules before and after. */
export function changeDiff(before: { name: string; steps: Step[]; rules: Rule[] }, after: { name: string; steps: Step[]; rules: Rule[] }, title: string): DiffLine[] {
	const lines = (x: typeof before) => [`이름: ${x.name}`, ...x.steps.map((s) => `단계: ${s.step}`), ...x.rules.map((r) => `규칙 ${ruleText(r)}`)];
	return [hunk(title), ...lineDiff(lines(before), lines(after))];
}

