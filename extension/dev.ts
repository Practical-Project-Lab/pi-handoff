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
import type { HarnessTodo } from "./todo.ts";

// pi tool -> handoff tool kind (handoff src/handoff/tools/kinds.py TOOL_KINDS["pi"])
const KIND: Record<string, string> = {
	bash: "shell", read: "read", edit: "edit", write: "write", grep: "search", find: "search", ls: "search", handoff_ask: "ask_user",
};

type Match = (kind: string, command: string, path: string) => boolean;
const shell = (rx: RegExp): Match => (kind, command) => kind === "shell" && rx.test(command);
const edits = (rx?: RegExp): Match => (kind, _c, path) => (kind === "edit" || kind === "write") && (!rx || rx.test(path));

// Order = priority: the first matching step wins (same as handoff abstraction.DEFAULT_STEPS).
const STEPS: [string, Match][] = [
	["커밋", shell(/\bgit (commit|add .*&& *git commit)/)],
	["원격 반영", shell(/\bgit push\b|\bgh (repo|pr) /)],
	["GPU 확인", shell(/\bnvidia-smi\b|\bgpustat\b|\bgvis\b/)],
	["학습 실행", shell(/CUDA_VISIBLE_DEVICES=|torchrun|accelerate launch|python[^|;&]*\b(train|run_|experiment)/)],
	["테스트 실행", shell(/\bpytest\b|-m unittest|\bvalidate[_a-z]*\.py/)],
	["의존성 설치", shell(/\b(pip|uv pip) install\b|\buv add\b|\bconda (install|create)\b/)],
	["결과 확인", shell(/(output|outputs|results?|logs?)\/|\.log\b|metrics|\.json\b/)],
	["문서 갱신", edits(/(^|\/)docs\/|\.md$/)],
	["코드 수정", edits()],
	["코드 읽기", (kind, command) =>
		kind === "read" || kind === "search" || kind === "code_intel" ||
		(kind === "shell" && /^\s*(cd [^;&]+&&\s*)?(cat|sed -n|rg|grep|ls|find|head|wc)\b/.test(command))],
	["외부 보고", (kind) => kind === "external"],
	["하위 에이전트 위임", (kind) => kind === "delegate"],
	["웹 검색", (kind) => kind === "web"],
];

function field(input: object, key: string): string {
	const value = Object.entries(input).find(([k]) => k === key)?.[1];
	return value === undefined || value === null ? "" : String(value);
}

/** Procedure step a pi tool call belongs to, or undefined (e.g. handoff_ask). */
export function classify(toolName: string, input: object): string | undefined {
	const kind = KIND[toolName] ?? (toolName.includes("__") ? "external" : "other");
	const command = field(input, "command");
	const path = field(input, "path");
	return STEPS.find(([, match]) => match(kind, command, path))?.[0];
}

export class DevView {
	private stages: string[] = [];
	private todo: HarnessTodo | undefined;
	private calls = 0;
	private summary: string[] = [];

	constructor(private ctx: ExtensionContext) {}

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
		const list = (xs: typeof items) => xs.map((i) => `${i.id}. ${i.harness ? i.step : i.text}`).join(", ") || "없음";
		this.summary = [
			`종료: 도구 호출 ${this.calls}회`,
			`핵심 단계 미완료: ${list(items.filter((i) => i.core && (i.status === "pending" || i.status === "in_progress")))}`,
			`건너뜀: ${items.filter((i) => i.status === "skipped").map((i) => `${i.id}. ${i.step || i.text} (${i.reason})`).join(", ") || "없음"}`,
			`done인데 그 단계 도구 호출 없음: ${list(items.filter((i) => i.harness && i.status === "done" && !i.runs))}`,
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
		if (this.ctx.hasUI) this.ctx.ui.setWidget("handoff-dev", this.lines());
		else console.error(delta.map((l) => `[handoff-dev] ${l.trim()}`).join("\n"));
	}
}
