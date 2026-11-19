/** What is appended to pi's system prompt for the instruction: rules, done criteria, the TODO or the authoring guide. */

import { referenceText, STEP_KINDS } from "../harness/author.ts";
import { categoryOf, type Harness } from "../harness/format.ts";
import type { Applied } from "../session.ts";

export const TODO_GUIDE =
	"이 작업의 하네스 절차로 만든 목록이다. 사용자 화면에도 진행 상태와 함께 보인다. 순서대로 진행하며 `handoff_todo`로 갱신한다: 단계를 시작할 때 start, 끝나면 done과 detail(이 단계에서 이번에 실제로 한 일: 고친 파일, 실행한 명령, 결과를 한두 문장), 이번 지시에 해당하지 않으면 skip과 이유. 갱신은 실제 작업 도구 호출과 같은 응답에서 한다. " +
	"단계 제목은 이 작업 종류에 계속 쓰는 절차다. 이번 작업에 필요한 단계가 없으면 add로 넣고, 단계나 규칙 자체를 바꿔야 하면 handoff_harness revise로 바꾼다. 바뀐 하네스는 작업이 끝난 뒤 다시 분류된다.";

export const reminder = (text: string) => `<system-reminder>\n${text}\n</system-reminder>`;

/** The harness's rules as the run has them, minus the ones the applicability check excluded for this instruction. */
export function renderRules(applied: Applied, h: Harness): string[] {
	const excluded = new Set(applied.checked.rules.filter((r) => r.harness === h && r.exclude).map((r) => r.rule));
	const kept = (applied.rules.get(h.id) ?? []).filter((r) => !excluded.has(r));
	if (!kept.length) return [];
	const lines = ["### 규칙"];
	for (const r of kept) {
		lines.push(`- ${r.kind === "prohibition" ? "금지" : "필수"}: ${r.rule}${r.condition ? ` (적용: ${r.condition})` : ""}${r.example ? ` 예: ${r.example}` : ""}`);
		for (const e of r.exceptions.filter((x) => x.active)) lines.push(`  - 현재 유효한 예외: ${e.allow}${e.until ? ` (${e.until}까지)` : ""}`);
	}
	return lines;
}

function authorGuide(applied: Applied): string[] {
	const categories = [...new Set(applied.reference.map(categoryOf))];
	return [
		"",
		"# 하네스 작성 (handoff)",
		"이 지시에 맞는 하네스가 없다. 다른 도구를 쓰기 전에 `handoff_harness`를 op: create로 호출해 이 작업의 하네스를 작성한다(omp의 todo처럼 이 지시를 어떤 단계로, 어떤 순서로 할지). 작성하면 그 단계가 handoff TODO가 되고, 그때부터 다른 도구를 쓸 수 있다.",
		"- category: 아래 기존 카테고리 중 같은 작업 종류가 있으면 그 이름, 없으면 새 이름과 new_category: true.",
		"- name, trigger: 이번 지시 하나가 아니라 같은 종류의 지시 전체에 쓸 이름과 적용 조건. category도 작업 종류(예: 오류 해결, API 기능 추가)로 짓는다.",
		"- steps: 단계 제목을 순서대로. 제목은 다음에도 쓸 절차(예: 프로젝트 폴더 확인 및 수정할 부분 확정 → 코드 수정 → 실험 → 결과 보고서 작성)이고, 이번에 고칠 파일 같은 세부는 넣지 않는다(세부는 작업 중 done의 detail). 각 단계의 kind는 맞는 것이 있으면 단계 종류 중 하나, core는 이 작업 종류에서 빠지면 안 되는 단계.",
		"- rules: 사용자가 지시에서 말한, 같은 종류의 작업에 계속 적용할 금지·필수 규칙만, 적용 상황(condition)과 함께. 이번 지시에만 해당하는 요구는 규칙이 아니다. 없으면 빈 배열.",
		"- done_when: 같은 종류의 작업 전체에 쓸 완료 조건(예: 같은 명령으로 테스트가 통과한다). 이번 지시의 파일·값 같은 세부는 넣지 않는다.",
		"- 기존 하네스를 참고한다. 필요하면 handoff_episodes(과거 에피소드), handoff_details(하네스의 실행 디테일)로 볼 수 있다. 꼭 볼 필요는 없다.",
		"- 절차가 필요 없는 지시(단순한 질문, 한 줄 답)면 op: none과 reason.",
		`단계 종류: ${STEP_KINDS}`,
		`기존 카테고리: ${categories.join(", ") || "없음"}`,
		"기존 하네스:",
		...(applied.reference.length ? referenceText(applied.reference) : ["(없음)"]),
	];
}

export function render(applied: Applied): string {
	const lines = ["# 작업 방식 (handoff: 이 사용자의 작업 하네스, 이번 지시에 맞게 확인됨)"];
	for (const h of applied.checked.harnesses) {
		if (h.scope === "global") {
			lines.push("", "## 전역 규칙", ...renderRules(applied, h));
			continue;
		}
		lines.push("", `## ${h.name} (v${h.version}, 카테고리 ${categoryOf(h)})`, `적용 조건: ${h.trigger.slice(0, 200)}`);
		for (const l of h.loops ?? []) lines.push(`- 절차 반복: ${l.from} → ${l.to}`);
		lines.push(...renderRules(applied, h));
		if (h.done_when.length) lines.push("### 완료 조건", ...h.done_when.map((d) => `- ${d}`));
		for (const c of h.clarifications ?? []) lines.push(`- 보충(${c.question.slice(0, 60)}): ${[...c.steps, ...c.rules].join("; ")}`);
	}
	if (applied.awaiting) lines.push(...authorGuide(applied));
	if (applied.todo.items.length) lines.push("", "# 작업 목록 (handoff TODO)", TODO_GUIDE, applied.todo.forModel());
	lines.push(
		"",
		"# 규칙과 이번 지시",
		"위 규칙은 과거 대화에서 사용자가 정한 작업 방식이다. 이번 지시가 명시적으로 요구한 일을 규칙이 막는 것처럼 보이면, 규칙이 생긴 상황과 지금 상황이 같은지 먼저 본다. 상황이 다르면 지시대로 한다.",
		"",
		"# 막혔을 때",
		"위 규칙이나 핵심 단계를 이 환경에서 지킬 수 없을 때, 또는 작업 방식으로 판단할 수 없는 결정이 필요할 때만 다른 방식으로 바꾸지 말고 `handoff_ask` 도구로 질문하고, 받은 답에 따라 계속한다. 규칙과 무관한 구현 수단(라이브러리, 스크립트 작성 방법 등)은 환경에 맞게 골라 작업을 끝낸다.",
	);
	return lines.join("\n");
}
