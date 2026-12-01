/** The run ends: details to the project's run records; each task harness kept as classified or classified again (pipeline/finalize.ts). */

import { categoryOf } from "../harness/format.ts";
import { askModel } from "../model.ts";
import { DECIDE_PROMPT, finalize, readDecision } from "../pipeline/finalize.ts";
import type { Session } from "../session.ts";
import { fetchHarnesses } from "../storage/catalog.ts";
import { type DiffLine, paint } from "../ui/diff.ts";
import { changeDiff } from "../ui/report.ts";

export function registerEndHook(s: Session): void {
	s.pi.on("agent_end", async (_event, ctx) => {
		s.dev?.finish();
		const applied = s.current;
		if (!applied || applied.finalized) return;
		applied.finalized = true;
		// pi -p tears the session down while this runs: take what is needed from ctx now
		const ui = ctx.hasUI ? ctx.ui : undefined;
		const model = { model: ctx.model, modelRegistry: ctx.modelRegistry, signal: undefined };

		if (applied.todo.items.length)
			s.pi.appendEntry("handoff-todo", {
				items: applied.todo.items.map(({ id, harnessId, step, core, status, reason, detail, runs }) => ({ id, harness: harnessId, step: step.step, core, status, reason, detail, runs })),
			});

		const used = applied.checked.harnesses.filter((h) => h.scope === "task");
		const categories = [...new Set([...applied.candidates.map(categoryOf), ...used.map(categoryOf)])];
		const lines: string[] = [];
		const diffs: DiffLine[] = [];
		for (const h of used) {
			const sameCategory = applied.candidates.filter((c) => c.scope === "task" && c.id !== h.id && categoryOf(c) === categoryOf(h));
			const siblings = (await fetchHarnesses(sameCategory, applied.rag, applied.local)).harnesses.map((x) => x.harness);
			const out = await finalize(
				{
					harness: h,
					origin: applied.origin.get(h) ?? "rag",
					...applied.titles.get(h.id),
					steps: applied.todo.stepsOf(h.id),
					rules: applied.rules.get(h.id) ?? [],
					run: applied.todo.runSteps(h.id),
				},
				{
					instruction: applied.instruction,
					project: applied.server.project,
					workdir: applied.server.root,
					now: new Date(),
					rag: applied.rag,
					local: applied.local,
					siblings,
					categories,
					decide: async (t) => readDecision(await askModel(model, DECIDE_PROMPT, t)),
				},
			);
			lines.push(...out.lines);
			if (out.change) diffs.push(...changeDiff(out.change.before, out.change.after, out.change.title));
		}
		if (!lines.length) return;
		for (const l of lines) s.dev?.stage(`⑧ ${l}`);
		const colored = ui !== undefined || process.stderr.isTTY === true;
		const all = ["handoff 작업 종료", ...lines.map((l) => `  ${l}`), ...paint(diffs, colored)];
		if (ui) ui.notify(all.join("\n"), lines.some((l) => l.includes("못함")) ? "warning" : "info");
		else console.error(all.map((l) => `[handoff] ${l}`).join("\n"));
	});
}
