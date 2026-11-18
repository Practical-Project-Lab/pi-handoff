/**
 * handoff_harness: the harness of this instruction.
 *   create  no harness fits: pi writes one (step titles, rules, done criteria) with its category; first tool call
 *   revise  change the name, step titles or rules of the harness in use (classified again at run end)
 *   none    this instruction needs no procedure
 */

import { StringEnum } from "@mariozechner/pi-ai";
import { Type } from "typebox";
import { type AuthorInput, authorHarness, toRules, toSteps } from "../harness/author.ts";
import { categoryOf } from "../harness/format.ts";
import { STEP_NAMES } from "../harness/steps.ts";
import { renderRules, TODO_GUIDE } from "../run/prompt.ts";
import { NO_UI_STOP, type Session } from "../session.ts";
import { reply } from "./reply.ts";

export function registerHarnessTool(s: Session): void {
	s.pi.registerTool({
		name: "handoff_harness",
		label: "Handoff Harness",
		description:
			"The handoff harness of this instruction (its procedure: step titles in order, rules, done criteria). " +
			"create = no harness fits (the system prompt says so): write one, with its category; call it before any other tool. " +
			"revise = change the name, step titles or rules of the harness in use (not the per-run detail of a step). none = this instruction needs no procedure.",
		promptSnippet: "Write or revise the handoff harness (procedure) of this task",
		promptGuidelines: ["When the system prompt says no handoff harness fits, call handoff_harness with op create (or none) before any other tool."],
		parameters: Type.Object({
			op: StringEnum(["create", "revise", "none"] as const),
			category: Type.Optional(Type.String({ description: "create: an existing category name, or a new one with new_category" })),
			new_category: Type.Optional(Type.Boolean()),
			name: Type.Optional(Type.String({ description: "create / revise: the harness name (the task type it is for)" })),
			trigger: Type.Optional(Type.String({ description: "create / revise: which instructions the harness is for" })),
			steps: Type.Optional(
				Type.Array(
					Type.Object({
						title: Type.String({ description: "step title, kept across runs (no per-run details)" }),
						capability: Type.Optional(Type.String({ description: "what the step does" })),
						kind: Type.Optional(StringEnum(STEP_NAMES, { description: "which step kind the title is (system prompt: 단계 종류)" })),
						core: Type.Optional(Type.Boolean({ description: "the task type cannot skip it" })),
					}),
				),
			),
			rules: Type.Optional(
				Type.Array(Type.Object({ kind: StringEnum(["prohibition", "requirement"] as const), rule: Type.String(), condition: Type.String({ description: "the situation it applies in" }) })),
			),
			done_when: Type.Optional(Type.Array(Type.String())),
			harness_id: Type.Optional(Type.String({ description: "revise: id of the harness in use; omit for the first one" })),
			reason: Type.Optional(Type.String({ description: "none: why no procedure is needed" })),
		}),
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			const applied = s.current;
			if (!applied) return reply("이번 지시에는 handoff가 없다.");

			if (params.op === "none") {
				if (!applied.awaiting) return reply("이미 하네스가 있다. none은 하네스를 작성하기 전에만 쓴다.");
				applied.awaiting = false;
				s.dev?.stage(`하네스 없이 진행 (pi 판단): ${params.reason ?? ""}`);
				ctx.ui.setStatus("handoff", "handoff: 이번 지시는 하네스 없음");
				return reply("하네스 없이 진행한다.");
			}

			if (params.op === "create") {
				if (!applied.awaiting) return reply("이미 하네스가 있다. 바꾸려면 op: revise.");
				const categories = [...new Set(applied.candidates.map(categoryOf))];
				const made = authorHarness(params as AuthorInput, { project: applied.server.project, workdir: applied.server.root, now: new Date(), categories });
				if ("error" in made) return reply(`오류: ${made.error}`);
				const h = made.harness;
				const exists = categories.includes(categoryOf(h));
				s.print(ctx, [
					"handoff 하네스 (pi가 작성)",
					`[작업] ${h.name} · 카테고리 ${categoryOf(h)} (${exists ? "기존" : "새"})`,
					...h.procedure.map((x, i) => `  ${i + 1}. ${x.core ? "[핵심] " : ""}${x.step}${x.kind ? ` (${x.kind})` : ""}`),
					...h.rules.map((r) => `  ${r.id} ${r.kind === "prohibition" ? "금지" : "필수"}: ${r.rule} (적용: ${r.condition})`),
					...made.notes.map((n) => `  (코드가 뺀 것) ${n}`),
				]);
				const decision = await s.approval(ctx, "handoff: pi가 작성한 위 하네스로 진행할까요?");
				s.dev?.stage(`⑤ 작성한 하네스 ${h.name} [${categoryOf(h)}${exists ? "" : ", 새 카테고리"}] 진행 확인: ${decision} · ${s.howApproved(ctx)}`);
				applied.awaiting = false;
				if (decision === "stop") {
					s.print(ctx, [ctx.hasUI ? "시작하지 않았습니다." : NO_UI_STOP], "warning");
					ctx.abort();
					return reply("사용자가 시작하지 않기로 했다. 작업을 멈춘다.");
				}
				if (decision === "bare") return reply("사용자가 하네스 없이 진행하기로 했다.");
				applied.checked.harnesses.push(h);
				applied.origin.set(h, "new");
				applied.rules.set(h.id, h.rules);
				applied.todo.addHarness(h.id, h.name, h.procedure);
				ctx.ui.setStatus("handoff", `handoff: ${h.name} (작성)`);
				s.showTodo(ctx);
				s.dev?.applied(applied.todo);
				return reply(`하네스를 적용한다. 이제 다른 도구를 쓸 수 있다.\n${renderRules(applied, h).join("\n")}\n\n# handoff TODO\n${TODO_GUIDE}\n${applied.todo.forModel()}`);
			}

			// revise
			const tasks = applied.checked.harnesses.filter((h) => h.scope === "task");
			const target = tasks.find((h) => h.id === params.harness_id) ?? (params.harness_id ? undefined : tasks[0]);
			if (!target) return reply(`고칠 하네스가 없다${params.harness_id ? `: ${params.harness_id}` : ""}.`);
			const notes: string[] = [];
			if (params.steps) {
				const steps = toSteps(params.steps, notes);
				if (!steps.length) return reply("오류: steps가 비어 있다.");
				applied.todo.replaceSteps(target.id, steps);
			}
			if (params.rules) applied.rules.set(target.id, toRules(params.rules, notes));
			if (params.name?.trim() || params.trigger?.trim())
				applied.titles.set(target.id, { name: params.name?.trim() || target.name, trigger: params.trigger?.trim() || target.trigger });
			s.showTodo(ctx);
			const what = [params.name && "이름", params.steps && "단계", params.rules && "규칙"].filter(Boolean).join("·");
			s.dev?.todoUpdate(`하네스 revise ${target.name}: ${what}${notes.length ? ` (${notes.join("; ")})` : ""}`);
			return reply(`${notes.length ? `참고: ${notes.join("; ")}\n` : ""}${renderRules(applied, target).join("\n")}\n\n${applied.todo.forModel()}`);
		},
	});
}
