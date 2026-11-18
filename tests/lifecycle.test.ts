import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { authorHarness } from "../extension/author.ts";
import { candidates, PUBLISH_AFTER } from "../extension/catalog.ts";
import type { Harness } from "../extension/harness.ts";
import { type Decision, finalize, isModified, type Used } from "../extension/lifecycle.ts";
import { ragClient } from "../extension/rag.ts";
import { LocalStore } from "../extension/store.ts";
import { HarnessTodo } from "../extension/todo.ts";
import { harness, type MockRag, startMockRag } from "./mock-rag.ts";

const now = new Date("2026-11-18T00:00:00Z");
const W = "/work/p";

let mock: MockRag;
before(async () => {
	mock = await startMockRag();
});
after(() => mock.close());

function setup() {
	mock.harnesses.clear();
	mock.runs.length = 0;
	mock.publishes.length = 0;
	mock.episodes.length = 0;
	mock.down = false;
	return { local: new LocalStore(join(mkdtempSync(join(tmpdir(), "handoff-")), "harnesses")), rag: ragClient(mock.url) };
}

const dl = (over: Partial<Harness> = {}) =>
	harness("c-dl", {
		name: "딥러닝 코드 수정 및 실험",
		category: "딥러닝 실험",
		procedure: [
			["프로젝트 폴더 확인 및 수정할 부분 확정", "코드 읽기"],
			["코드 수정", "코드 수정"],
			["실험", "학습 실행"],
			["결과 보고서 작성", "문서 갱신"],
		].map(([step, kind]) => ({ step, kind, capability: step, core: true, support: "3/3" })),
		rules: [{ id: "R1", kind: "prohibition", rule: "GPU 0번은 쓰지 않는다", condition: "학습할 때", evidence: ["s#1"], exceptions: [], superseded_by: null }],
		evidence: ["s#1"],
		...over,
	});

// ---- authoring (handoff_harness create) -----------------------------------------------------------------------------------

test("create: an existing category or an explicitly new one; titles kept, unknown step kinds dropped, rules need a situation", () => {
	const categories = ["딥러닝 실험"];
	const base = { name: "논문 그림 그리기", trigger: "실험 결과로 그림을 그리는 지시", steps: [{ title: "결과 파일 확인", kind: "결과 확인" }, { title: "그림 그리기", kind: "그리기" }] };
	assert.match((authorHarness({ ...base, category: "그림" }, { project: "p", workdir: W, now, categories }) as { error: string }).error, /없는 카테고리/);
	assert.match((authorHarness({ ...base, category: "딥러닝 실험", new_category: true }, { project: "p", workdir: W, now, categories }) as { error: string }).error, /이미 있는/);
	const made = authorHarness(
		{ ...base, category: "그림", new_category: true, rules: [{ kind: "requirement", rule: "그림은 tmp/에 둔다", condition: "그림을 저장할 때" }, { kind: "requirement", rule: "상황 없음" }] },
		{ project: "p", workdir: W, now, categories },
	);
	assert.ok("harness" in made);
	const h = made.harness;
	assert.equal(h.category, "그림");
	assert.deepEqual(h.procedure.map((s) => [s.step, s.kind, s.support]), [["결과 파일 확인", "결과 확인", "0/0"], ["그림 그리기", undefined, "0/0"]]);
	assert.deepEqual(h.rules.map((r) => [r.id, r.rule, r.condition]), [["R1", "그림은 tmp/에 둔다", "그림을 저장할 때"]]);
	assert.equal(made.notes.length, 2);
	assert.equal(h.source, "local");
});

// ---- run end ---------------------------------------------------------------------------------------------------------------

function run(h: Harness, edit?: (todo: HarnessTodo) => void): Used {
	const todo = new HarnessTodo([]);
	todo.addHarness(h.id, h.name, h.procedure);
	todo.update("done", { ids: [2], detail: "models/merged/modeling.py의 attention mask 수정" }, h.id);
	todo.observe("bash", { command: "CUDA_VISIBLE_DEVICES=1 python train.py seed=245" });
	edit?.(todo);
	return { harness: h, origin: "rag", steps: todo.stepsOf(h.id), rules: h.rules, run: todo.runSteps(h.id) };
}
const never = async (): Promise<Decision> => assert.fail("titles and rules did not change: no reclassification");
const deps = (x: ReturnType<typeof setup>, over: Partial<Parameters<typeof finalize>[1]> = {}) => ({
	instruction: "울산 seed 245로 attention mask 고치고 학습해",
	project: "p",
	workdir: W,
	now,
	rag: x.rag,
	local: x.local,
	siblings: [],
	categories: ["딥러닝 실험"],
	decide: never,
	...over,
});

test("details change every run, the harness does not: details go to the rag server, no reclassification", async () => {
	const x = setup();
	const u = run(dl());
	assert.equal(isModified(u), false);
	const out = await finalize(u, deps(x));
	assert.equal(out.action, "kept");
	assert.equal(mock.runs.length, 1);
	const r = mock.runs[0];
	assert.equal(r.modified, false);
	assert.equal(r.category, "딥러닝 실험");
	assert.deepEqual(r.steps[1], { title: "코드 수정", kind: "코드 수정", status: "done", detail: "models/merged/modeling.py의 attention mask 수정", calls: [] });
	assert.deepEqual(r.steps[2].calls, ["CUDA_VISIBLE_DEVICES=1 python train.py seed=245"]); // the run's commands, per step
	assert.equal(x.local.list().length, 0); // a rag harness used as it is: nothing stored locally, no use counted
});

