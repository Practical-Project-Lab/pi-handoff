/** The harness format handoff.harness/v1 (handoff export-harnesses; checks in storage/harnesses.ts) plus `category` and step `kind`. */

export interface Binding {
	kind: string;
	command?: string;
	path?: string;
	recorded_tool?: string;
	share?: string;
}
/**
 * A procedure step. `step` is its title: kept across runs; what was actually done in a run is that run's detail
 * (storage/harnesses.ts RunRecord). `kind` = the catalog step (harness/steps.ts) the title is an instance of, for mechanical evidence; harnesses
 * built by handoff have catalog names as titles and no `kind`.
 */
export interface Step {
	step: string;
	capability: string;
	core: boolean;
	support: string;
	kind?: string;
	binding?: Binding;
	requires?: string[];
}
export interface Rule {
	id: string;
	kind: "prohibition" | "requirement";
	rule: string;
	condition?: string;
	example?: string;
	evidence: string[];
	exceptions: { allow: string; until?: string | null; evidence?: string; ended?: boolean; active?: boolean }[];
	superseded_by: string | null;
	active?: boolean;
}
export interface Harness {
	format: "handoff.harness/v1";
	id: string;
	name: string;
	/** task type; several harnesses share one. Harnesses without it are their own category (their name). */
	category?: string;
	scope: "task" | "global";
	project: { repo_id?: string | null; path?: string | null };
	version: number;
	status: "approved" | "draft";
	source?: string;
	updated?: string;
	recorded_with?: string;
	trigger: string;
	procedure: Step[];
	loops?: { from: string; to: string; count?: number }[];
	rules: Rule[];
	done_when: string[];
	clarifications?: { question: string; steps: string[]; rules: string[]; bindings?: string[] }[];
	evidence: string[];
}
export interface Summary {
	id: string;
	name: string;
	category?: string;
	scope: "task" | "global";
	version: number;
	trigger: string;
}

export const categoryOf = (h: { category?: string; name: string }): string => h.category || h.name;

/** What identifies a harness: its step titles in order and its rules. Details (what each run did) are not part of it. */
export function structureKey(steps: { step: string }[], rules: { kind: string; rule: string }[]): string {
	return JSON.stringify([steps.map((s) => s.step.trim()), rules.map((r) => `${r.kind}:${r.rule.trim()}`).sort()]);
}

// pi tool names for the harness-neutral binding kinds
export const PI_TOOL: Record<string, string> = { shell: "bash", read: "read", edit: "edit", write: "write", search: "grep", ask_user: "handoff_ask" };
