/** The printed harness report: the loaded harness, what the applicability check found, the modified harness. */

import { PI_TOOL, type Rule } from "../harness/format.ts";
import type { Checked, StepCheck } from "../pipeline/check.ts";
import type { Harness } from "../harness/format.ts";

const ruleText = (r: Rule) => `${r.kind === "prohibition" ? "금지" : "필수"}: ${r.rule}`;
const stepText = (s: StepCheck) => `S${s.id} ${s.step.core ? "[핵심] " : ""}${s.step.step}`;

function example(s: StepCheck): string {
	const b = s.step.binding;
	const how = b?.command ?? b?.path;
	return b && how ? ` — ${PI_TOOL[b.kind] ?? b.kind}: ${how.replace(/\s+/g, " ").slice(0, 90)}` : "";
}

/** `label`: what to show after a harness's name (category, origin, uses). */
export function report(checked: Checked, label: (h: Harness) => string = () => ""): string[] {
	const out = ["── 불러온 하네스"];
	for (const h of checked.harnesses) {
		out.push(`[${h.scope === "global" ? "전역" : "작업"}] ${h.name} v${h.version}${label(h)}`);
		for (const s of checked.steps.filter((x) => x.harness === h)) out.push(`  ${stepText(s)}${example(s)}`);
		for (const r of h.rules) {
			const c = checked.rules.find((x) => x.rule === r);
			out.push(`  ${c ? `R${c.id}` : "  "} ${ruleText(r)}${c ? "" : " (서버: 비활성)"}`);
		}
	}

	out.push("── 적용 검사");
	const programs = [...checked.programs].map(([p, ok]) => `${p} ${ok ? "✓" : "✗"}`);
	out.push(`  환경: 프로그램 ${programs.join(", ") || "없음"}`);
	for (const s of checked.steps) {
		if (s.blockers.length) out.push(`  ${stepText(s)}: ${s.blockers.join(", ")} → ${s.step.core ? "핵심 단계라 남기고 대체하지 않음 (handoff_ask)" : "제외"}`);
		for (const n of s.notes) out.push(`  ${stepText(s)}: ${n} (참고)`);
	}
	const ins = checked.instruction;
	out.push(
		`  지시: ${ins.error ? `검사 실패 (${ins.error.slice(0, 120)}), 제외 없음` : `규칙 ${ins.excludedRules}개, 단계 ${ins.excludedSteps}개 제외, 충돌 ${ins.conflicts}개`}`,
	);
	for (const r of checked.rules.filter((x) => x.exclude?.startsWith("지시"))) out.push(`  R${r.id} ${ruleText(r.rule)} → 제외: ${r.exclude?.slice(4)}`);
	for (const s of checked.steps.filter((x) => x.exclude?.startsWith("지시"))) out.push(`  ${stepText(s)} → 제외: ${s.exclude?.slice(4)}`);
	for (const r of checked.rules.filter((x) => x.conflict)) {
		const c = r.conflict;
		const decided = c?.winner ? ` → ${c.winner === "rule" ? "규칙을 따름" : "이번 지시를 따름"} (${c.by})` : "";
		out.push(`  R${r.id} ${ruleText(r.rule)} ↔ 지시 충돌: ${c?.reason}${decided}`);
	}

	out.push("── 수정된 하네스 (이번 지시에 적용)");
	for (const h of checked.harnesses) {
		out.push(`[${h.scope === "global" ? "전역" : "작업"}] ${h.name} v${h.version}`);
		for (const s of checked.steps.filter((x) => x.harness === h && !x.exclude))
			out.push(`  ${stepText(s)}${s.blockers.length ? ` ⚠ ${s.blockers.join(", ")}` : ""}`);
		for (const r of checked.rules.filter((x) => x.harness === h && !x.exclude)) out.push(`  R${r.id} ${ruleText(r.rule)}`);
	}
	return out;
}
