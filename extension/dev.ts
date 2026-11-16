/**
 * Developer mode (HANDOFF_MODE=dev): what the extension did, shown mechanically, with no model involved.
 *
 * - stages of each instruction: harness.list → selection → harness.get → environment check → injection
 * - while pi works: every tool call is classified into a procedure step with the same rule catalog handoff uses to
 *   build harnesses (handoff src/handoff/abstraction.py DEFAULT_STEPS), and the harness procedure is checked off
 * - at the end: core steps that never ran, steps done outside the harness
 *
 * Shown in a widget above the editor (never in the model's context); without a UI (pi -p / json) the same lines go to
 * stderr.
 */

import type { ExtensionContext } from "@mariozechner/pi-coding-agent";

export interface DevStep {
	step: string;
	core: boolean;
	requires?: string[];
}
export interface DevHarness {
	name: string;
	version: number;
	scope: "task" | "global";
	procedure: DevStep[];
}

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
	private harnesses: DevHarness[] = [];
	private missing = new Set<string>();
	private counts = new Map<string, number>();
	private calls = 0;
	private summary: string[] = [];

	constructor(private ctx: ExtensionContext) {}

	start(instruction: string): void {
		this.stages = [`지시: ${instruction.replace(/\s+/g, " ").slice(0, 80)}`];
		this.harnesses = [];
		this.missing.clear();
		this.counts.clear();
		this.calls = 0;
		this.summary = [];
		this.show(this.stages);
	}

	stage(text: string): void {
		this.stages.push(text);
		this.show([text]);
	}

	applied(harnesses: DevHarness[], missing: string[]): void {
		this.harnesses = harnesses;
		this.missing = new Set(missing);
		this.show(this.lines().filter((l) => l.startsWith("   ") || l.startsWith("  ──")));
	}

	toolCall(toolName: string, input: object): void {
		this.calls++;
		const step = classify(toolName, input) ?? `(${toolName})`;
		this.counts.set(step, (this.counts.get(step) ?? 0) + 1);
		this.show([`도구 ${toolName} → ${step}`]);
	}

	finish(): void {
		const inHarness = new Set(this.harnesses.flatMap((h) => h.procedure.map((s) => s.step)));
		const skipped = this.harnesses.flatMap((h) => h.procedure.filter((s) => s.core && !this.counts.has(s.step)).map((s) => s.step));
		const outside = [...this.counts.keys()].filter((s) => !inHarness.has(s) && !s.startsWith("("));
		this.summary = [
			`종료: 도구 호출 ${this.calls}회`,
			`핵심 단계 미수행: ${[...new Set(skipped)].join(", ") || "없음"}`,
			`하네스 밖 단계: ${outside.map((s) => `${s} ×${this.counts.get(s)}`).join(", ") || "없음"}`,
		];
		this.show(this.lines());
	}

	private lines(): string[] {
		const out = ["handoff [개발 모드]", ...this.stages.map((s) => `  ${s}`)];
		for (const h of this.harnesses.filter((x) => x.scope === "task")) {
			out.push(`  ── ${h.name} v${h.version} 절차`);
			h.procedure.forEach((s, i) => {
				const n = this.counts.get(s.step) ?? 0;
				const absent = (s.requires ?? []).filter((r) => this.missing.has(r));
				out.push(`   ${n ? "✓" : "·"} ${i + 1}. ${s.step} (${s.core ? "핵심" : "가끔"})${n ? ` ×${n}` : ""}${absent.length ? ` ⚠ ${absent.join(", ")} 없음` : ""}`);
			});
		}
		const extra = [...this.counts.entries()].filter(([s]) => !this.harnesses.some((h) => h.procedure.some((p) => p.step === s)));
		if (extra.length) out.push(`  ── 절차 밖: ${extra.map(([s, n]) => `${s} ×${n}`).join(", ")}`);
		return [...out, ...this.summary.map((s) => `  ${s}`)];
	}

	/** UI: the whole panel as a widget. No UI: just the new lines, on stderr. */
	private show(delta: string[]): void {
		if (this.ctx.hasUI) this.ctx.ui.setWidget("handoff-dev", this.lines());
		else console.error(delta.map((l) => `[handoff-dev] ${l.trim()}`).join("\n"));
	}
}
