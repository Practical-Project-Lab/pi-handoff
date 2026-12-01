import assert from "node:assert/strict";
import { test } from "node:test";
import { stepSequence } from "../extension/harness/steps.ts";
import { HarnessTodo } from "../extension/run/todo.ts";

test("document and Spec operations count toward harness work without declaring the task completed", () => {
	const todo = new HarnessTodo([]);
	todo.addHarness("a", "기능 작업", [
		{ step: "근거 확인", kind: "코드 읽기", core: true, capability: "read", support: "1/1" },
		{ step: "문서와 Spec 반영", kind: "문서 갱신", core: true, capability: "write", support: "1/1" },
		{ step: "상태 확인", kind: "결과 확인", core: true, capability: "check", support: "1/1" },
	]);
	todo.observe("document_prepare", { question: "함수 동작" });
	todo.observe("spec_surface", { file: "orders.py" });
	todo.observe("document_complete", { session_id: "prepared", markdown: "# 문서" });
	todo.observe("spec_apply", { indices: [0] });
	todo.observe("spec_status", {});
	assert.deepEqual(todo.items.map((item) => ({ runs: item.runs, status: item.status })), [
		{ runs: 2, status: "pending" }, { runs: 2, status: "pending" }, { runs: 1, status: "pending" },
	]);
	assert.deepEqual(todo.items[0].calls, ["orders.py"]);
	assert.deepEqual([...todo.outside], []);
});

test("past Pi episodes expose document/spec work as procedure stages rather than dropping those calls", () => {
	assert.deepEqual(stepSequence("pi", [
		{ tool: "spec_query", input: { instruction: "order" } },
		{ tool: "spec_verify", input: { proposals: [] } },
		{ tool: "document_complete", input: { session_id: "ready", markdown: "# Order" } },
		{ tool: "spec_apply", input: { indices: [0] } },
		{ tool: "spec_status", input: {} },
	]), ["코드 읽기", "문서 갱신", "결과 확인"]);
});
