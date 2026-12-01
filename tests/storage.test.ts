import assert from "node:assert/strict";
import { mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, before, test } from "node:test";
import { candidates, fetchHarnesses, PUBLISH_AFTER, recordUse } from "../extension/storage/catalog.ts";
import { LocalStore } from "../extension/storage/local.ts";
import { harness, type MockProject, startMockProject } from "./support/mock-project.ts";

let mock: MockProject;
before(async () => {
	mock = await startMockProject();
});
after(() => mock.close());

function setup() {
	mock.reset();
	mock.harnesses.set("g", harness("g", { scope: "global", procedure: [] }));
	mock.harnesses.set("c-1", harness("c-1"));
	const local = new LocalStore(join(mkdtempSync(join(tmpdir(), "handoff-")), "harnesses"));
	return { local, rag: mock.client() };
}

test("candidates = project list extended with the local list; a published local id stays once, as local", async () => {
	const { local, rag } = setup();
	local.save(harness("a-1"));
	local.save(harness("a-2"));
	mock.harnesses.set("a-2", harness("a-2")); // a-2 was published earlier
	const { list, ragError } = await candidates(rag, local, {});
	assert.equal(ragError, undefined);
	assert.deepEqual(
		list.map((c) => `${c.id}:${c.origin}`),
		["g:rag", "c-1:rag", "a-1:local", "a-2:local"],
	);
});

test("project harnesses unreadable: the local harnesses are still candidates", async () => {
	const { local, rag } = setup();
	local.save(harness("a-1"));
	mock.down = true;
	const { list, ragError } = await candidates(rag, local, {});
	assert.match(ragError ?? "", /ENOTDIR|EEXIST/);
	assert.deepEqual(list.map((c) => c.id), ["a-1"]);
});

test("a harness deleted from the project after listing comes back as missing, the rest are fetched from where they were listed", async () => {
	const { local, rag } = setup();
	local.save(harness("a-1", { name: "로컬" }));
	const { list } = await candidates(rag, local, {});
	mock.harnesses.remove("c-1");
	const got = await fetchHarnesses(list, rag, local);
	assert.deepEqual(got.missing, ["c-1"]);
	assert.deepEqual(got.harnesses.map((x) => `${x.harness.id}:${x.origin}`), ["g:rag", "a-1:local"]);
	assert.equal(got.harnesses[1].harness.name, "로컬");
});

test(`a local harness is published once, at its ${PUBLISH_AFTER}th use, as it is`, async () => {
	const { local, rag } = setup();
	const h = harness("a-1", { source: "local", recorded_with: "pi", evidence: ["s#1"] });
	local.save(h);
	for (let i = 1; i < PUBLISH_AFTER; i++) assert.equal((await recordUse(local, rag, "a-1", new Date())).published, undefined);
	assert.equal(mock.publishes.length, 0);
	const tenth = await recordUse(local, rag, "a-1", new Date());
	assert.deepEqual(tenth.published, { id: "a-1", version: 1, stored: true });
	assert.equal(mock.publishes.length, 1);
	assert.deepEqual(mock.publishes[0], { harness: h, uses: PUBLISH_AFTER });
	assert.deepEqual(mock.harnesses.get("a-1"), h); // listed by the project from now on
	await recordUse(local, rag, "a-1", new Date());
	assert.equal(mock.publishes.length, 1);
});

test("after a published harness is deleted from the project it is not published again, and the local copy keeps being used", async () => {
	const { local, rag } = setup();
	local.save(harness("a-1"));
	for (let i = 0; i < PUBLISH_AFTER; i++) await recordUse(local, rag, "a-1", new Date());
	mock.harnesses.remove("a-1");
	for (let i = 0; i < PUBLISH_AFTER; i++) await recordUse(local, rag, "a-1", new Date());
	assert.equal(mock.publishes.length, 1);
	assert.equal(local.usage("a-1").uses, PUBLISH_AFTER * 2);
	assert.deepEqual((await candidates(rag, local, {})).list.map((c) => `${c.id}:${c.origin}`), ["g:rag", "c-1:rag", "a-1:local"]);
});

test("a failed publish is retried at the next use; 'exists' counts as published", async () => {
	const { local, rag } = setup();
	local.save(harness("a-1", { version: 1 }));
	for (let i = 1; i < PUBLISH_AFTER; i++) await recordUse(local, rag, "a-1", new Date());
	mock.down = true;
	const failed = await recordUse(local, rag, "a-1", new Date());
	assert.match(failed.publishError ?? "", /ENOTDIR|EEXIST/);
	assert.equal(local.usage("a-1").published, undefined);
	mock.down = false;
	mock.harnesses.set("a-1", harness("a-1", { version: 2 })); // the project already has it, newer
	const next = await recordUse(local, rag, "a-1", new Date());
	assert.deepEqual(next.published, { id: "a-1", version: 2, stored: false, reason: "exists" });
	assert.equal(local.usage("a-1").published?.version, 2);
	await recordUse(local, rag, "a-1", new Date());
	assert.equal(mock.publishes.length, 1);
});

test("the project rejects a harness outside the contract (INVALID_ARGUMENT) and the agent sees the error", async () => {
	const { rag } = setup();
	await assert.rejects(rag.publish(harness("a-1", { status: "draft" }), 10), /INVALID_ARGUMENT/);
	await assert.rejects(rag.publish(harness("a-1"), 0), /INVALID_ARGUMENT/);
});
