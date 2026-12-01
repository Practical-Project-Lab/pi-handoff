import assert from "node:assert/strict";
import { test } from "node:test";
import { checkEnvironment } from "../extension/pipeline/check.ts";
import { lineDiff, paint } from "../extension/ui/diff.ts";
import { reportDiff } from "../extension/ui/report.ts";
import { harness } from "./support/mock-project.ts";

test("lineDiff marks removed and added lines around the common ones", () => {
	assert.deepEqual(lineDiff(["a", "b", "c"], ["a", "x", "c", "d"]).map((l) => `${l.op}${l.text}`), [" a", "+x", "-b", " c", "+d"]);
});

test("paint: red for removed, green for added, cyan hunk headers; plain without color", () => {
	const lines = [{ op: "-" as const, text: "old" }, { op: "+" as const, text: "new" }, { op: " " as const, text: "same" }, { op: "@" as const, text: "h" }];
	assert.deepEqual(paint(lines, true), ["\x1b[31m- old\x1b[39m", "\x1b[32m+ new\x1b[39m", "  same", "\x1b[36m@@ h @@\x1b[39m"]);
	assert.deepEqual(paint(lines, false), ["- old", "+ new", "  same", "@@ h @@"]);
});

test("report: excluded steps and rules are removed, a blocked core step is changed, the rest is context", async () => {
	const h = harness("c-1", {
		procedure: [
			{ step: "코드 읽기", capability: "읽는다", core: true, support: "3/3" },
			{ step: "GPU 확인", capability: "본다", core: false, support: "1/3", binding: { kind: "shell", command: "nvidia-smi -L" } },
			{ step: "학습 실행", capability: "돌린다", core: true, support: "3/3", binding: { kind: "shell", command: "conda run -n DA python train.py" } },
		],
		rules: [
			{ id: "R1", kind: "prohibition", rule: "GPU 0번 금지", evidence: [], exceptions: [], superseded_by: null },
			{ id: "R2", kind: "requirement", rule: "로그 있으면 재실행 안 함", evidence: [], exceptions: [], superseded_by: null },
		],
	});
	const checked = await checkEnvironment([h], "/work/p", async () => new Set(["nvidia-smi", "conda"]));
	checked.rules[1].exclude = "지시: 설정을 바꾼 새 학습이다";
	const ops = reportDiff(checked)
		.filter((l) => l.op !== " " && l.op !== "=")
		.map((l) => `${l.op} ${l.text.replace(/ — .*?(?=  ←|$)/, "")}`);
	assert.deepEqual(ops, [
		"@ [작업] 작업 c-1 v1",
		"- S2 GPU 확인  ← 제외: 환경: nvidia-smi 없음",
		"- S3 [핵심] 학습 실행",
		"+ S3 [핵심] 학습 실행 ⚠ conda 없음 → 대체하지 말고 handoff_ask",
		"- R2 필수: 로그 있으면 재실행 안 함  ← 제외: 설정을 바꾼 새 학습이다",
	]);
});
