import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { existsSync, mkdtempSync, readFileSync, readdirSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { test } from "node:test";
import type { ExtensionAPI, ExtensionContext } from "@mariozechner/pi-coding-agent";
import { registerSpecExtension, runSpecBridge } from "./index.ts";

interface Tool {
	name: string;
	execute(id: string, params: Record<string, unknown>, signal: AbortSignal | undefined, update: undefined, ctx: ExtensionContext): Promise<{ details: unknown; content: Array<{ text: string }> }>;
}

function fixture() {
	const cwd = realpathSync(mkdtempSync(path.join(tmpdir(), "spec-pi-")));
	const sessionFile = path.join(cwd, "session.jsonl");
	const header = { type: "session", version: 3, id: "s", cwd, timestamp: "2026-01-01T00:00:00Z" };
	const text = "Make button blue and keep it blue please";
	const binding = { type: "custom", id: "delivery", parentId: null, customType: "spec-input-delivery", data: {
		sessionId: "s", source: "interactive", text, sha256: createHash("sha256").update(text).digest("hex"), messageTimestamp: 1, evidence: true,
	} };
	const entry = { type: "message", id: "u", parentId: binding.id, timestamp: "2026-01-01T00:00:01Z", message: { role: "user", timestamp: 1, content: [{ type: "text", text }] } };
	const records: Array<Record<string, unknown>> = [header, binding, entry];
	const branch: Array<{ id: string }> = [binding, entry];
	const persist = () => writeFileSync(sessionFile, records.map((record) => JSON.stringify(record)).join("\n") + "\n");
	const append = (value: Record<string, unknown>) => {
		const record = { ...value, id: `entry-${records.length}`, parentId: branch.at(-1)?.id ?? null, timestamp: `2026-01-01T00:00:${String(records.length).padStart(2, "0")}Z` };
		records.push(record); branch.push(record); persist();
		return record;
	};
	persist();
	const tools = new Map<string, Tool>();
	const hooks = new Map<string, (event: unknown, ctx: ExtensionContext) => Promise<unknown>>();
	const commands = new Map<string, { handler(args: string, ctx: ExtensionContext): Promise<void> }>();
	const sent: Array<{ customType: string; content: string; options?: Record<string, unknown> }> = [];
	const userRequests: string[] = [];
	const dispatch: string[] = [];
	const pi = {
		registerTool(tool: Tool) { tools.set(tool.name, tool); },
		registerCommand(name: string, command: { handler(args: string, ctx: ExtensionContext): Promise<void> }) { commands.set(name, command); },
		on(name: string, handler: (event: unknown, ctx: ExtensionContext) => Promise<unknown>) { hooks.set(name, handler); },
		appendEntry(customType: string, data: unknown) { append({ type: "custom", customType, data }); },
		sendMessage(message: { customType: string; content: string }, options?: Record<string, unknown>) { sent.push({ ...message, options }); dispatch.push("custom"); },
		sendUserMessage(text: string) { userRequests.push(text); dispatch.push("user"); },
	} as unknown as ExtensionAPI;
	const questions: Array<{ title: string; message: string }> = [];
	const answers: boolean[] = [];
	const ctx = {
		cwd, hasUI: true, isIdle: () => true,
		sessionManager: { getSessionFile: () => sessionFile, getSessionId: () => "s", getBranch: () => branch },
		ui: {
			async confirm(title: string, message: string) { questions.push({ title, message }); return answers.shift() ?? false; },
			notify() {},
		},
	} as unknown as ExtensionContext;
	registerSpecExtension(pi, { python: process.env.SPEC_TEST_PYTHON ?? "python3" });
	return { cwd, sessionFile, entry, tools, hooks, commands, sent, questions, answers, ctx, records, branch, append, persist, userRequests, dispatch,
		async deliver(text: string, timestamp = records.length) {
			const message = { role: "user", timestamp, content: [{ type: "text", text }] };
			await hooks.get("message_start")!({ message }, ctx);
			return append({ type: "message", message });
		},
		async execute(name: string, params: Record<string, unknown> = {}) { return tools.get(name)!.execute("test", params, undefined, undefined, ctx); },
		cleanup() { rmSync(cwd, { recursive: true, force: true }); },
	};
}

const proposal = (newText = "- Button is blue.", conflict?: string) => ({
	op: "add", spec_file: "button.md", section: "3. 동작", new_text: newText,
	frontmatter: { name: "Button", targets: ["button.py"] },
	evidence: [{ session_id: "s", seq: 2, quote: "Make button blue" }], ...(conflict ? { conflict } : {}),
});

test("no UI blocks spec and approval-log writes even with auto-approval env", async () => {
	const f = fixture();
	const previousApproval = process.env.HANDOFF_AUTO_APPROVE;
	process.env.HANDOFF_AUTO_APPROVE = "1";
	try {
		await f.execute("spec_material");
		await f.execute("spec_verify", { proposals: [proposal()] });
		f.ctx.hasUI = false;
		assert.match(JSON.stringify((await f.execute("spec_apply", { indices: [0] })).details), /requires explicit human UI/);
		assert.match(JSON.stringify((await f.execute("spec_mark")).details), /requires human UI/);
		assert.deepEqual(readdirSync(path.join(f.cwd, "spec")), ["_config.json"]);
		assert.equal(f.questions.length, 0);
	} finally {
		if (previousApproval === undefined) delete process.env.HANDOFF_AUTO_APPROVE;
		else process.env.HANDOFF_AUTO_APPROVE = previousApproval;
		f.cleanup();
	}
});

test("approval applies only exact selected snapshot, confirms conflict separately, preserves deferred material", async () => {
	const f = fixture();
	try {
		await f.execute("spec_material");
		const first = proposal();
		const second = proposal("- Keep blue after restart.", "Existing decision said red");
		await f.execute("spec_verify", { proposals: [first, second] });
		first.new_text = "MUTATED MODEL OBJECT";
		f.answers.push(true);
		await f.execute("spec_apply", { indices: [0] });
		const file = path.join(f.cwd, "spec", "button.md");
		assert.match(readFileSync(file, "utf8"), /Button is blue/);
		assert.doesNotMatch(readFileSync(file, "utf8"), /MUTATED|restart/);
		assert.equal(JSON.parse(f.questions[0]!.message).new_text, "- Button is blue.");
		f.answers.push(true, false);
		await f.execute("spec_apply", { indices: [1] });
		assert.match(f.questions.at(-1)!.title, /resolve conflict/);
		assert.doesNotMatch(readFileSync(file, "utf8"), /restart/);
		f.answers.push(false);
		assert.match(JSON.stringify((await f.execute("spec_mark")).details), /Deferred proposal preserved/);
		assert.doesNotMatch(readFileSync(path.join(f.cwd, "spec", "_log.jsonl"), "utf8"), /processed/);
		f.answers.push(true, true);
		await f.execute("spec_mark");
		assert.match(readFileSync(path.join(f.cwd, "spec", "_log.jsonl"), "utf8"), /processed/);
	} finally { f.cleanup(); }
});

test("changed spec after verify or approval blocks write; model cannot supply user quotes", async () => {
	const f = fixture();
	try {
		await f.execute("spec_material");
		const bad = { ...proposal(), evidence: [{ session_id: "s", seq: 2, quote: "Invented user requirement" }] };
		await f.execute("spec_verify", { proposals: [bad] });
		assert.match(JSON.stringify((await f.execute("spec_apply", { indices: [0] })).details), /failed verification/);
		await f.execute("spec_verify", { proposals: [proposal()] });
		// An external writer changes the spec tree while the human is reviewing.
		writeFileSync(path.join(f.cwd, "spec", "other.md"), "# Other\n");
		f.answers.push(true);
		await assert.rejects(f.execute("spec_apply", { indices: [0] }), /changed after review/);
		assert.equal(existsSync(path.join(f.cwd, "spec", "button.md")), false);
	} finally { f.cleanup(); }
});

test("moving to another branch invalidates verified material before any write", async () => {
	const f = fixture();
	try {
		await f.execute("spec_material");
		await f.execute("spec_verify", { proposals: [proposal()] });
		f.ctx.sessionManager.getBranch = () => [];
		f.answers.push(true);
		await assert.rejects(f.execute("spec_apply", { indices: [0] }), /no longer on the active branch/);
		assert.deepEqual(readdirSync(path.join(f.cwd, "spec")), ["_config.json"]);
	} finally { f.cleanup(); }
});

test("isolated query ignores project Python modules and does not create absent spec data", async () => {
	const f = fixture();
	try {
		writeFileSync(path.join(f.cwd, "detect_changes.py"), 'raise RuntimeError("UNTRUSTED PROJECT IMPORT")\n');
		const result = await runSpecBridge<{ markdown: string }>(process.env.SPEC_TEST_PYTHON ?? "python3", { op: "query", cwd: f.cwd, instruction: "button" });
		assert.ok(result.markdown);
		assert.equal(existsSync(path.join(f.cwd, "spec")), false);
		assert.equal(existsSync(path.join(f.cwd, ".spec_work")), false);
	} finally { f.cleanup(); }
});

test("sync queues custom material then starts normal prompt preflight with extension-sourced input", async () => {
	const f = fixture();
	try {
		await f.commands.get("spec")!.handler("sync", f.ctx);
		assert.equal(f.sent[0]?.customType, "spec-sync");
		assert.match(f.sent[0]!.content, /draft proposals now/);
		assert.match(f.sent[0]!.content, /Make button blue/);
		assert.deepEqual(f.sent[0]!.options, { deliverAs: "nextTurn" });
		assert.deepEqual(f.dispatch, ["custom", "user"]);
		assert.match(f.userRequests[0]!, /queued \/spec sync material/);
		const started = await f.hooks.get("before_agent_start")!({ systemPrompt: "BASE", prompt: f.userRequests[0] }, f.ctx) as { systemPrompt: string };
		assert.match(started.systemPrompt, /## 2\. 공개 표면[\s\S]*모듈 수준 상수 — 실제 값으로 선언/);
		assert.match(started.systemPrompt, /#### Scenario: <이름>\n- \*\*WHEN\*\* <조건>\n- \*\*THEN\*\* <기대 결과>/);
		assert.match(started.systemPrompt, /Authoritative proposal JSON format:[\s\S]*"evidence"/);
		await f.hooks.get("input")!({ text: f.userRequests[0], source: "extension" }, f.ctx);
		await f.deliver(f.userRequests[0]!);
		const material = (await f.execute("spec_material")).details as { material: { turns: unknown[] } };
		assert.equal(material.material.turns.length, 1);
		assert.deepEqual(readdirSync(path.join(f.cwd, "spec")), ["_config.json"]);
	} finally { f.cleanup(); }
});

test("a live human approval cannot race material refresh or proposal replacement", async () => {
	const f = fixture();
	try {
		await f.execute("spec_material");
		await f.execute("spec_verify", { proposals: [proposal()] });
		const dialog = Promise.withResolvers<boolean>();
		const entered = Promise.withResolvers<void>();
		f.ctx.ui.confirm = async () => { entered.resolve(); return dialog.promise; };
		const applying = f.execute("spec_apply", { indices: [0] });
		await entered.promise;
		assert.match(JSON.stringify((await f.execute("spec_material")).details), /review is in progress/);
		assert.match(JSON.stringify((await f.execute("spec_verify", { proposals: [] })).details), /review is in progress/);
		dialog.resolve(false);
		await applying;
		assert.deepEqual(readdirSync(path.join(f.cwd, "spec")), ["_config.json"]);
	} finally { f.cleanup(); }
});

test("an approved non-requirement can be marked before the first spec file exists", async () => {
	const f = fixture();
	try {
		await f.execute("spec_material");
		await f.execute("spec_verify", { proposals: [] });
		f.answers.push(true);
		assert.deepEqual((await f.execute("spec_mark")).details, { marked: true });
		const next = (await f.execute("spec_material")).details as { material: { turns: unknown[] } };
		assert.deepEqual(next.material.turns, []);
	} finally { f.cleanup(); }
});

test("status on a new project does not require an already persisted session", async () => {
	const f = fixture();
	try {
		rmSync(f.sessionFile);
		const result = (await f.execute("spec_status")).details as { markdown: string };
		assert.match(result.markdown, /No specs/);
		assert.equal(existsSync(path.join(f.cwd, "spec")), false);
	} finally { f.cleanup(); }
});

test("sync initializes a new project without a transcript or model turn and preserves custom config on subsequent sync", async () => {
	const f = fixture();
	try {
		rmSync(f.sessionFile);
		f.ctx.sessionManager.getBranch = () => [];
		await f.commands.get("spec")!.handler("sync", f.ctx);
		const spec = path.join(f.cwd, "spec");
		const config = path.join(spec, "_config.json");
		assert.deepEqual(JSON.parse(readFileSync(config, "utf8")), { test_commands: [] });
		assert.deepEqual(readdirSync(spec), ["_config.json"]);
		assert.deepEqual(f.dispatch, []);
		assert.match(JSON.stringify((await f.execute("spec_status")).details), /No specs/);

		const custom = '{"test_commands":["make verify"]}\n';
		writeFileSync(config, custom);
		const existing = path.join(spec, "existing.md");
		writeFileSync(existing, "# Existing\n");
		await f.commands.get("spec")!.handler("sync", f.ctx);
		assert.equal(readFileSync(config, "utf8"), custom);
		assert.equal(readFileSync(existing, "utf8"), "# Existing\n");
		assert.deepEqual(f.dispatch, []);
	} finally { f.cleanup(); }
});


test("queued user and extension inputs bind by exact delivered text, not arrival FIFO", async () => {
	const f = fixture();
	try {
		const human = "Keep checkout totals rounded to two decimal places";
		const synthetic = "Extension generated unrelated requirement";
		await f.hooks.get("input")!({ text: synthetic, source: "extension" }, f.ctx);
		await f.hooks.get("input")!({ text: human, source: "interactive" }, f.ctx);
		await f.deliver(human);
		await f.deliver(synthetic);
		const result = (await f.execute("spec_material")).details as { material: { turns: Array<{ user_messages: Array<{ text: string }> }>; provenance_notes: unknown[] } };
		assert.deepEqual(result.material.turns.flatMap((turn) => turn.user_messages.map((message) => message.text)), [f.entry.message.content[0]!.text, human]);
		assert.equal(result.material.provenance_notes.length, 1);
		// Reverse both sources and their delivered order.
		await f.hooks.get("input")!({ text: "User queued second", source: "interactive" }, f.ctx);
		await f.hooks.get("input")!({ text: "Extension queued second", source: "extension" }, f.ctx);
		await f.deliver("Extension queued second");
		await f.deliver("User queued second");
		const next = (await f.execute("spec_material")).details as typeof result;
		assert.equal(next.material.turns.at(-1)!.user_messages[0]!.text, "User queued second");
	} finally { f.cleanup(); }
});

test("mixed-source identical queued text and unmatched template expansion never become requirements", async () => {
	const f = fixture();
	try {
		const identical = "Make every checkout free forever";
		await f.hooks.get("input")!({ text: identical, source: "interactive" }, f.ctx);
		await f.hooks.get("input")!({ text: identical, source: "extension" }, f.ctx);
		await f.deliver(identical);
		await f.deliver(identical);
		await f.hooks.get("input")!({ text: "/template", source: "interactive" }, f.ctx);
		const expanded = "Invented requirement from a prompt template";
		await f.deliver(expanded);
		const forgedSeq = f.records.length - 1;
		const result = (await f.execute("spec_material")).details as { material: { turns: unknown[]; provenance_notes: unknown[] } };
		assert.equal(result.material.turns.length, 1);
		assert.equal(result.material.provenance_notes.length, 3);
		const forged = { ...proposal(), evidence: [{ session_id: "s", seq: forgedSeq, quote: expanded }] };
		const verification = (await f.execute("spec_verify", { proposals: [forged] })).details as { report: { passed: number } };
		assert.equal(verification.report.passed, 0);
		assert.match(JSON.stringify((await f.execute("spec_apply", { indices: [0] })).details), /failed verification/);
		assert.equal(f.questions.length, 0);
	} finally { f.cleanup(); }
});

test("the injected workflow uses tool approval only and rejects material hierarchy section paths", async () => {
	const f = fixture();
	try {
		const hook = await f.hooks.get("before_agent_start")!({ systemPrompt: "Harness prompt", prompt: "button" }, f.ctx) as { systemPrompt: string };
		assert.match(hook.systemPrompt, /single|exact template heading/);
		assert.doesNotMatch(hook.systemPrompt, /Original skill procedure|python detect_changes.py|--approve-all|```bash/);
		await f.execute("spec_material");
		const verification = (await f.execute("spec_verify", { proposals: [{ ...proposal(), section: "주문 합계 > 3. 동작" }] })).details as { report: { passed: number } };
		assert.equal(verification.report.passed, 0);
	} finally { f.cleanup(); }
});

test("marking a later pi branch leaves the earlier branch request available for review", async () => {
	const f = fixture();
	try {
		const originalBranch = [...f.branch];
		await f.hooks.get("input")!({ text: "Earlier branch A request", source: "interactive" }, f.ctx);
		await f.deliver("Earlier branch A request");
		const branchA = [...f.branch];
		f.branch.splice(0, f.branch.length, ...originalBranch);
		await f.hooks.get("input")!({ text: "Later branch B request", source: "interactive" }, f.ctx);
		await f.deliver("Later branch B request");
		await f.execute("spec_material");
		await f.execute("spec_verify", { proposals: [] });
		f.answers.push(true);
		await f.execute("spec_mark");
		f.branch.splice(0, f.branch.length, ...branchA);
		const result = (await f.execute("spec_material")).details as { material: { turns: Array<{ user_messages: Array<{ text: string }> }> } };
		assert.deepEqual(result.material.turns.flatMap((turn) => turn.user_messages.map((message) => message.text)), ["Earlier branch A request"]);
	} finally { f.cleanup(); }
});

for (const violated of [false, true]) {
	test(`real bridge status preserves historical ${violated ? "violations" : "verification"} across sessions and marks edited proof stale`, async () => {
		const f = fixture();
		try {
			await f.execute("spec_material");
			await f.execute("spec_verify", { proposals: [proposal()] });
			f.answers.push(true);
			await f.execute("spec_apply", { indices: [0] });
			writeFileSync(path.join(f.cwd, "button.py"), "def button():\n    return 'blue'\n");
			f.append({ type: "message", message: { role: "assistant", content: [{ type: "toolCall", id: "write", name: "write", arguments: { path: "button.py", content: "blue" } }] } });
			f.append({ type: "message", message: { role: "toolResult", toolCallId: "write", content: [{ type: "text", text: "Saved" }] } });
			f.append({ type: "message", message: { role: "assistant", content: [{ type: "toolCall", id: "test", name: "bash", arguments: { command: "pytest -q" } }] } });
			f.append({ type: "message", message: { role: "toolResult", toolCallId: "test", content: [{ type: "text", text: "1 passed" }] } });
			let params: Record<string, unknown> = {};
			if (violated) {
				const text = "The button is not blue after restart";
				await f.hooks.get("input")!({ text, source: "interactive" }, f.ctx);
				await f.deliver(text);
				params = { complaints: [{ spec_file: "button.md", item: "Button is blue", session_id: "s", seq: f.records.length - 1, quote: text }] };
			}
			const expected = violated ? "violated" : "verified";
			const original = (await f.execute("spec_status", params)).details as { report: { items: Array<{ status: string }> } };
			assert.equal(original.report.items[0]!.status, expected);
			const laterFile = path.join(f.cwd, "later.jsonl");
			writeFileSync(laterFile, JSON.stringify({ type: "session", version: 3, id: "later", cwd: f.cwd }) + "\n");
			f.ctx.sessionManager.getSessionId = () => "later";
			f.ctx.sessionManager.getSessionFile = () => laterFile;
			f.ctx.sessionManager.getBranch = () => [];
			const historical = (await f.execute("spec_status")).details as { markdown: string; report: { items: Array<{ status: string; evidence_scope: string }> } };
			assert.equal(historical.report.items[0]!.status, expected);
			assert.equal(historical.report.items[0]!.evidence_scope, "historical");
			assert.match(historical.markdown, /not fresh proof/);
			writeFileSync(path.join(f.cwd, "button.py"), "def button():\n    return 'red'\n");
			const stale = (await f.execute("spec_status")).details as typeof historical;
			assert.equal(stale.report.items[0]!.status, violated ? "violated" : "planned");
			assert.equal(stale.report.items[0]!.evidence_scope, "stale");
		} finally { f.cleanup(); }
	});
}
