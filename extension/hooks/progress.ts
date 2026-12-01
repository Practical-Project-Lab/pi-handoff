/**
 * While pi works:
 *   tool_call    before the harness exists only the handoff tools run; after, each call is counted on the TODO
 *   tool_result  12 tool calls without a TODO update and items open → a reminder on that result (2 per update)
 *   turn_end     pi's last answer with no harness authored or TODO items open → a follow-up reminder (2 per instruction)
 */

import { reminder } from "../run/prompt.ts";
import type { Session } from "../session.ts";

const NUDGE_AFTER = 12;
const MAX_NUDGES = 2;
const MAX_STOP_REMINDERS = 2;
const BEFORE_HARNESS: Record<string, true> = { handoff_harness: true, handoff_episodes: true, handoff_details: true, handoff_ask: true };

export function registerProgressHooks(s: Session): void {
	const { pi } = s;

	pi.on("tool_call", async (event) => {
		const applied = s.current;
		if (!applied) return;
		if (applied.awaiting && !Object.hasOwn(BEFORE_HARNESS, event.toolName)) {
			s.dev?.stage(`⛔ ${event.toolName} 막음: 하네스 작성 전`);
			return { block: true, reason: "먼저 handoff_harness를 op: create로 호출해 이 작업의 하네스를 작성한다 (절차가 필요 없는 지시면 op: none)." };
		}
		if (event.toolName.startsWith("handoff_")) return;
		s.callsSinceUpdate++;
		const step = applied.todo.observe(event.toolName, event.input); // counted in every mode, shown only in developer mode
		s.dev?.toolCall(event.toolName, step);
	});

	pi.on("tool_result", async (event) => {
		const applied = s.current;
		if (!applied || event.toolName.startsWith("handoff_") || s.callsSinceUpdate < NUDGE_AFTER || s.nudges >= MAX_NUDGES) return;
		const open = applied.todo.open().length;
		if (!open) return;
		s.nudges++;
		s.callsSinceUpdate = 0;
		s.dev?.stage(`⟳ 작업 중 리마인더 ${s.nudges}/${MAX_NUDGES}: TODO ${open}개 열림`);
		const note = reminder(`handoff TODO 항목 ${open}개가 아직 열려 있다. 마지막 handoff_todo 갱신 뒤 끝낸 단계가 있으면 지금 done과 detail로 표시하고, 아니면 계속 진행한다.`);
		return { content: [...event.content, { type: "text" as const, text: note }] };
	});

	pi.on("turn_end", async (event) => {
		const applied = s.current;
		const msg = event.message;
		if (!applied || !("role" in msg) || msg.role !== "assistant") return;
		if (msg.stopReason === "aborted" || msg.stopReason === "error" || msg.content.some((c) => c.type === "toolCall")) return;
		const open = applied.todo.open();
		if ((!applied.awaiting && !open.length) || s.stopReminders >= MAX_STOP_REMINDERS) return;
		const said = msg.content.flatMap((c) => (c.type === "text" ? [c.text] : [])).join("").trim();
		if (/[?？]$/.test(said)) return; // waiting for the user's answer
		s.stopReminders++;
		s.dev?.stage(`⟳ 종료 전 리마인더 ${s.stopReminders}/${MAX_STOP_REMINDERS}: ${applied.awaiting ? "하네스 미작성" : `TODO ${open.length}개 열림`}`);
		const body = applied.awaiting
			? "이 지시의 handoff 하네스를 아직 작성하지 않았다. handoff_harness를 op: create로 호출해 작성하고 그 절차대로 진행하거나, 절차가 필요 없는 지시였으면 op: none과 이유로 표시한다. 그다음 사용자에게 줄 최종 답변을 다시 쓴다."
			: `handoff TODO에 끝나지 않은 항목 ${open.length}개가 있다:\n${open.map((i) => `${i.id}. ${i.step.step}`).join("\n")}\n수행했으면 handoff_todo done과 detail, 아직이면 계속 진행하고, 이번 지시에 해당하지 않으면 handoff_todo skip과 이유로 표시한다. 다른 방식으로 대체하지 않는다. 그다음 사용자에게 줄 최종 답변을 다시 쓴다.`;
		pi.sendMessage({ customType: "handoff-todo-reminder", content: reminder(body), display: false }, { deliverAs: "followUp" });
	});
}
