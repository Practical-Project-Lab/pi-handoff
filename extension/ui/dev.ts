/**
 * Developer mode (HANDOFF_MODE=dev): what the extension did, shown mechanically, with no model involved.
 *
 * - stages of each instruction: harness.list → selection → harness.get → applicability check (environment,
 *   instruction) → go-ahead (automatic or the user's) → TODO → injection
 * - while pi works: every tool call and the procedure step it is classified into, with the same rule catalog handoff
 *   uses to build harnesses (handoff src/handoff/abstraction.py DEFAULT_STEPS); the handoff TODO with tool-call counts
 * - at the end: unfinished core steps, skipped steps, steps marked done with no tool call of that step, steps done
 *   outside the harness
 *
 * Shown in a widget above the editor (never in the model's context); without a UI (pi -p / json) the same lines go to
 * stderr.
 */

import type { ExtensionContext } from "@mariozechner/pi-coding-agent";
import type { HarnessTodo } from "../run/todo.ts";

export class DevView {
	private stages: string[] = [];
	private todo: HarnessTodo | undefined;
	private calls = 0;
	private summary: string[] = [];

	/** The UI as it was when the instruction came in (undefined: no UI); the ctx itself goes stale when pi -p ends. */
	private readonly ui: ExtensionContext["ui"] | undefined;

	constructor(ctx: ExtensionContext) {
		this.ui = ctx.hasUI ? ctx.ui : undefined;
	}

	start(instruction: string): void {
		this.stages = [`지시: ${instruction.replace(/\s+/g, " ").slice(0, 80)}`];
		this.todo = undefined;
		this.calls = 0;
		this.summary = [];
		this.show(this.stages);
	}

	stage(text: string): void {
		this.stages.push(text);
		this.show([text]);
	}

	applied(todo: HarnessTodo): void {
		this.todo = todo;
		this.show(todo.forUser(true));
	}

	toolCall(toolName: string, step: string | undefined): void {
		this.calls++;
		this.show([`도구 ${toolName} → ${step ?? "(단계 분류 없음)"}`]);
	}

	/** The model updated the TODO (handoff_todo). */
	todoUpdate(text: string): void {
		this.show([text, ...(this.todo?.forUser(true) ?? [])]);
	}

	finish(): void {
		const items = this.todo?.items ?? [];
		const list = (xs: typeof items) => xs.map((i) => `${i.id}. ${i.step.step}`).join(", ") || "없음";
		this.summary = [
			`종료: 도구 호출 ${this.calls}회`,
			`핵심 단계 미완료: ${list(items.filter((i) => i.core && (i.status === "pending" || i.status === "in_progress")))}`,
			`건너뜀: ${items.filter((i) => i.status === "skipped").map((i) => `${i.id}. ${i.step.step} (${i.reason})`).join(", ") || "없음"}`,
			`done인데 그 단계 도구 호출 없음: ${list(items.filter((i) => i.status === "done" && !i.runs))}`,
			`디테일 없이 done: ${list(items.filter((i) => i.status === "done" && !i.detail))}`,
			`하네스 밖 단계: ${[...(this.todo?.outside ?? [])].map(([s, n]) => `${s} ×${n}`).join(", ") || "없음"}`,
		];
		this.show(this.summary);
	}

	private lines(): string[] {
		const todo = this.todo?.forUser(true).map((l) => `  ${l}`) ?? [];
		return ["handoff [개발 모드]", ...this.stages.map((s) => `  ${s}`), ...todo, ...this.summary.map((s) => `  ${s}`)];
	}

	/** UI: the whole panel as a widget. No UI: just the new lines, on stderr. */
	private show(delta: string[]): void {
		if (this.ui) this.ui.setWidget("handoff-dev", this.lines());
		else console.error(delta.map((l) => `[handoff-dev] ${l.trim()}`).join("\n"));
	}
}
