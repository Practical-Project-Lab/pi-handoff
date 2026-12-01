import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { createServer } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";
import { ProjectHarnesses } from "../extension/storage/harnesses.ts";
import { memoryClient } from "../extension/storage/rag.ts";
import { harness } from "./support/mock-project.ts";

function project() {
	const root = mkdtempSync(join(tmpdir(), "handoff-store-"));
	return { root, store: new ProjectHarnesses(join(root, "harnesses"), join(root, "harness_state")) };
}
const write = (dir: string, name: string, value: unknown) => {
	mkdirSync(dir, { recursive: true });
	writeFileSync(join(dir, name), typeof value === "string" ? value : JSON.stringify(value));
};

test("only approved handoff.harness/v1 files are served, from sub-folders too; broken files are skipped", () => {
	const { root, store } = project();
	write(join(root, "harnesses", "team__app"), "a.json", harness("a"));
	write(join(root, "harnesses"), "g.json", harness("g", { scope: "global", name: "전역" }));
	write(join(root, "harnesses"), "draft.json", harness("draft", { status: "draft" }));
	write(join(root, "harnesses"), "other.json", { format: "something/v1", id: "x" });
	write(join(root, "harnesses"), "broken.json", "{not json");
	assert.deepEqual(store.list().map((s) => `${s.id}:${s.scope}`), ["g:global", "a:task"]);
});

test("a published harness replaces a harness-dir one only with a higher version", () => {
	const { root, store } = project();
	write(join(root, "harnesses"), "a.json", harness("a", { version: 2, name: "폴더" }));
	assert.deepEqual(store.publish(harness("a", { version: 2 }), 10), { id: "a", version: 2, stored: false, reason: "exists" });
	assert.equal(store.publish(harness("a", { version: 3, name: "올린 것" }), 10).stored, true);
	assert.equal(store.get(["a"]).harnesses[0].name, "올린 것");
});

test("get resolves rule and exception activity now, and reports missing ids", () => {
	const { root, store } = project();
	const rules = [
		{ id: "r1", kind: "requirement" as const, rule: "테스트 먼저", evidence: [], superseded_by: null,
			exceptions: [{ allow: "급할 때", until: "2000-01-01T00:00:00Z" }, { allow: "문서만", until: null }, { allow: "끝남", ended: true }] },
		{ id: "r2", kind: "prohibition" as const, rule: "force push", evidence: [], exceptions: [], superseded_by: "s#9" },
	];
	write(join(root, "harnesses"), "a.json", harness("a", { rules }));
	const got = store.get(["a", "nope"], new Date("2026-12-01T00:00:00Z"));
	assert.deepEqual(got.missing, ["nope"]);
	const [r1, r2] = got.harnesses[0].rules;
	assert.deepEqual([r1.active, r2.active], [true, false]);
	assert.deepEqual(r1.exceptions.map((e) => e.active), [false, true, false]);
});

test("run records: newest first, limited, kept per harness; bad runs and ids are rejected", () => {
	const { store } = project();
	const run = (i: number) => ({ harness_id: "a", harness_version: 1, category: "c", instruction: `지시 ${i}`, at: "t", project: { path: null }, modified: false,
		steps: [{ title: "재현", status: "done", calls: ["pytest"] }] });
	const ids = [0, 1, 2].map((i) => store.recordRun(run(i)).id);
	assert.deepEqual(store.runs("a", 2).map((r) => r.id), [ids[2], ids[1]]);
	assert.deepEqual(store.runs("b", 5), []);
	assert.throws(() => store.recordRun({ ...run(3), instruction: " " }), /INVALID_ARGUMENT/);
	assert.throws(() => store.recordRun({ ...run(3), harness_id: "../x" }), /INVALID_ARGUMENT/);
	assert.throws(() => store.recordRun({ ...run(3), steps: [{ title: "x", status: "finished", calls: [] }] }), /INVALID_ARGUMENT/);
	assert.throws(() => store.runs("../x", 1), /INVALID_ARGUMENT/);
});

test("publish rejects ids that are not file names and harnesses outside the contract", () => {
	const { store } = project();
	for (const [h, uses] of [[harness("../a"), 10], [harness("a", { scope: "global" }), 10], [harness("a", { version: 0 }), 10], [harness("a"), 1.5]] as const)
		assert.throws(() => store.publish(h, uses), /INVALID_ARGUMENT/);
});

