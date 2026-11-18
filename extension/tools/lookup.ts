/**
 * Lookups on the rag server, for pi to use when it wants:
 *   handoff_episodes  past episodes of the project (search, or one by id)
 *   handoff_details   a harness's past run details (what each step did)
 */

import { Type } from "typebox";
import { stepSequence } from "../harness/steps.ts";
import type { Session } from "../session.ts";
import { reply } from "./reply.ts";

const mark = (status: string) => (status === "done" ? "✓" : status === "skipped" ? "–" : "○");

export function registerLookupTools(s: Session): void {
	s.pi.registerTool({
		name: "handoff_episodes",
		label: "Handoff Episodes",
		description: "Look at this project's past episodes (a user instruction and the steps the agent took) on the rag server: query = search, id = one episode.",
		promptSnippet: "Look up past episodes of this project",
		parameters: Type.Object({ query: Type.Optional(Type.String()), id: Type.Optional(Type.String()) }),
		async execute(_toolCallId, params, signal) {
			const applied = s.current;
			if (!applied) return reply("이번 지시에는 handoff가 없다.");
			try {
				if (params.id) {
					const ep = await applied.rag.episode(params.id, signal);
					if (!ep) return reply(`없는 에피소드: ${params.id}`);
					const calls = ep.calls.slice(0, 20).map((c) => `  - ${c.tool} ${JSON.stringify(c.input).slice(0, 160)}`);
					return reply([`${ep.id} 사용자: ${ep.request.slice(0, 1000)}`, `단계: ${stepSequence(ep.agent, ep.calls).join(" → ")}`, "도구 호출:", ...calls].join("\n"));
				}
				if (!params.query) return reply("query나 id가 필요하다.");
				const eps = await applied.rag.search(params.query, 5, signal);
				return reply(eps.map((e) => `- ${e.id} 사용자: ${e.request.replace(/\s+/g, " ").slice(0, 200)}\n  단계: ${stepSequence(e.agent, e.calls).join(" → ")}`).join("\n") || "결과 없음");
			} catch (e) {
				return reply(`rag 서버 오류: ${(e as Error).message}`);
			}
		},
	});

	s.pi.registerTool({
		name: "handoff_details",
		label: "Handoff Details",
		description: "Look at a harness's past run details on the rag server: the instruction of each run and what each step did.",
		promptSnippet: "Look up what a handoff harness's steps did in past runs",
		parameters: Type.Object({ harness_id: Type.String(), limit: Type.Optional(Type.Number()) }),
		async execute(_toolCallId, params, signal) {
			const applied = s.current;
			if (!applied) return reply("이번 지시에는 handoff가 없다.");
			try {
				const runs = await applied.rag.runs(params.harness_id, params.limit ?? 5, signal);
				const lines = runs.map((r) =>
					[`- ${r.at} ${r.instruction.slice(0, 200)}`, ...r.steps.map((x) => `  ${mark(x.status)} ${x.title}${x.detail ? `: ${x.detail}` : ""}${x.reason ? ` (건너뜀: ${x.reason})` : ""}`)].join("\n"),
				);
				return reply(lines.join("\n") || "실행 기록 없음");
			} catch (e) {
				return reply(`rag 서버 오류: ${(e as Error).message}`);
			}
		},
	});
}
