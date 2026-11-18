/** handoff_ask: pi asks the user when a rule or core step cannot be followed here, instead of switching methods. */

import { Type } from "typebox";
import type { Session } from "../session.ts";
import { reply } from "./reply.ts";

export function registerAskTool(s: Session): void {
	s.pi.registerTool({
		name: "handoff_ask",
		label: "Handoff Ask",
		description:
			"Ask the user how they want this kind of task done when the handoff work method in the system prompt does not decide it, " +
			"or when one of its rules or core steps cannot be followed here.",
		promptSnippet: "Ask the user's established way of doing this task",
		promptGuidelines: ["Use handoff_ask instead of switching to a different method when a handoff rule or core step cannot be followed here."],
		parameters: Type.Object({ question: Type.String({ description: "One concrete question" }) }),
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			if (!ctx.hasUI) return reply("사용자에게 물을 수 없다. 작업을 멈추고 이 질문을 최종 답변에 남긴다.");
			const answer = await ctx.ui.input(`handoff: ${params.question}`, "답을 입력하세요");
			return reply(answer ? `사용자 답: ${answer}` : "사용자가 답하지 않았다. 작업을 멈추고 질문을 최종 답변에 남긴다.");
		},
	});
}
