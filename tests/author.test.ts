import assert from "node:assert/strict";
import { test } from "node:test";
import { authorHarness } from "../extension/harness/author.ts";

const now = new Date("2026-11-18T00:00:00Z");
const opts = { project: "p", workdir: "/work/p", now, categories: ["딥러닝 실험"] };
const base = { name: "논문 그림 그리기", trigger: "실험 결과로 그림을 그리는 지시", steps: [{ title: "결과 파일 확인", kind: "결과 확인" }, { title: "그림 그리기", kind: "그리기" }] };

test("create: the category is an existing one, or a new one said so explicitly", () => {
	assert.match((authorHarness({ ...base, category: "그림" }, opts) as { error: string }).error, /없는 카테고리/);
	assert.match((authorHarness({ ...base, category: "딥러닝 실험", new_category: true }, opts) as { error: string }).error, /이미 있는/);
	assert.match((authorHarness({ ...base, category: "그림", new_category: true, steps: [] }, opts) as { error: string }).error, /steps가 비어/);
});

test("create: step titles kept in order, unknown step kinds dropped, rules need the situation they apply in", () => {
	const made = authorHarness(
		{ ...base, category: "그림", new_category: true, rules: [{ kind: "requirement", rule: "그림은 tmp/에 둔다", condition: "그림을 저장할 때" }, { kind: "requirement", rule: "상황 없음" }] },
		opts,
	);
	assert.ok("harness" in made);
	const h = made.harness;
	assert.equal(h.category, "그림");
	assert.deepEqual(h.procedure.map((s) => [s.step, s.kind, s.support]), [["결과 파일 확인", "결과 확인", "0/0"], ["그림 그리기", undefined, "0/0"]]);
	assert.deepEqual(h.rules.map((r) => [r.id, r.rule, r.condition]), [["R1", "그림은 tmp/에 둔다", "그림을 저장할 때"]]);
	assert.equal(made.notes.length, 2);
	assert.deepEqual([h.format, h.status, h.source, h.recorded_with], ["handoff.harness/v1", "approved", "local", "pi"]);
	assert.match(h.id, /^a-[0-9a-f]{8}$/);
});