test("agentmem episode search sends the project scope and reads L1 / L3", async () => {
	let body: Record<string, unknown> = {};
	const server = createServer((req, res) => {
		let raw = "";
		req.on("data", (c) => (raw += c));
		req.on("end", () => {
			body = JSON.parse(raw || "{}");
			res.writeHead(200, { "Content-Type": "application/json" });
			res.end(JSON.stringify({ results: [{ rank: 1, episode: { episode_id: "s#1", project: { repo_id: "team/app" }, source: { agent: "pi" },
				messages: { L1: { request: "로그인 버그", steering: ["테스트도"] }, L3: { items: [{ tool: "bash", input: { command: "pytest" } }] } } } }] }));
		});
	});
	await new Promise<void>((ok) => server.listen(0, "127.0.0.1", () => ok()));
	try {
		const url = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
		const [ep] = await memoryClient({ url, scope: "team/app" }).search("로그인", 5);
		assert.deepEqual(ep, { id: "s#1", agent: "pi", request: "로그인 버그", steering: ["테스트도"], calls: [{ tool: "bash", input: { command: "pytest" } }] });
		assert.equal(body.scope, "team/app");
		assert.deepEqual(body.filters, { repo_id: "team/app" });
	} finally {
		server.close();
	}
});

test("a harness file missing required fields is skipped; the others are still listed", () => {
	const { root, store } = project();
	write(join(root, "harnesses"), "ok.json", harness("ok"));
	const { name: _, ...noName } = harness("noname");
	write(join(root, "harnesses"), "noname.json", noName);
	write(join(root, "harnesses"), "badscope.json", harness("badscope", { scope: "everything" as never }));
	write(join(root, "harnesses"), "norules.json", { ...harness("norules"), rules: "none" });
	assert.deepEqual(store.list().map((s) => s.id), ["ok"]);
	assert.deepEqual(store.get(["ok", "noname"]).missing, ["noname"]);
});

test("agentmem episodes of another project are never returned, by search or by id", async () => {
	const episodes: Record<string, unknown> = {
		"s#1": { episode_id: "s#1", project: { repo_id: "team/app" }, source: { agent: "pi" }, messages: { L1: { request: "우리 것" }, L3: { items: [] } } },
		"o#1": { episode_id: "o#1", project: { repo_id: "other/svc" }, source: { agent: "pi" }, messages: { L1: { request: "남의 것" }, L3: { items: [] } } },
		"x#1": { episode_id: "s#1", project: { repo_id: "team/app" }, messages: {} }, // answers a different id than asked
	};
	const server = createServer((req, res) => {
		req.resume();
		req.on("end", () => {
			res.writeHead(200, { "Content-Type": "application/json" });
			const id = decodeURIComponent(req.url?.match(/^\/v1\/episodes\/([^?]+)/)?.[1] ?? "");
			res.end(JSON.stringify(id ? episodes[id] : { results: Object.values(episodes).slice(0, 2).map((episode, i) => ({ rank: i + 1, episode })) }));
		});
	});
	await new Promise<void>((ok) => server.listen(0, "127.0.0.1", () => ok()));
	try {
		const m = memoryClient({ url: `http://127.0.0.1:${(server.address() as AddressInfo).port}`, scope: "team/app" });
		assert.deepEqual((await m.search("것", 5)).map((e) => e.id), ["s#1"]);
		assert.equal((await m.episode("s#1"))?.request, "우리 것");
		assert.equal(await m.episode("o#1"), undefined);
		await assert.rejects(m.episode("x#1"), /다른 에피소드/);
	} finally {
		server.close();
	}
});

test("a harness with malformed rules or steps is skipped on read; fetching several never fails on one", () => {
	const { root, store } = project();
	const rule = { id: "r1", kind: "requirement", rule: "테스트 먼저", evidence: [], exceptions: [], superseded_by: null };
	write(join(root, "harnesses"), "ok.json", harness("ok", { rules: [{ ...rule, exceptions: [{ allow: "문서만", until: "" }, { allow: "급할 때", until: "2026-11-20T00:00:00+09:00" }] }] as never }));
	write(join(root, "harnesses"), "exc-object.json", harness("exc-object", { rules: [{ ...rule, exceptions: { allow: "x" } }] as never }));
	write(join(root, "harnesses"), "exc-noallow.json", harness("exc-noallow", { rules: [{ ...rule, exceptions: [{ until: null }] }] as never }));
	write(join(root, "harnesses"), "bad-until.json", harness("bad-until", { rules: [{ ...rule, exceptions: [{ allow: "x", until: "다음 주" }] }] as never }));
	write(join(root, "harnesses"), "evidence-obj.json", harness("evidence-obj", { rules: [{ ...rule, evidence: {} }] as never }));
	write(join(root, "harnesses"), "core-str.json", harness("core-str", { procedure: [{ step: "s", capability: "c", core: "yes", support: "1/1" }] as never }));
	assert.deepEqual(store.list().map((s) => s.id), ["ok"]);
	const got = store.get(["ok", "exc-object", "exc-noallow", "bad-until", "evidence-obj", "core-str"], new Date("2026-12-01T00:00:00Z"));
	assert.deepEqual(got.harnesses.map((h) => h.id), ["ok"]);
	assert.deepEqual(got.harnesses[0].rules[0].exceptions.map((e) => e.active), [true, false]);
	assert.deepEqual(got.missing, ["exc-object", "exc-noallow", "bad-until", "evidence-obj", "core-str"]);
});
