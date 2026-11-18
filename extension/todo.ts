/**
 * The handoff TODO: the chosen harnesses' procedure as a todo list, the way omp's `todo` / Codex's `update_plan` /
 * Claude Code's TodoWrite show the agent's plan, except the plan is not written by the model: it is the user's past
 * procedure for this kind of task, seeded by the extension from the harness.
 *
 * - seeded mechanically from `procedure` of every task harness (global harnesses have rules only)
 * - pi updates it with the `handoff_todo` tool: start / done / skip (with a reason) / add (a step the harness lacks)
 * - every tool call is also classified into a procedure step (dev.ts classify) and counted on the matching item, so
 *   the list shows which steps really ran, whatever the model reports
 */

import { classify } from "./dev.ts";

export type Status = "pending" | "in_progress" | "done" | "skipped";

export interface TodoStep {
	step: string;
	capability: string;
	core: boolean;
	support: string;
	binding?: { kind: string; command?: string; path?: string };
	requires?: string[];
}
export interface TodoHarness {
	name: string;
	scope: "task" | "global";
	procedure: TodoStep[];
}

export interface TodoItem {
	id: number;
	harness: string; // harness name; "" for steps pi added
	step: string; // procedure step name ("" for added steps)
	text: string;
	core: boolean;
	support?: string;
	example?: string; // the recorded command / path, in pi tool terms
	absent: string[]; // binaries this step needs that are not installed here
	status: Status;
	reason?: string; // why it was skipped
	runs: number; // tool calls classified into this step
}

const MARK: Record<Status, string> = { pending: "○", in_progress: "▶", done: "✓", skipped: "–" };
const PI_TOOL: Record<string, string> = { shell: "bash", read: "read", edit: "edit", write: "write", search: "grep" };

export class HarnessTodo {
	readonly items: TodoItem[] = [];
	/** tool calls classified into steps no item has */
	readonly outside = new Map<string, number>();

	constructor(harnesses: TodoHarness[], missing: Set<string>) {
		for (const h of harnesses.filter((x) => x.scope === "task"))
			for (const s of h.procedure) {
				const b = s.binding;
				const how = b?.command ?? b?.path;
				this.items.push({
					id: this.items.length + 1,
					harness: h.name,
					step: s.step,
					text: `${s.step}: ${s.capability}`,
					core: s.core,
					support: s.support,
					example: how && b ? `(\`${PI_TOOL[b.kind] ?? b.kind}\`) \`${how.slice(0, 200)}\`` : undefined,
					absent: (s.requires ?? []).filter((r) => missing.has(r)),
					status: "pending",
					runs: 0,
				});
			}
	}

	open(): TodoItem[] {
		return this.items.filter((i) => i.status === "pending" || i.status === "in_progress");
	}

	/** A pi tool call: count it on the first unfinished item of that step (else the first item of it, else outside). */
	observe(toolName: string, input: object): string | undefined {
		const step = classify(toolName, input);
		if (!step) return undefined;
		const same = this.items.filter((i) => i.step === step);
		const item = same.find((i) => i.status === "in_progress") ?? same.find((i) => i.status === "pending") ?? same[0];
		if (!item) this.outside.set(step, (this.outside.get(step) ?? 0) + 1);
		else item.runs++;
		return step;
	}

	/** The handoff_todo tool. Returns an error message, or undefined on success. */
	update(op: string, ids: number[], text?: string, reason?: string): string | undefined {
		if (op === "view") return undefined;
		if (op === "add") {
			if (!text?.trim()) return "add에는 text가 필요하다";
			this.items.push({ id: this.items.length + 1, harness: "", step: "", text: text.trim(), core: false, absent: [], status: "pending", runs: 0 });
			return undefined;
		}
		const status: Status | undefined = op === "start" ? "in_progress" : op === "done" ? "done" : op === "skip" ? "skipped" : undefined;
		if (!status) return `알 수 없는 op: ${op}`;
		if (!ids.length) return `${op}에는 ids가 필요하다`;
		const unknown = ids.filter((id) => !this.items.some((i) => i.id === id));
		if (unknown.length) return `없는 항목: ${unknown.join(", ")}`;
		if (status === "skipped" && !reason?.trim()) return "skip에는 reason(이번 지시에 해당하지 않는 이유)이 필요하다";
		for (const item of this.items.filter((i) => ids.includes(i.id))) {
			item.status = status;
			if (status === "skipped") item.reason = reason?.trim();
		}
		return undefined;
	}

	/** For pi: the list with ids, the past procedure details and how to update it. */
	forModel(): string {
		const lines: string[] = [];
		for (const item of this.items) {
			let line = `${MARK[item.status]} ${item.id}. `;
			if (item.harness) line += `[${item.harness} · ${item.core ? "핵심" : "가끔"} · 과거 ${item.support}] `;
			line += item.text;
			if (item.example) line += ` — 과거 예 ${item.example}`;
			if (item.absent.length)
				line += item.core
					? ` ⚠ 이 환경에 없음: ${item.absent.join(", ")}. 다른 방식으로 대체하지 말고 handoff_ask로 묻는다`
					: ` ⚠ 이 환경에 없음: ${item.absent.join(", ")}. 다른 방식으로 대체하지 말고 skip한다`;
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
			if (item.harness !== harness) {
				harness = item.harness;
				out.push(`  ${harness || "추가한 단계"}`);
			}
			let line = `   ${MARK[item.status]} ${item.id}. ${item.harness ? item.step : item.text}${item.core ? " (핵심)" : ""}`;
			if (detail && item.harness) line += item.runs ? ` · 도구 ${item.runs}회` : item.status === "done" ? " · 도구 증거 없음" : "";
			if (item.absent.length) line += ` ⚠ ${item.absent.join(", ")} 없음`;
			if (item.reason) line += ` — ${item.reason.slice(0, 60)}`;
			out.push(line);
		}
		if (detail && this.outside.size) out.push(`  절차 밖: ${[...this.outside].map(([s, n]) => `${s} ×${n}`).join(", ")}`);
		return out;
	}
}
