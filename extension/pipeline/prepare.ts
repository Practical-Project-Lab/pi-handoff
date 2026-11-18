/**
 * Before pi starts on an instruction: the harnesses for it.
 *
 *   ① rag harness.list .extend( local list )   ② pick task harnesses   ③ fetch them
 *   ②′ none fits: pi authors one (tools/harness.ts); the existing task harnesses are its reference
 *   ④ applicability check: environment, instruction; rules the instruction contradicts are decided here
 */

import type { ExtensionContext } from "@mariozechner/pi-coding-agent";
import { categoryOf, type Harness } from "../harness/format.ts";
import { type Server, localStore, scope } from "../project.ts";
import { HarnessTodo } from "../run/todo.ts";
import type { Applied, Session } from "../session.ts";
import { candidates, fetchHarnesses, type Origin } from "../storage/catalog.ts";
import { ragClient } from "../storage/rag.ts";
import { checkEnvironment, checkInstruction } from "./check.ts";
import { selectTasks } from "./select.ts";

const REFERENCE_MAX = 20; // existing task harnesses shown to pi when it authors one (harness.get takes 20)

export async function prepare(s: Session, ctx: ExtensionContext, instruction: string, server: Server): Promise<Applied> {
	const dev = s.dev;
	let t = Date.now();
	const ms = () => `${Date.now() - t}ms${((t = Date.now()), "")}`;
	const rag = ragClient(server.url);
	const local = localStore(server.project);

	const { list, ragError } = await candidates(rag, local, scope(), ctx.signal);
	if (ragError) s.print(ctx, [`rag 서버 목록을 받지 못해 로컬 하네스만 씁니다: ${ragError}`], "warning");
	const count = (o: Origin, sc?: string) => list.filter((c) => c.origin === o && (!sc || c.scope === sc)).length;
	dev?.stage(`① 목록: rag ${count("rag")}개 (전역 ${count("rag", "global")})${ragError ? " ✗ 오류" : ""} + 로컬 ${count("local")}개 → ${list.length}개 · ${ms()}`);

	const tasks = list.filter((c) => c.scope === "task");
	const picked = await selectTasks(ctx, instruction, tasks);
	const names = picked.ids.map((id) => {
		const c = tasks.find((x) => x.id === id);
		return `${c?.name ?? id} [${c ? categoryOf(c) : "?"} · ${c?.origin}]`;
	});
	dev?.stage(`② 선택 (${ctx.model?.id ?? "?"}): ${names.join(", ") || "없음"} — ${picked.reason.slice(0, 120)} · ${ms()}`);

	const chosen = [...list.filter((c) => c.scope === "global"), ...picked.ids.flatMap((id) => tasks.find((c) => c.id === id) ?? [])];
	const got = await fetchHarnesses(chosen, rag, local, ctx.signal);
	if (got.ragError) s.print(ctx, [`rag 서버에서 하네스를 받지 못했습니다: ${got.ragError}`], "warning");
	const origin = new Map<Harness, Origin | "new">(got.harnesses.map((x) => [x.harness, x.origin]));
	const harnesses = got.harnesses.map((x) => x.harness);
	const described = harnesses.map((h) => `${h.name} v${h.version} [${origin.get(h)}] (단계 ${h.procedure.length}, 규칙 ${h.rules.filter((r) => r.active !== false).length}/${h.rules.length})`);
	dev?.stage(`③ 하네스: ${described.join(", ") || "없음"}${got.missing.length ? ` / 서버에서 지워짐: ${got.missing.join(", ")}` : ""} · ${ms()}`);

	const awaiting = !harnesses.some((h) => h.scope === "task");
	const reference = awaiting ? (await fetchHarnesses(tasks.slice(0, REFERENCE_MAX), rag, local, ctx.signal)).harnesses.map((x) => x.harness) : [];
	if (awaiting) dev?.stage(`②′ 맞는 하네스 없음 → pi가 handoff_harness로 작성 (참고 하네스 ${reference.length}개, 카테고리 ${new Set(reference.map(categoryOf)).size}개)`);

	const checked = await checkEnvironment(harnesses, ctx.cwd, (programs) => s.missingPrograms(programs, ctx.cwd));
	const programs = [...checked.programs].map(([p, ok]) => `${p}${ok ? " ✓" : " ✗"}`).join(", ") || "없음";
	const blocked = checked.steps.filter((x) => x.blockers.length).map((x) => `S${x.id} ${x.step.step}`).join(", ") || "없음";
	dev?.stage(`④ 적용 검사 · 환경: 프로그램 ${programs} / 기록대로 못 하는 단계 ${blocked} · ${ms()}`);

	await checkInstruction(ctx, instruction, checked);
	for (const r of checked.rules.filter((x) => x.conflict)) {
		// the instruction contradicts the rule in the rule's own situation: UI → the user picks (closing keeps the rule);
		// no UI → the latest instruction wins
		const c = r.conflict!;
		const RULE = "규칙을 따른다";
		const choice = ctx.hasUI
			? await ctx.ui.select(`handoff: 규칙과 이번 지시가 충돌합니다 — R${r.id} ${r.rule.rule} (${c.reason})`, ["이번 지시를 따른다", RULE])
			: undefined;
		c.winner = !ctx.hasUI ? "instruction" : choice && choice !== RULE ? "instruction" : "rule";
		c.by = !ctx.hasUI ? "UI 없음: 최신 지시 우선" : choice ? "사용자 선택" : "선택 안 함: 규칙 유지";
		if (c.winner === "instruction") r.exclude = "충돌: 이번 지시를 따름";
	}
	const ins = checked.instruction;
	dev?.stage(`④ 적용 검사 · 지시 (${ctx.model?.id ?? "?"}): ${ins.error ? `실패 ${ins.error.slice(0, 80)}` : `규칙 ${ins.excludedRules}개, 단계 ${ins.excludedSteps}개 제외, 충돌 ${ins.conflicts}개`} · ${ms()}`);

	return {
		instruction,
		server,
		checked,
		todo: new HarnessTodo(checked.steps),
		origin,
		rules: new Map(harnesses.map((h) => [h.id, h.rules.filter((r) => r.active !== false)])),
		titles: new Map(),
		candidates: list,
		reference,
		awaiting,
		finalized: false,
		rag,
		local,
	};
}
