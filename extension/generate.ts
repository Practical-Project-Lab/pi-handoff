/**
 * Harness generation by the agent, when no harness fits the instruction (spec 5: "RAG로 비슷한 에피소드를 찾아 하네스
 * 새로 생성"). The harness is a procedure: which steps, in which order (A → B → C), plus the user's rules for this
 * kind of task.
 *
 *   1. past episodes like the instruction: rag server /v1/search
 *   2. each episode's recorded tool calls → its step sequence (steps.ts, the same catalog as handoff abstraction)
 *   3. pi's current model (one call): which episodes are this kind of task; name, trigger, step order, capabilities,
 *      rules (the user's own words + the situation they were said in), done criteria
 *   4. assemble (code): steps only from the catalog; support / core counted from the chosen episodes; the binding is
 *      the most frequent portable recorded command of the step; a rule is kept only with a situation, an evidence
 *      episode among the chosen ones, and a quote found verbatim in that episode's user messages
 *
 * The result goes to the local store (store.ts) once the user proceeds with it.
 */

import { createHash } from "node:crypto";
import { isAbsolute, relative, resolve } from "node:path";
import type { ExtensionContext } from "@mariozechner/pi-coding-agent";
import { askModel, type Harness, type Rule, type Step } from "./harness.ts";
import type { PastEpisode } from "./rag.ts";
import { type Classified, classifyCall, STEP_MEANING, STEP_NAMES } from "./steps.ts";

export interface StepRun extends Classified {
	tool: string;
}

/** An episode's step sequence (consecutive calls of the same step collapsed). */
export function stepSequence(ep: PastEpisode): string[] {
	const out: string[] = [];
	for (const c of ep.calls) {
		const s = classifyCall(c.tool, c.input, ep.agent)?.step;
		if (s && out[out.length - 1] !== s) out.push(s);
	}
	return out;
}

function runs(ep: PastEpisode): StepRun[] {
	return ep.calls.flatMap((c) => {
		const r = classifyCall(c.tool, c.input, ep.agent);
		return r ? [{ ...r, tool: c.tool }] : [];
	});
}

