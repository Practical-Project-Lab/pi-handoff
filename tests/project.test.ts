import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test } from "node:test";

// project.ts reads the environment when it is imported: set it first
const agent = mkdtempSync(join(tmpdir(), "handoff-agent-"));
process.env.PI_CODING_AGENT_DIR = agent;
for (const k of ["HANDOFF_HARNESS_DIR", "HANDOFF_HARNESS_STATE", "HANDOFF_PROJECT", "HANDOFF_MEMORY_URL", "HANDOFF_MEMORY_SCOPE"]) delete process.env[k];
const { serverFor } = await import("../extension/project.ts");

writeFileSync(join(agent, "pi-handoff.json"), JSON.stringify({ projects: {
	app: { paths: ["/w/app"], harnesses: "/data/app/harnesses", memory: { url: "http://127.0.0.1:8765", scope: "team/app" } },
	old: { paths: ["/w/old"], url: "http://127.0.0.1:5555/mcp" }, // registered before harness files: skipped
	nested: { paths: ["/w/app/sub"], harnesses: "/data/nested/harnesses", memory: { url: "http://127.0.0.1:8765" } }, // no scope: agentmem not used
} }));

test("a registered folder (the deepest one) gives the harness dir, its state dir and agentmem", () => {
	assert.deepEqual(serverFor("/w/app/src"), { project: "app", root: "/w/app", how: "등록된 폴더", harnessDir: "/data/app/harnesses",
		stateDir: "/data/app/harness_state", memory: { url: "http://127.0.0.1:8765", scope: "team/app" } });
	assert.equal(serverFor("/w/app/sub/x")?.project, "nested");
	assert.equal(serverFor("/w/app/sub/x")?.memory, undefined);
	assert.equal(serverFor("/w/old"), undefined);
	assert.equal(serverFor("/elsewhere"), undefined);
});

test("run.py's environment wins over the registry", () => {
	Object.assign(process.env, { HANDOFF_HARNESS_DIR: "/tmp/h", HANDOFF_PROJECT: "p", HANDOFF_MEMORY_URL: "http://m", HANDOFF_MEMORY_SCOPE: "s" });
	try {
		assert.deepEqual(serverFor("/w/app"), { project: "p", root: "/w/app", how: "HANDOFF_HARNESS_DIR", harnessDir: "/tmp/h", stateDir: "/tmp/harness_state",
			memory: { url: "http://m", scope: "s" } });
	} finally {
		for (const k of ["HANDOFF_HARNESS_DIR", "HANDOFF_PROJECT", "HANDOFF_MEMORY_URL", "HANDOFF_MEMORY_SCOPE"]) delete process.env[k];
	}
});

test("a separate git repository inside a registered folder is not that project", () => {
	const w = mkdtempSync(join(tmpdir(), "handoff-w-"));
	mkdirSync(join(w, "mono", "tools", "own", ".git"), { recursive: true });
	mkdirSync(join(w, "mono", "src"), { recursive: true });
	writeFileSync(join(agent, "pi-handoff.json"), JSON.stringify({ projects: { mono: { paths: [join(w, "mono")], harnesses: "/data/mono/harnesses" } } }));
	assert.equal(serverFor(join(w, "mono", "src"))?.project, "mono");
	assert.equal(serverFor(join(w, "mono", "tools", "own")), undefined);
	assert.equal(serverFor(join(w, "mono", "tools", "own", "lib")), undefined);
});
