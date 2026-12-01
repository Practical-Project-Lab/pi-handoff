/**
 * After a run: what happens to each task harness it used.
 *
 *   details  every run's details (what each step did) go to the project's run records (storage/harnesses.ts)
 *   kept     step titles and rules unchanged: stays as classified (a harness pi authored is saved in its category)
 *   changed  titles or rules changed during the run: classify again, looking at the episodes and details of the
 *            category's harnesses (pi's model, one call):
 *              update        a lasting change of an existing harness → its next version (same id, local store)
 *              variant       only for this kind of situation → one more harness in the same category
 *              new_category  not this category's work → a harness in a new category
 * Every local harness used counts one use (storage/catalog.ts recordUse: published at PUBLISH_AFTER).
 */

import { derive } from "../harness/author.ts";
import { categoryOf, type Harness, type Rule, type Step, structureKey } from "../harness/format.ts";
import { recordUse, type UseOutcome } from "../storage/catalog.ts";
import type { LocalStore } from "../storage/local.ts";
import type { RagClient, RunRecord, RunStep } from "../storage/rag.ts";

export interface Used {
	harness: Harness; // as it was applied
	origin: "rag" | "local" | "new";
	name?: string; // as the run left them (handoff_harness revise); default: the harness's
	trigger?: string;
	steps: Step[];
	rules: Rule[];
	run: RunStep[];
}

export interface Decision {
	decision: "update" | "variant" | "new_category";
	target?: string;
	category?: string;
	name?: string;
	trigger?: string;
	reason: string;
}

export interface HarnessShape {
	name: string;
	steps: Step[];
	rules: Rule[];
}

export interface Outcome {
	saved?: Harness;
	action: "kept" | "saved" | "update" | "variant" | "new_category";
	lines: string[]; // mechanical report
	change?: { before: HarnessShape; after: HarnessShape; title: string }; // a harness changed during the run
	use?: UseOutcome;
}

/** The harness's title (name + step titles in order) or rules changed during the run. */
export function isModified(u: Used): boolean {
	const active = u.harness.rules.filter((r) => r.active !== false);
	const renamed = (u.name ?? u.harness.name).trim() !== u.harness.name.trim();
	return renamed || structureKey(u.harness.procedure, active) !== structureKey(u.steps, u.rules);
}

const titles = (steps: Step[]) => steps.map((s) => s.step).join(" → ") || "(없음)";
const ruleList = (rules: Rule[]) => rules.map((r) => `${r.kind === "prohibition" ? "금지" : "필수"} ${r.rule}${r.condition ? ` (${r.condition})` : ""}`).join(" / ") || "(없음)";

export const DECIDE_PROMPT = `이번 작업에서 쓴 하네스의 단계 제목이나 규칙이 작업 중에 바뀌었다. 바뀐 하네스를 어떻게 남길지 정한다. 단계에서 이번에 실제로 한 일(고친 파일, 명령 등)은 하네스가 아니라 디테일이다. 단계 제목과 규칙만 본다.
- update: 이 카테고리의 기존 하네스(target)에 앞으로도 계속 적용될 영구적인 변경이다. 그 하네스의 과거 에피소드·실행 기록에서도 같은 단계·규칙이 필요했거나, 사용자가 앞으로도 그렇게 하라고 했을 때.
- variant: 이번 작업과 같은 상황에서만 필요한 변경이다. 같은 카테고리에 하네스를 하나 더 둔다. name과 trigger에 어떤 상황용인지 쓴다.
- new_category: 이 카테고리의 작업이 아니다. category에 새 카테고리 이름, name, trigger를 쓴다.
JSON만 출력: {"decision": "update|variant|new_category", "target": "<update일 때 하네스 id>", "category": "...", "name": "...", "trigger": "...", "reason": "한 문장"}`;

/** What the model sees to decide: the change, and the category's harnesses with their episodes and details. */
export async function decisionText(u: Used, siblings: Harness[], instruction: string, rag: RagClient | undefined, signal?: AbortSignal): Promise<string> {
	const lines = [
		`카테고리: ${categoryOf(u.harness)}`,
		`사용자 지시: ${instruction}`,
		`쓴 하네스 ${u.harness.name} (${u.harness.id})${u.name && u.name !== u.harness.name ? ` → 바뀐 이름 ${u.name}` : ""}`,
		`  원래 단계: ${titles(u.harness.procedure)}`,
		`  원래 규칙: ${ruleList(u.harness.rules.filter((r) => r.active !== false))}`,
		`  바뀐 단계: ${titles(u.steps)}`,
		`  바뀐 규칙: ${ruleList(u.rules)}`,
		"",
		"이 카테고리의 하네스:",
	];
	for (const h of siblings) {
		lines.push(`- ${h.name} (${h.id}) — ${h.trigger.slice(0, 160)}`, `  단계: ${titles(h.procedure)}`, `  규칙: ${ruleList(h.rules.filter((r) => r.active !== false))}`);
		for (const id of h.evidence.slice(0, 3)) {
			const ep = rag ? await rag.episode(id, signal).catch(() => undefined) : undefined;
			if (ep) lines.push(`  에피소드 ${id}: ${ep.request.replace(/\s+/g, " ").slice(0, 200)}`);
		}
		const runs = rag ? await rag.runs(h.id, 3, signal).catch(() => []) : [];
		for (const r of runs)
			lines.push(`  실행 ${r.at.slice(0, 10)}: ${r.instruction.replace(/\s+/g, " ").slice(0, 160)} | ${r.steps.filter((s) => s.status === "done").map((s) => s.title).join(" → ")}`);
	}
	if (!siblings.length) lines.push("(없음)");
	return lines.join("\n");
}

