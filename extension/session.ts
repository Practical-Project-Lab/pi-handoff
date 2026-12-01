/** The extension's state: settings, the instruction being worked on (Applied), and the UI helpers every part uses. */

import type { ExtensionAPI, ExtensionContext } from "@mariozechner/pi-coding-agent";
import { categoryOf, type Harness, type Rule } from "./harness/format.ts";
import type { Checked } from "./pipeline/check.ts";
import type { Server } from "./project.ts";
import type { HarnessTodo } from "./run/todo.ts";
import type { Candidate, Origin } from "./storage/catalog.ts";
import type { LocalStore } from "./storage/local.ts";
import type { RagClient } from "./storage/rag.ts";
import type { DevView } from "./ui/dev.ts";
import { type DiffLine, paint } from "./ui/diff.ts";

/** One instruction: its harnesses as applied, the TODO, and how the run changed them. */
export interface Applied {
	instruction: string;
	server: Server;
	checked: Checked; // the loaded harnesses and what the applicability check changed for this instruction
	todo: HarnessTodo;
	origin: Map<Harness, Origin | "new">;
	rules: Map<string, Rule[]>; // harness id -> its rules as the run has them (steps live in the TODO)
	titles: Map<string, { name: string; trigger: string }>; // harness id -> name / trigger after handoff_harness revise
	candidates: Candidate[]; // the merged list this instruction chose from
	reference: Harness[]; // existing task harnesses, when pi has to author one
	awaiting: boolean; // no harness fits: pi has to call handoff_harness create (or none) first
	finalized: boolean;
	rag: RagClient;
	local: LocalStore;
}

export type Decision = "go" | "bare" | "stop";

export const NO_UI_STOP = "확인받을 UI가 없어 시작하지 않았습니다: HANDOFF_AUTO_APPROVE=1 (run.py --auto-approve)로 자동 진행합니다.";

export class Session {
	readonly pi: ExtensionAPI;
	current: Applied | undefined;
	enabled = true;
	devMode = process.env.HANDOFF_MODE === "dev";
	autoApprove = process.env.HANDOFF_AUTO_APPROVE === "1";
	dev: DevView | undefined; // developer-mode panel of the instruction being worked on
	callsSinceUpdate = 0; // tool calls since the last handoff_todo update
	nudges = 0; // mid-run reminders since the last handoff_todo update
	stopReminders = 0; // reminders before pi stops, this instruction

	constructor(pi: ExtensionAPI) {
		this.pi = pi;
	}

	/** A new instruction: nothing applied yet. */
	reset(ctx: ExtensionContext): void {
		this.current = undefined;
		this.callsSinceUpdate = this.nudges = this.stopReminders = 0;
		ctx.ui.setWidget("handoff-todo", undefined);
	}

	/** Shown to the user in both modes: a notification, or stderr without a UI. */
	print(ctx: ExtensionContext, lines: string[], type: "info" | "warning" = "info"): void {
		if (ctx.hasUI) ctx.ui.notify(lines.join("\n"), type);
		else console.error(lines.map((l) => `[handoff] ${l}`).join("\n"));
	}

	/** A diff report, colored in the UI or on a terminal. */
	printDiff(ctx: ExtensionContext, title: string, lines: DiffLine[], type: "info" | "warning" = "info"): void {
		this.print(ctx, [title, ...paint(lines, ctx.hasUI || process.stderr.isTTY === true)], type);
	}

	/** The TODO widget; in developer mode the dev panel shows it (with tool-call counts) instead. */
	showTodo(ctx: ExtensionContext): void {
		if (!ctx.hasUI || this.dev) return;
		const todo = this.current?.todo;
		ctx.ui.setWidget("handoff-todo", todo?.items.length ? todo.forUser(false) : undefined);
	}

	/** Apply the harness? HANDOFF_AUTO_APPROVE: yes; otherwise the user decides; no UI to ask: do not start. */
	async approval(ctx: ExtensionContext, question: string): Promise<Decision> {
		if (this.autoApprove) return "go";
		if (!ctx.hasUI) return "stop";
		const GO = "이 하네스로 진행";
		const BARE = "하네스 없이 진행";
		const choice = await ctx.ui.select(question, [GO, BARE, "시작하지 않음"]);
		return choice === GO ? "go" : choice === BARE ? "bare" : "stop";
	}

	howApproved(ctx: ExtensionContext): string {
		return this.autoApprove ? "자동 (HANDOFF_AUTO_APPROVE)" : ctx.hasUI ? "사용자 선택" : "UI 없음";
	}

	/** Where a harness came from, for the report. */
	label(applied: Applied): (h: Harness) => string {
		return (h) => {
			const o = applied.origin.get(h);
			const cat = ` · 카테고리 ${categoryOf(h)}`;
			if (o === "new") return `${cat} · 이번에 pi가 작성`;
			if (o === "local") {
				const u = applied.local.usage(h.id);
				return `${cat} · 로컬 (사용 ${u.uses}회${u.published ? ", 프로젝트에 올림" : ""})`;
			}
			return `${cat} · 프로젝트`;
		};
	}

	async missingPrograms(names: string[], cwd: string): Promise<Set<string>> {
		const safe = names.filter((n) => /^[\w.+-]+$/.test(n));
		const script = 'for b in "$@"; do command -v "$b" >/dev/null 2>&1 || echo "$b"; done';
		const r = await this.pi.exec("sh", ["-c", script, "sh", ...safe], { cwd, timeout: 10000 });
		return new Set(r.stdout.split("\n").map((s) => s.trim()).filter(Boolean));
	}
}
