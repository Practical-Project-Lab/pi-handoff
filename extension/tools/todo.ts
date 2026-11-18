/** handoff_todo: pi's progress on the harness procedure (start / done + detail / skip + reason / add / view). */

import { StringEnum } from "@mariozechner/pi-ai";
import { Type } from "typebox";
import type { Session } from "../session.ts";
import { reply } from "./reply.ts";

export function registerTodoTool(s: Session): void {
	s.pi.registerTool({
		name: "handoff_todo",
		label: "Handoff TODO",
		description:
			"Update the handoff TODO: this task's harness procedure, listed with ids. " +
			"start = working on it now, done = finished (detail: what was actually done in this step this time), skip = not part of this instruction (reason required), " +
			"add = a step title this kind of task needs that the list lacks (after: put it after that id), view = current list.",
		promptSnippet: "Track progress on the handoff TODO (the procedure of this task)",
		promptGuidelines: [
			"When a handoff TODO is in the system prompt, mark each step with handoff_todo as you go (start, done with detail, or skip with a reason), in the same response as the real tool calls.",
		],
		parameters: Type.Object({
			op: StringEnum(["start", "done", "skip", "add", "view"] as const),
			ids: Type.Optional(Type.Array(Type.Number(), { description: "Item ids (start / done / skip)" })),
			detail: Type.Optional(Type.String({ description: "done: what this step did this time (files, commands, results)" })),
			reason: Type.Optional(Type.String({ description: "skip: why the step is not part of this instruction" })),
			text: Type.Optional(Type.String({ description: "add: the new step's title" })),
			after: Type.Optional(Type.Number({ description: "add: put it after this item id" })),
			kind: Type.Optional(Type.String({ description: "add: its step kind" })),
		}),
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			const applied = s.current;
			if (!applied?.todo.items.length) return reply("이번 지시에는 handoff TODO가 없다.");
			const primary = applied.checked.harnesses.find((h) => h.scope === "task")?.id;
			const error = applied.todo.update(params.op, params, primary);
			if (!error) s.callsSinceUpdate = s.nudges = 0;
			s.showTodo(ctx);
			const ids = (params.ids ?? []).join(",");
			s.dev?.todoUpdate(`TODO ${params.op} ${ids}${params.text ? ` "${params.text}"` : ""}${params.detail ? ` — ${params.detail.slice(0, 80)}` : ""}${error ? ` ✗ ${error}` : ""}`);
			return reply(`${error ? `오류: ${error}\n` : ""}${applied.todo.forModel()}`);
		},
	});
}
