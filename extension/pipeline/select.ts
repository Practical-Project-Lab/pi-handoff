/** Which task harnesses fit the instruction: one call to pi's current model over the merged list. */

import { categoryOf, type Summary } from "../harness/format.ts";
import { askModel, type ModelContext } from "../model.ts";

const SELECT_PROMPT = `사용자 지시를 아래 작업 하네스 중 해당하는 것에 매칭한다. 하네스는 카테고리(작업 종류)별로 묶여 있고, 한 카테고리에 상황이 다른 하네스가 여러 개 있을 수 있다.
- 지시의 주된 작업에 맞는 하네스 하나를 먼저 고른다. 같은 카테고리 안에서는 지시의 상황에 맞는 것을 고른다. 그 작업만으로 지시를 끝낼 수 없고 지시가 다른 종류의 작업을 별도 단계로 명시할 때만 추가로 고르며, 수행 순서대로 적는다. 결과를 보고하는 것은 모든 작업에 포함되므로 그 자체로 추가 근거가 되지 않는다.
- 어느 것도 맞지 않으면 빈 배열.
JSON만 출력: {"ids": ["..."], "reason": "..."}`;

export async function selectTasks(ctx: ModelContext, instruction: string, tasks: Summary[]): Promise<{ ids: string[]; reason: string }> {
	if (!tasks.length) return { ids: [], reason: "작업 하네스 없음" };
	const listing = tasks.map((t) => `- ${t.id} [${categoryOf(t)}]: ${t.name} — ${t.trigger.slice(0, 300)}`).join("\n");
	const answer = await askModel(ctx, SELECT_PROMPT, `작업 하네스:\n${listing}\n\n사용자 지시: ${instruction}`);
	const known = new Set(tasks.map((t) => t.id));
	const ids = Array.isArray(answer.ids) ? answer.ids.filter((id): id is string => typeof id === "string" && known.has(id)) : [];
	return { ids, reason: String(answer.reason ?? "") };
}
