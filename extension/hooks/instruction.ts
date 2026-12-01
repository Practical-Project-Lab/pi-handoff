/** A user instruction comes in: prepare its harnesses, print them, ask to proceed, and append them to the system prompt. */

import { categoryOf } from "../harness/format.ts";
import { prepare } from "../pipeline/prepare.ts";
import { clientFor, localStore, serverFor } from "../project.ts";
import { render } from "../run/prompt.ts";
import { type Applied, NO_UI_STOP, type Session } from "../session.ts";
import { DevView } from "../ui/dev.ts";
import { reportDiff } from "../ui/report.ts";

export function registerInstructionHooks(s: Session): void {
	const { pi } = s;

	pi.on("input", async (event, ctx) => {
		if (!s.enabled || event.source === "extension" || event.text.startsWith("/")) return { action: "continue" };
		s.reset(ctx);
		const server = serverFor(ctx.cwd);
		if (!server) {
			ctx.ui.setStatus("handoff", "handoff: 이 폴더의 프로젝트 없음");
			s.print(ctx, ["이 폴더의 프로젝트(하네스 폴더, agentmem)를 알 수 없어 하네스 없이 진행합니다. 프로젝트 폴더에서 python3 <pi-handoff>/run.py로 한 번 실행하면 연결됩니다."], "warning");
			return { action: "continue" };
		}
		s.dev = s.devMode ? new DevView(ctx) : undefined;
		s.dev?.start(event.text);
		s.dev?.stage(`프로젝트: ${server.project} · ${clientFor(server).where} (${server.how}) · 로컬 ${localStore(server.project).dir}`);
		ctx.ui.setStatus("handoff", "handoff: 하네스 요청 중…");

		let applied: Applied;
		try {
			applied = await prepare(s, ctx, event.text, server);
		} catch (e) {
			ctx.ui.setStatus("handoff", "handoff: 오류");
			s.dev?.stage(`✗ 오류: ${(e as Error).message}`);
			ctx.ui.notify(`하네스를 준비하지 못했습니다. 하네스 없이 진행합니다: ${(e as Error).message}`, "error");
			return { action: "continue" };
		}

		const { checked } = applied;
		const tasks = checked.harnesses.filter((h) => h.scope === "task");
		if (checked.harnesses.length) s.printDiff(ctx, "handoff 하네스", reportDiff(checked, s.label(applied)));
		if (tasks.length) {
			const decision = await s.approval(ctx, "handoff: 위 수정된 하네스로 진행할까요?");
			s.dev?.stage(`⑤ 진행 확인: ${{ go: "하네스로 진행", bare: "하네스 없이 진행", stop: "시작하지 않음" }[decision]} · ${s.howApproved(ctx)}`);
			if (decision === "stop") {
				s.print(ctx, [ctx.hasUI ? "시작하지 않았습니다." : NO_UI_STOP], "warning");
				ctx.ui.setStatus("handoff", "handoff: 시작 안 함");
				return { action: "handled" };
			}
			if (decision === "bare") {
				ctx.ui.setStatus("handoff", "handoff: 이번 지시는 하네스 없음");
				return { action: "continue" };
			}
		} else s.print(ctx, ["이 지시에 맞는 작업 하네스가 없습니다. pi가 먼저 하네스를 작성합니다."]);

		s.current = applied;
		s.dev?.stage(`⑥ TODO: ${applied.todo.items.length}개 (건너뜀 ${applied.todo.items.length - applied.todo.open().length}) → handoff TODO`);
		s.dev?.stage(`⑦ 적용: 시스템 프롬프트에 ${render(applied).length.toLocaleString()}자 추가 (/harness show)`);
		s.dev?.applied(applied.todo);
		ctx.ui.setStatus("handoff", `handoff: ${tasks.map((h) => `${h.name} v${h.version}`).join(", ") || "하네스 작성 대기"}`);
		s.showTodo(ctx);
		pi.appendEntry("handoff", {
			instruction: event.text,
			harness_dir: server.harnessDir,
			memory: server.memory?.url,
			harnesses: checked.harnesses.map((h) => ({ id: h.id, name: h.name, category: categoryOf(h), version: h.version, origin: applied.origin.get(h) })),
			excluded_rules: checked.rules.filter((r) => r.exclude).map((r) => ({ harness: r.harness.id, rule: r.rule.id, reason: r.exclude })),
			excluded_steps: checked.steps.filter((x) => x.exclude).map((x) => ({ harness: x.harness.id, step: x.step.step, reason: x.exclude })),
			blocked_steps: checked.steps.filter((x) => x.blockers.length && !x.exclude).map((x) => ({ harness: x.harness.id, step: x.step.step, blockers: x.blockers })),
		});
		return { action: "continue" };
	});

	// rendered on every agent start, so a reminder turn sees the TODO as it is now
	pi.on("before_agent_start", async (event) => {
		if (!s.current) return;
		return { systemPrompt: `${event.systemPrompt}\n\n${render(s.current)}` };
	});

	pi.on("session_shutdown", async () => {
		s.current = undefined;
	});
}
