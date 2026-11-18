/** handoff.harness/v1 (rag_db api/harness.py HARNESS_SCHEMA) and one JSON call to pi's current model. */

import { complete, type Message } from "@mariozechner/pi-ai";
import type { ExtensionContext } from "@mariozechner/pi-coding-agent";

export interface Binding {
	kind: string;
	command?: string;
	path?: string;
	recorded_tool?: string;
	share?: string;
}
/**
 * A procedure step. `step` is its title: kept across runs; what was actually done in a run is that run's detail
 * (rag.ts RunRecord). `kind` = the catalog step (steps.ts) the title is an instance of, for mechanical evidence; harnesses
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

/** What a model call needs from the extension context (a snapshot works after the run ended). */
export type ModelContext = Pick<ExtensionContext, "model" | "modelRegistry" | "signal">;

/** One call to pi's current model; returns the JSON object in its answer. */
export async function askModel(ctx: ModelContext, systemPrompt: string, text: string): Promise<Record<string, unknown>> {
	if (!ctx.model) throw new Error("pi에 선택된 모델이 없습니다");
	const auth = await ctx.modelRegistry.getApiKeyAndHeaders(ctx.model);
	if (!auth.ok || !auth.apiKey) throw new Error(auth.ok ? `${ctx.model.provider} API 키가 없습니다` : auth.error);
	const user: Message = { role: "user", content: [{ type: "text", text }], timestamp: Date.now() };
	const reply = await complete(ctx.model, { systemPrompt, messages: [user] }, {
		apiKey: auth.apiKey,
		headers: auth.headers,
		signal: ctx.signal,
	});
	const answer = reply.content.map((c) => (c.type === "text" ? c.text : "")).join("");
	const json = answer.match(/\{[\s\S]*\}/);
	if (!json) throw new Error(`모델 응답에서 JSON을 읽지 못했습니다: ${answer.slice(0, 200)}`);
	const parsed: unknown = JSON.parse(json[0]);
	if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error(`모델 응답이 JSON 객체가 아닙니다: ${json[0].slice(0, 200)}`);
	return Object.fromEntries(Object.entries(parsed));
}