export async function finalize(
	u: Used,
	deps: {
		instruction: string;
		project: string;
		workdir: string;
		now: Date;
		rag: RagClient | undefined;
		local: LocalStore;
		siblings: Harness[]; // the category's other harnesses, full
		categories: string[]; // every category known now
		decide: (text: string) => Promise<Decision>;
		signal?: AbortSignal;
	},
): Promise<Outcome> {
	const lines: string[] = [];
	const modified = isModified(u);
	const run: RunRecord = {
		harness_id: u.harness.id,
		harness_version: u.harness.version,
		category: categoryOf(u.harness),
		instruction: deps.instruction,
		at: deps.now.toISOString(),
		project: { path: deps.workdir },
		modified,
		steps: u.run,
	};
	try {
		if (!deps.rag) throw new Error("프로젝트 연결 없음");
		await deps.rag.recordRun(run, deps.signal);
		lines.push(`디테일 저장: ${u.harness.name} (단계 ${u.run.length}개) → 프로젝트 실행 기록`);
	} catch (e) {
		lines.push(`디테일을 프로젝트 실행 기록에 저장하지 못함: ${(e as Error).message}`);
	}

	let saved: Harness | undefined;
	let change: Outcome["change"];
	let action: Outcome["action"];
	if (!modified) {
		action = u.origin === "new" ? "saved" : "kept";
		if (u.origin === "new") {
			deps.local.save(u.harness);
			saved = u.harness;
		}
		lines.push(`${u.harness.name}: 단계·규칙 그대로 → ${u.origin === "new" ? `카테고리 "${categoryOf(u.harness)}"에 새로 저장` : "분류 유지"}`);
	} else {
		const text = await decisionText(u, deps.siblings, deps.instruction, deps.rag, deps.signal);
		let d: Decision;
		try {
			d = await deps.decide(text);
		} catch (e) {
			d = { decision: "variant", reason: `재분류 실패(${(e as Error).message}): 기존 하네스는 두고 같은 카테고리에 하나 더 둔다` };
		}
		const target = d.decision === "update" ? (deps.siblings.find((h) => h.id === d.target) ?? (d.target === u.harness.id || !d.target ? u.harness : undefined)) : undefined;
		const fresh = d.category?.trim();
		if (d.decision === "update" && target) {
			action = "update";
			saved =
				target.id === u.harness.id && u.origin === "new"
					? { ...u.harness, name: u.name ?? u.harness.name, trigger: u.trigger ?? u.harness.trigger, procedure: u.steps, rules: u.rules } // authored this run: its first version is the changed one
					: derive(target, { as: "update", name: u.name, trigger: u.trigger, steps: u.steps, rules: u.rules, now: deps.now, project: deps.project });
		} else if (d.decision === "new_category" && fresh && !deps.categories.includes(fresh)) {
			action = "new_category";
			saved = derive(u.harness, { as: "new", category: fresh, name: d.name ?? u.name, trigger: d.trigger ?? u.trigger, steps: u.steps, rules: u.rules, now: deps.now, project: deps.project });
		} else {
			action = "variant";
			saved = derive(u.harness, { as: "new", category: categoryOf(u.harness), name: d.name ?? u.name, trigger: d.trigger ?? u.trigger, steps: u.steps, rules: u.rules, now: deps.now, project: deps.project });
		}
		deps.local.save(saved);
		const what = { update: `${saved.name} v${saved.version}로 갱신`, variant: `같은 카테고리 "${categoryOf(saved)}"에 ${saved.name} 추가`, new_category: `새 카테고리 "${categoryOf(saved)}"에 ${saved.name}` }[action];
		const asked = d.decision !== action ? ` (판단 ${d.decision}${d.target ? ` ${d.target}` : ""}${d.category ? ` "${d.category}"` : ""}를 쓸 수 없어 ${action})` : "";
		lines.push(`${u.harness.name}: 단계·규칙이 바뀜 → ${what}${asked} — ${d.reason}`);
		change = {
			before: { name: u.harness.name, steps: u.harness.procedure, rules: u.harness.rules.filter((r) => r.active !== false) },
			after: { name: saved.name, steps: saved.procedure, rules: saved.rules },
			title: `${saved.name} v${saved.version} · ${what}`,
		};
	}

	const counted = saved ?? (u.origin === "local" ? u.harness : undefined);
	const use = counted ? await recordUse(deps.local, deps.rag, counted.id, deps.now, deps.signal) : undefined;
	if (use) lines.push(`로컬 하네스 ${counted?.name}: 사용 ${use.uses}회${use.published ? " → 프로젝트에 올림" : use.publishError ? ` → 올리지 못함: ${use.publishError}` : ""}`);
	return { saved, action, lines, change, use };
}

export function readDecision(answer: Record<string, unknown>): Decision {
	const decision = answer.decision === "update" || answer.decision === "new_category" ? answer.decision : "variant";
	const str = (v: unknown) => (typeof v === "string" && v.trim() ? v.trim() : undefined);
	return { decision, target: str(answer.target), category: str(answer.category), name: str(answer.name), trigger: str(answer.trigger), reason: str(answer.reason) ?? "" };
}