/** A recorded command another checkout can run: one line, no heredoc, no absolute path outside the project. */
export function portableCommand(command: string, workdir: string): string | undefined {
	const cmd = command.trim().replace(/^cd [^;&|]+&&\s*/, "");
	if (!cmd || cmd.includes("\n") || /<<-?\s*['"]?\w/.test(cmd)) return undefined;
	for (const m of cmd.matchAll(/(?:^|[\s='"])([~/][^\s'";|&)]*)/g)) {
		const p = m[1];
		const inside = p === workdir || p.startsWith(`${workdir}/`);
		if (p !== "/dev/null" && !inside) return undefined;
	}
	return cmd.replaceAll(`${workdir}/`, "");
}

/** A recorded file path as a path in the project, or undefined if it is outside it. */
export function portablePath(path: string, workdir: string): string | undefined {
	if (!path || path.startsWith("~")) return undefined;
	if (!isAbsolute(path)) return path;
	const rel = relative(workdir, resolve(path));
	return rel && !rel.startsWith("..") && !isAbsolute(rel) ? rel : undefined;
}

// ---- what the model returns ---------------------------------------------------------------------------------------------

export interface Draft {
	episodes: string[];
	name: string;
	trigger: string;
	procedure: { step: string; capability: string }[];
	rules: { kind: string; rule: string; condition: string; quote: string; evidence: string[] }[];
	done_when: string[];
}

const strs = (v: unknown): string[] => (Array.isArray(v) ? v.map(String) : []);
const objs = (v: unknown): Record<string, unknown>[] =>
	Array.isArray(v) ? v.filter((x) => x && typeof x === "object").map((x) => Object.fromEntries(Object.entries(x))) : [];

export function readDraft(answer: Record<string, unknown>): Draft {
	return {
		episodes: strs(answer.episodes),
		name: String(answer.name ?? "").trim(),
		trigger: String(answer.trigger ?? "").trim(),
		procedure: objs(answer.procedure).map((s) => ({ step: String(s.step ?? "").trim(), capability: String(s.capability ?? "").trim() })),
		rules: objs(answer.rules).map((r) => ({
			kind: String(r.kind ?? ""),
			rule: String(r.rule ?? "").trim(),
			condition: String(r.condition ?? "").trim(),
			quote: String(r.quote ?? "").trim(),
			evidence: strs(r.evidence),
		})),
		done_when: strs(answer.done_when).filter(Boolean),
	};
}

// ---- 4. assemble (code) -------------------------------------------------------------------------------------------------

const squash = (s: string) => s.replace(/\s+/g, " ").trim();

export interface Assembled {
	harness: Harness;
	notes: string[]; // what the code dropped from the model's draft, and why
}

export function assemble(draft: Draft, episodes: PastEpisode[], opts: { project: string; workdir: string; now: Date }): Assembled {
	const notes: string[] = [];
	const byId = new Map(episodes.map((e) => [e.id, e]));
	const chosen = [...new Set(draft.episodes)].flatMap((id) => byId.get(id) ?? []);
	const unknownEps = draft.episodes.filter((id) => !byId.has(id));
	if (unknownEps.length) notes.push(`검색되지 않은 에피소드 id 무시: ${unknownEps.join(", ")}`);
	const runsOf = new Map(chosen.map((e) => [e.id, runs(e)]));

	const procedure: Step[] = [];
	for (const s of draft.procedure) {
		if (!STEP_NAMES.includes(s.step)) {
			notes.push(`단계 목록에 없는 단계 제외: ${s.step}`);
			continue;
		}
		if (procedure.some((p) => p.step === s.step)) continue;
		const withStep = chosen.filter((e) => runsOf.get(e.id)?.some((r) => r.step === s.step));
		const step: Step = {
			step: s.step,
			capability: s.capability || s.step,
			core: chosen.length > 0 && withStep.length * 2 >= chosen.length,
			support: `${withStep.length}/${chosen.length}`,
		};
		// binding: the most frequent portable form of this step in the chosen episodes
		const forms = new Map<string, { n: number; run: StepRun; agent: string; value: string }>();
		let calls = 0;
		for (const e of chosen)
			for (const r of runsOf.get(e.id) ?? []) {
				if (r.step !== s.step) continue;
				calls++;
				const value = r.kind === "shell" ? portableCommand(r.command, opts.workdir) : portablePath(r.path, opts.workdir);
				if (!value) continue;
				const f = forms.get(value) ?? { n: 0, run: r, agent: e.agent, value };
				f.n++;
				forms.set(value, f);
			}
		const best = [...forms.values()].sort((a, b) => b.n - a.n)[0];
		if (best) {
			step.binding = {
				kind: best.run.kind,
				...(best.run.kind === "shell" ? { command: best.value } : { path: best.value }),
				recorded_tool: `${best.agent}.${best.run.tool}`,
				share: `${best.n}/${calls}`,
			};
		}
		procedure.push(step);
	}
	if (!procedure.length) throw new Error("하네스를 만들지 못했습니다: 절차 단계가 없습니다");

	const rules: Rule[] = [];
	for (const r of draft.rules) {
		const why =
			r.kind !== "prohibition" && r.kind !== "requirement" ? "종류가 금지/필수가 아님"
			: !r.rule ? "규칙 문장 없음"
			: !r.condition ? "규칙이 나온 상황(condition) 없음"
			: !r.evidence.some((id) => chosen.some((e) => e.id === id)) ? "근거 에피소드가 고른 에피소드에 없음"
			: !r.quote || !r.evidence.some((id) => {
					const e = byId.get(id);
					return e && [e.request, ...e.steering].some((m) => squash(m).includes(squash(r.quote)));
				}) ? "사용자 원문 인용이 근거 에피소드에 없음"
			: undefined;
		if (why) {
			notes.push(`규칙 제외 (${why}): ${r.rule.slice(0, 60)}`);
			continue;
		}
		rules.push({
			id: `R${rules.length + 1}`,
			kind: r.kind === "prohibition" ? "prohibition" : "requirement",
			rule: r.rule,
			condition: r.condition,
			example: `사용자: "${r.quote.slice(0, 200)}"`,
			evidence: r.evidence.filter((id) => chosen.some((e) => e.id === id)),
			exceptions: [],
			superseded_by: null,
		});
	}

	const updated = opts.now.toISOString();
	const id = `a-${createHash("sha256").update(`${opts.project}\n${draft.name}\n${updated}`).digest("hex").slice(0, 8)}`;
	const harness: Harness = {
		format: "handoff.harness/v1",
		id,
		name: draft.name || "새 작업",
		scope: "task",
		project: { repo_id: null, path: opts.workdir },
		version: 1,
		status: "approved",
		source: "local",
		updated,
		recorded_with: "pi",
		trigger: draft.trigger || draft.name,
		procedure,
		loops: [],
		rules,
		done_when: draft.done_when,
		evidence: chosen.map((e) => e.id),
	};
	return { harness, notes };
}

// ---- 3. the model call --------------------------------------------------------------------------------------------------

const GENERATE_PROMPT = `이 프로젝트에서 사용자 지시에 해당하는 작업 종류의 하네스(수행 절차)를 설계한다. 하네스는 이 작업 종류를 어떤 단계로, 어떤 순서로 하는지와 사용자가 정한 규칙이다.
- episodes: 아래 과거 에피소드 중 이번 지시와 같은 종류의 작업인 것의 id만. 없으면 빈 배열.
- name: 작업 종류 이름(짧게). trigger: 어떤 지시에 쓰는 하네스인지(포함되는 지시와 제외되는 지시) 한두 문장. 이번 지시 하나가 아니라 같은 종류의 지시 전체를 덮는다.
- procedure: 수행 순서. step은 단계 목록의 이름만 쓴다. 고른 에피소드에서 반복된 순서를 따르고, 에피소드가 없으면 이 종류의 작업에 필요한 순서를 설계한다. capability는 그 단계에서 하는 일 한 문장.
- rules: 고른 에피소드의 사용자 메시지에서 사용자가 직접 말한, 같은 종류의 작업에 계속 적용되는 금지·필수 규칙만. quote는 사용자 원문 그대로(일부 구간), evidence는 그 에피소드 id, condition은 그 말이 나온 상황(어떤 작업·조건에서 적용되는지). 일회성 요청, 기능 요청, 에이전트의 말은 규칙이 아니다. 없으면 빈 배열.
- done_when: 완료 조건 1~3개.
JSON만 출력: {"episodes": ["..."], "name": "...", "trigger": "...", "procedure": [{"step": "...", "capability": "..."}], "rules": [{"kind": "prohibition|requirement", "rule": "...", "condition": "...", "quote": "...", "evidence": ["..."]}], "done_when": ["..."]}`;

export async function generateHarness(
	ctx: ExtensionContext,
	instruction: string,
	episodes: PastEpisode[],
	opts: { project: string; workdir: string; now: Date },
): Promise<Assembled> {
	const listing = episodes.map((e) => {
		const said = [e.request, ...e.steering].map((m) => m.replace(/\s+/g, " ").slice(0, 400)).join(" / ");
		return `- ${e.id} 사용자: ${said}\n  단계: ${stepSequence(e).join(" → ") || "(도구 호출 없음)"}`;
	});
	const steps = STEP_NAMES.map((s) => `- ${s}: ${STEP_MEANING[s]}`);
	const text = ["단계 목록:", ...steps, "", "과거 에피소드:", ...(listing.length ? listing : ["(없음)"]), "", `사용자 지시: ${instruction}`].join("\n");
	return assemble(readDraft(await askModel(ctx, GENERATE_PROMPT, text)), episodes, opts);
}
