/**
 * The handoff TODO: the applied harnesses' procedures as a todo list, the way omp's `todo` / Codex's `update_plan` /
 * Claude Code's TodoWrite show the agent's plan.
 *
 * - one item per step (its title) of every task harness; steps the applicability check excluded start as skipped
 * - pi updates it with `handoff_todo`: start / done (+ the step's detail: what was actually done) / skip (+ reason) /
 *   add (a new step title in a harness) / view
 * - every tool call is classified into a catalog step (harness/steps.ts) and counted on the matching item, with its command /
 *   file, so the list shows which steps really ran and the run's details carry what each step touched
 *
 * Titles and rules are the harness; skip and detail belong to this run only. `stepsOf` is the harness's procedure as
 * it is now (added steps included, revised ones replaced), compared with the stored one at the end of the run.
 */

import { PI_TOOL, type Step } from "../harness/format.ts";
import { classifyCall } from "../harness/steps.ts";
import type { StepCheck } from "../pipeline/check.ts";
import type { RunStep } from "../storage/rag.ts";

export type Status = "pending" | "in_progress" | "done" | "skipped";

export interface TodoItem {
	id: number;
	harnessId: string;
	harness: string; // harness name
	step: Step; // the step as the harness has it now
	core: boolean;
	example?: string; // the recorded command / path, in pi tool terms
	blockers: string[]; // why pi cannot run the step as recorded (pipeline/check.ts)
	notes: string[];
	status: Status;
	reason?: string; // why it was skipped
	detail?: string; // what was done in this step, this run
	runs: number; // tool calls classified into this step
	calls: string[]; // their commands / files
	added?: boolean; // added during this run
}

const MARK: Record<Status, string> = { pending: "○", in_progress: "▶", done: "✓", skipped: "–" };
const MAX_CALLS = 8;
const kindOf = (s: Step) => s.kind ?? s.step;

function exampleOf(s: Step): string | undefined {
	const b = s.binding;
	const how = b?.command ?? b?.path;
	return how && b ? `(\`${PI_TOOL[b.kind] ?? b.kind}\`) \`${how.slice(0, 200)}\`` : undefined;
}

export class HarnessTodo {
	readonly items: TodoItem[] = [];
	/** tool calls classified into steps no item has */
	readonly outside = new Map<string, number>();

	constructor(steps: StepCheck[]) {
		for (const s of steps) {
			this.items.push({
				id: s.id,
				harnessId: s.harness.id,
				harness: s.harness.name,
				step: s.step,
				core: s.step.core,
				example: exampleOf(s.step),
				blockers: s.blockers,
				notes: s.notes,
				status: s.exclude ? "skipped" : "pending",
				reason: s.exclude && `적용 검사 ${s.exclude}`,
				runs: 0,
				calls: [],
			});
		}
	}

	private nextId(): number {
		return Math.max(0, ...this.items.map((i) => i.id)) + 1;
	}

	open(): TodoItem[] {
		return this.items.filter((i) => i.status === "pending" || i.status === "in_progress");
	}

	/** Items of a harness newly authored during the run (handoff_harness create). */
	addHarness(harnessId: string, name: string, steps: Step[]): void {
		for (const step of steps)
			this.items.push({ id: this.nextId(), harnessId, harness: name, step, core: step.core, blockers: [], notes: [], status: "pending", runs: 0, calls: [] });
	}

	/** A pi tool call: count it on the first unfinished item of that catalog step (else the first item of it, else outside). */
	observe(toolName: string, input: object): string | undefined {
		const c = classifyCall(toolName, input);
		if (!c) return undefined;
		const same = this.items.filter((i) => kindOf(i.step) === c.step);
		const item = same.find((i) => i.status === "in_progress") ?? same.find((i) => i.status === "pending") ?? same[0];
		if (!item) this.outside.set(c.step, (this.outside.get(c.step) ?? 0) + 1);
		else {
			item.runs++;
			const what = c.command || c.path;
			if (what && item.calls.length < MAX_CALLS) item.calls.push(what.replace(/\s+/g, " ").slice(0, 160));
		}
		return c.step;
	}

