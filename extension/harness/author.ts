/**
 * Harness authoring by pi itself, like omp's todo: when no harness fits the instruction, pi's first tool call is
 * `handoff_harness create` with a harness for the instruction (step titles in order, rules, done criteria) and the
 * category it belongs to (an existing one, or a new one). The existing harnesses are its reference (system prompt);
 * past episodes and harness details it can look up if it wants (handoff_episodes, handoff_details), not required.
 *
 * This module turns the tool's arguments into a handoff.harness/v1 harness (code: validation, ids, defaults) and
 * builds harnesses derived from an existing one when the run changed its titles or rules (pipeline/finalize.ts).
 */

import { createHash } from "node:crypto";
import { categoryOf, type Harness, type Rule, type Step } from "./format.ts";
import { STEP_MEANING, STEP_NAMES } from "./steps.ts";

export interface AuthorStep {
	title: string;
	capability?: string;
	kind?: string;
	core?: boolean;
}
export interface AuthorRule {
	kind: string;
	rule: string;
	condition?: string;
}
export interface AuthorInput {
	category: string;
	new_category?: boolean;
	name: string;
	trigger: string;
	steps: AuthorStep[];
	rules?: AuthorRule[];
	done_when?: string[];
}

export function newId(project: string, name: string, now: Date): string {
	return `a-${createHash("sha256").update(`${project}\n${name}\n${now.toISOString()}\n${Math.random()}`).digest("hex").slice(0, 8)}`;
}

export function toSteps(steps: AuthorStep[], notes: string[]): Step[] {
	const out: Step[] = [];
	for (const s of steps) {
		const title = s.title?.trim();
		if (!title || out.some((o) => o.step === title)) continue;
		const kind = s.kind && STEP_NAMES.includes(s.kind) ? s.kind : undefined;
		if (s.kind && !kind) notes.push(`단계 종류 목록에 없는 kind 무시: ${s.kind} (${title})`);
		out.push({ step: title, capability: s.capability?.trim() || title, core: s.core === true, support: "0/0", ...(kind ? { kind } : {}) });
	}
	return out;
}

export function toRules(rules: AuthorRule[], notes: string[]): Rule[] {
	const out: Rule[] = [];
	for (const r of rules) {
		if (r.kind !== "prohibition" && r.kind !== "requirement") {
			notes.push(`규칙 제외 (종류가 prohibition/requirement가 아님): ${r.rule}`);
			continue;
		}
		if (!r.rule?.trim() || !r.condition?.trim()) {
			notes.push(`규칙 제외 (규칙 문장이나 적용 상황 condition이 없음): ${r.rule ?? ""}`);
			continue;
		}
		out.push({ id: `R${out.length + 1}`, kind: r.kind, rule: r.rule.trim(), condition: r.condition.trim(), evidence: [], exceptions: [], superseded_by: null });
	}
	return out;
}

/** handoff_harness create → a harness, or an error message for pi to fix its call. */
export function authorHarness(
	input: AuthorInput,
	opts: { project: string; workdir: string; now: Date; categories: string[] },
): { harness: Harness; notes: string[] } | { error: string } {
	const notes: string[] = [];
	const category = input.category?.trim();
	if (!category) return { error: "category가 필요하다 (기존 카테고리 이름, 또는 new_category: true와 새 이름)" };
	const exists = opts.categories.includes(category);
	if (input.new_category && exists) return { error: `이미 있는 카테고리다: ${category}. new_category 없이 다시 호출한다` };
	if (!input.new_category && !exists)
		return { error: `없는 카테고리다: ${category}. 기존 카테고리(${opts.categories.join(", ") || "없음"}) 중에서 고르거나 new_category: true로 만든다` };
	if (!input.name?.trim() || !input.trigger?.trim()) return { error: "name과 trigger가 필요하다" };
	const procedure = toSteps(input.steps ?? [], notes);
	if (!procedure.length) return { error: "steps가 비어 있다: 이 작업 종류를 하는 단계 제목을 순서대로 적는다" };
	const updated = opts.now.toISOString();
	return {
		notes,
		harness: {
			format: "handoff.harness/v1",
			id: newId(opts.project, input.name, opts.now),
			name: input.name.trim(),
			category,
			scope: "task",
			project: { repo_id: null, path: opts.workdir },
			version: 1,
			status: "approved",
			source: "local",
			updated,
			recorded_with: "pi",
			trigger: input.trigger.trim(),
			procedure,
			loops: [],
			rules: toRules(input.rules ?? [], notes),
			done_when: (input.done_when ?? []).map((d) => d.trim()).filter(Boolean),
			evidence: [],
		},
	};
}

/** A harness with `base`'s identity fields replaced: an update (same id, next version) or a new one in a category. */
export function derive(
	base: Harness,
	changes: { steps: Step[]; rules: Rule[]; now: Date; project: string; name?: string; trigger?: string } & ({ as: "update" } | { as: "new"; category: string }),
): Harness {
	const common = { procedure: changes.steps, rules: changes.rules.map((r, i) => ({ ...r, id: `R${i + 1}` })), updated: changes.now.toISOString(), status: "approved" as const };
	if (changes.as === "update")
		return {
			...base,
			...common,
			name: changes.name?.trim() || base.name,
			trigger: changes.trigger?.trim() || base.trigger,
			category: categoryOf(base),
			version: base.version + 1,
			source: "local",
			recorded_with: "pi",
		};
	const name = changes.name?.trim() || base.name;
	return {
		...base,
		...common,
		id: newId(changes.project, name, changes.now),
		name,
		category: changes.category,
		trigger: changes.trigger?.trim() || base.trigger,
		version: 1,
		source: "local",
		recorded_with: "pi",
		evidence: [],
	};
}

/** The existing harnesses, for pi to reference when it authors one (system prompt). */
export function referenceText(harnesses: Harness[]): string[] {
	const byCategory = new Map<string, Harness[]>();
	for (const h of harnesses.filter((x) => x.scope === "task")) byCategory.set(categoryOf(h), [...(byCategory.get(categoryOf(h)) ?? []), h]);
	const lines: string[] = [];
	for (const [category, hs] of byCategory) {
		lines.push(`- 카테고리 "${category}"`);
		for (const h of hs) {
			lines.push(`  - ${h.name} (${h.id}): ${h.trigger.slice(0, 160)}`);
			lines.push(`    단계: ${h.procedure.map((s) => s.step).join(" → ")}`);
			const rules = h.rules.filter((r) => r.active !== false);
			if (rules.length) lines.push(`    규칙: ${rules.map((r) => `${r.kind === "prohibition" ? "금지" : "필수"} ${r.rule}`).join(" / ")}`);
		}
	}
	return lines;
}

export const STEP_KINDS = STEP_NAMES.map((s) => `${s}(${STEP_MEANING[s]})`).join(", ");