test("skipping a step is this run's detail, not a change of the harness", async () => {
	const x = setup();
	const u = run(dl(), (todo) => todo.update("skip", { ids: [4], reason: "보고서는 필요 없다고 함" }, "c-dl"));
	assert.equal(isModified(u), false);
	assert.equal((await finalize(u, deps(x))).action, "kept");
});

test("a renamed harness (handoff_harness revise name) is a change; an update keeps the id and takes the new name", async () => {
	const x = setup();
	const u = { ...run(dl()), name: "딥러닝 코드 수정·실험·경고 분석" };
	assert.equal(isModified(u), true);
	const out = await finalize(u, deps(x, { decide: async () => ({ decision: "update", target: "c-dl", reason: "앞으로 계속" }) }));
	assert.deepEqual([out.saved?.id, out.saved?.version, out.saved?.name], ["c-dl", 2, "딥러닝 코드 수정·실험·경고 분석"]);
});

test("a harness pi authored and did not change is saved in the category it chose, and counted", async () => {
	const x = setup();
	const h = dl({ id: "a-1", category: "그림", source: "local" });
	const out = await finalize({ ...run(h), origin: "new" }, deps(x));
	assert.equal(out.action, "saved");
	assert.deepEqual(x.local.list().map((s) => [s.id, s.category]), [["a-1", "그림"]]);
	assert.equal(x.local.usage("a-1").uses, 1);
});

test("a step added during the run → classified again; a lasting change updates the harness (rag one: same id, next version, locally)", async () => {
	const x = setup();
	mock.harnesses.set("c-dl", dl());
	mock.episodes.push({ episode_id: "s#1", source: { agent: "omp" }, messages: { L1: { request: "학습 전에 항상 커밋해" }, L3: { items: [] } } });
	let seen = "";
	const u = run(dl(), (todo) => todo.update("add", { text: "실험 전 커밋", after: 2, kind: "커밋" }, "c-dl"));
	assert.equal(isModified(u), true);
	const out = await finalize(u, deps(x, { siblings: [dl()], decide: async (t) => ((seen = t), { decision: "update", target: "c-dl", reason: "사용자가 항상 커밋하라고 했다" }) }));
	assert.match(seen, /바뀐 단계: 프로젝트 폴더 확인 및 수정할 부분 확정 → 코드 수정 → 실험 전 커밋 → 실험/);
	assert.match(seen, /에피소드 s#1: 학습 전에 항상 커밋해/); // the category's harness's evidence episodes are looked at
	assert.equal(out.action, "update");
	assert.equal(out.saved?.id, "c-dl");
	assert.equal(out.saved?.version, 2);
	assert.deepEqual((await candidates(x.rag, x.local, {})).list.map((c) => `${c.id}:${c.origin}:${c.version}`), ["c-dl:local:2"]);
	assert.equal(mock.runs[0].modified, true);
});

test("a change only for this kind of situation → one more harness in the same category", async () => {
	const x = setup();
	const u = run(dl(), (todo) => todo.replaceSteps("c-dl", [...dl().procedure.slice(0, 3)]));
	const out = await finalize(u, deps(x, { siblings: [dl()], decide: async () => ({ decision: "variant", name: "딥러닝 코드 수정 및 실험 (보고서 없음)", trigger: "결과 수치만 묻는 실험", reason: "이번 지시만 보고서가 필요 없었다" }) }));
	assert.equal(out.action, "variant");
	const saved = x.local.get(out.saved?.id ?? "");
	assert.equal(saved?.category, "딥러닝 실험");
	assert.notEqual(saved?.id, "c-dl");
	assert.deepEqual(saved?.procedure.map((s) => s.step), ["프로젝트 폴더 확인 및 수정할 부분 확정", "코드 수정", "실험"]);
	assert.equal(x.local.usage(saved?.id ?? "").uses, 1);
});

test("not this category's work → a new category; a 'new' category that already exists falls back to another harness in this one", async () => {
	const x = setup();
	const changed = run(dl(), (todo) => todo.update("add", { text: "논문 표 갱신" }, "c-dl"));
	const fresh = await finalize(changed, deps(x, { decide: async () => ({ decision: "new_category", category: "논문 작성", name: "실험 + 논문 표", reason: "논문 작업" }) }));
	assert.equal(fresh.action, "new_category");
	assert.equal(fresh.saved?.category, "논문 작성");
	const clash = await finalize(changed, deps(x, { decide: async () => ({ decision: "new_category", category: "딥러닝 실험", reason: "?" }) }));
	assert.equal(clash.action, "variant");
	assert.equal(clash.saved?.category, "딥러닝 실험");
});

test("a changed rule is a change; the rag server being down loses the details but not the harness", async () => {
	const x = setup();
	mock.down = true;
	const u = { ...run(dl()), rules: [] };
	assert.equal(isModified(u), true);
	const out = await finalize(u, deps(x, { decide: async () => ({ decision: "variant", reason: "이번엔 GPU 제한 없음" }) }));
	assert.ok(out.lines.some((l) => l.includes("저장하지 못함")));
	assert.equal(out.action, "variant");
	assert.equal(x.local.list().length, 1);
});

test(`local harnesses saved at run end count uses and reach the rag server at ${PUBLISH_AFTER}`, async () => {
	const x = setup();
	const h = dl({ id: "a-1", source: "local" });
	await finalize({ ...run(h), origin: "new" }, deps(x));
	for (let i = 1; i < PUBLISH_AFTER; i++) await finalize({ ...run(h), origin: "local" }, deps(x));
	assert.equal(mock.publishes.length, 1);
	assert.equal(mock.publishes[0].uses, PUBLISH_AFTER);
	assert.equal(mock.runs.length, PUBLISH_AFTER);
	const listed = await x.rag.runs("a-1", 3);
	assert.equal(listed.length, 3); // details can be looked up per harness (handoff_details)
});