	/** The handoff_todo tool. `harnessId`: where `add` puts the step. Returns an error message, or undefined. */
	update(
		op: string,
		args: { ids?: number[]; text?: string; reason?: string; detail?: string; after?: number; kind?: string },
		harnessId: string | undefined,
	): string | undefined {
		const ids = args.ids ?? [];
		if (op === "view") return undefined;
		if (op === "add") {
			const title = args.text?.trim();
			if (!title) return "add에는 text(단계 제목)가 필요하다";
			const anchor = args.after !== undefined ? this.items.findIndex((i) => i.id === args.after) : -1;
			const owner = anchor >= 0 ? this.items[anchor] : this.items.findLast((i) => i.harnessId === harnessId);
			if (!owner) return "단계를 넣을 하네스가 없다";
			const step: Step = { step: title, capability: title, core: false, support: "0/0", ...(args.kind ? { kind: args.kind } : {}) };
			const item: TodoItem = { id: this.nextId(), harnessId: owner.harnessId, harness: owner.harness, step, core: false, blockers: [], notes: [], status: "pending", runs: 0, calls: [], added: true };
			this.items.splice(anchor >= 0 ? anchor + 1 : this.items.lastIndexOf(owner) + 1, 0, item);
			return undefined;
		}
		const status: Status | undefined = op === "start" ? "in_progress" : op === "done" ? "done" : op === "skip" ? "skipped" : undefined;
		if (!status) return `알 수 없는 op: ${op}`;
		if (!ids.length) return `${op}에는 ids가 필요하다`;
		const unknown = ids.filter((id) => !this.items.some((i) => i.id === id));
		if (unknown.length) return `없는 항목: ${unknown.join(", ")}`;
		if (status === "skipped" && !args.reason?.trim()) return "skip에는 reason(이번 지시에 해당하지 않는 이유)이 필요하다";
		for (const item of this.items.filter((i) => ids.includes(i.id))) {
			item.status = status;
			item.reason = status === "skipped" ? args.reason?.trim() : undefined;
			if (status === "done" && args.detail?.trim()) item.detail = args.detail.trim();
		}
		return undefined;
	}

	/** handoff_harness revise: the harness's steps become `steps`; items with the same title keep their progress. */
	replaceSteps(harnessId: string, steps: Step[]): void {
		const old = this.items.filter((i) => i.harnessId === harnessId);
		if (!old.length) return;
		const at = this.items.indexOf(old[0]);
		const name = old[0].harness;
		const kept = steps.map((step) => {
			const prev = old.find((i) => i.step.step === step.step);
			return prev
				? { ...prev, step: { ...prev.step, ...step }, core: step.core }
				: { id: 0, harnessId, harness: name, step, core: step.core, blockers: [], notes: [], status: "pending" as const, runs: 0, calls: [], added: true };
		});
		for (const i of old) this.items.splice(this.items.indexOf(i), 1);
		this.items.splice(at, 0, ...kept);
		for (const i of kept) if (!i.id) i.id = this.nextId();
	}

	/** The harness's procedure as it is now. */
	stepsOf(harnessId: string): Step[] {
		return this.items.filter((i) => i.harnessId === harnessId).map((i) => i.step);
	}

	/** This run's details of a harness. */
	runSteps(harnessId: string): RunStep[] {
		return this.items
			.filter((i) => i.harnessId === harnessId)
			.map((i) => ({ title: i.step.step, kind: i.step.kind, status: i.status, detail: i.detail, reason: i.reason, calls: i.calls }));
	}

	/** For pi: the list with ids, the past procedure details and how to update it. */
	forModel(): string {
		const lines: string[] = [];
		for (const item of this.items) {
			let line = `${MARK[item.status]} ${item.id}. [${item.harness} · ${item.core ? "핵심" : "가끔"}${item.step.support !== "0/0" ? ` · 과거 ${item.step.support}` : ""}] ${item.step.step}`;
			if (item.step.capability && item.step.capability !== item.step.step) line += `: ${item.step.capability}`;
			if (item.example) line += ` — 과거 예 ${item.example}`;
			if (item.blockers.length && item.status !== "skipped")
				line += ` ⚠ 이 환경에서 기록대로 할 수 없음: ${item.blockers.join(", ")}. 다른 방식으로 대체하지 말고 handoff_ask로 묻는다`;
			if (item.notes.length) line += ` (참고: ${item.notes.join(", ")}. 이번 작업의 해당 파일을 찾아 쓴다)`;
			if (item.reason) line += ` (건너뜀: ${item.reason})`;
			lines.push(line);
		}
		return lines.join("\n");
	}

	/** For the user: the widget. `detail` (developer mode) adds how many tool calls ran each step. */
	forUser(detail: boolean): string[] {
		const done = this.items.filter((i) => i.status === "done" || i.status === "skipped").length;
		const out = [`handoff TODO ${done}/${this.items.length}`];
		let harness: string | undefined;
		for (const item of this.items) {
			if (item.harnessId !== harness) {
				harness = item.harnessId;
				out.push(`  ${item.harness}`);
			}
			let line = `   ${MARK[item.status]} ${item.id}. ${item.step.step}${item.core ? " (핵심)" : ""}${item.added ? " (추가)" : ""}`;
			if (detail) line += item.runs ? ` · 도구 ${item.runs}회` : item.status === "done" ? " · 도구 증거 없음" : "";
			if (item.blockers.length && item.status !== "skipped") line += ` ⚠ ${item.blockers.join(", ")}`;
			if (item.reason) line += ` — ${item.reason.slice(0, 60)}`;
			out.push(line);
		}
		if (detail && this.outside.size) out.push(`  절차 밖: ${[...this.outside].map(([s, n]) => `${s} ×${n}`).join(", ")}`);
		return out;
	}
}
