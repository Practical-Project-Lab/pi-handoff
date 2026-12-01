import assert from "node:assert/strict";
import { mkdtemp, mkdir, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { test, type TestContext } from "node:test";
import type { ExtensionAPI, ExtensionContext } from "@mariozechner/pi-coding-agent";
import plugin from "../extension/index.ts";
import { registerInstructionHooks } from "../extension/hooks/instruction.ts";
import { registerProgressHooks } from "../extension/hooks/progress.ts";
import { HarnessTodo } from "../extension/run/todo.ts";
import { type Applied, Session } from "../extension/session.ts";

type Handler = (event: any, context: any) => any;
type Tool = { name: string; execute: (...args: any[]) => Promise<any> };

async function setup(t: TestContext) {
	const cwd = await mkdtemp(join(tmpdir(), "pi-unified-"));
	t.after(() => rm(cwd, { recursive: true, force: true }));
	await writeFile(join(cwd, "source.py"), "def value():\n    return 2\n");
	await mkdir(join(cwd, "spec"));
	await writeFile(join(cwd, "spec", "value.md"), "---\nname: value\ndescription: value 함수\nkind: function\ntargets:\n  - source.py\n---\n\n# Value\n\n## 3. 동작\n\n- value 함수는 `2`를 반환한다.\n");
	const header = { type: "session", version: 3, id: "integration", timestamp: "2026-11-26T00:00:00Z", cwd };
	const branch = [{ type: "message", id: "u1", parentId: null, timestamp: header.timestamp, message: { role: "user", content: [{ type: "text", text: "value 함수는 2를 반환해야 한다." }], timestamp: 1795651200000 } }];
	const sessionFile = join(cwd, "session.jsonl");
	await writeFile(sessionFile, [header, ...branch].map((x) => JSON.stringify(x)).join("\n") + "\n");
	const tools = new Map<string, Tool>();
	const commands = new Map<string, any>();
	const events = new Map<string, Handler[]>();
	const messages: any[] = [];
	const notices: string[] = [];
	const widgets: string[] = [];
	const api = {
		registerTool(tool: Tool) {
			assert.equal(tools.has(tool.name), false, `duplicate tool ${tool.name}`);
			tools.set(tool.name, tool);
		},
		registerCommand(name: string, command: any) {
			assert.equal(commands.has(name), false, `duplicate command ${name}`);
			commands.set(name, command);
		},
		on(name: string, handler: Handler) { events.set(name, [...events.get(name) ?? [], handler]); },
		sendMessage(message: any) { messages.push(message); },
		sendUserMessage(message: any) { messages.push(message); },
		appendEntry() {},
	} as unknown as ExtensionAPI;
	const ctx = {
		cwd, hasUI: false, signal: undefined,
		isIdle: () => true, waitForIdle: async () => {}, abort() {},
		sessionManager: { getSessionFile: () => sessionFile, getSessionId: () => header.id, getHeader: () => header, getBranch: () => branch, getLeafId: () => "u1", getEntries: () => branch },
		ui: { notify(message: string) { notices.push(message); }, setStatus() {}, setWidget(key: string) { widgets.push(key); } },
	} as unknown as ExtensionContext;
	t.after(async () => {
		for (const handler of events.get("session_shutdown") ?? []) await handler({ type: "session_shutdown" }, ctx);
	});
	return { cwd, api, ctx, tools, commands, events, messages, notices, widgets };
}

const headings = ["기능 요약", "사용자 관점의 동작", "내부 처리 흐름", "핵심 코드와 위치", "변경 및 검증", "주의사항과 미확인 정보"];
const markdown = "# Value\n\n" + headings.map((h) => `## ${h}\n\n코드 근거: \`source.py:L1-L2\`.`).join("\n\n");

test("the single plugin saves evidence-based documents and injects matching team specs without losing the harness prompt", async (t) => {
	const f = await setup(t);
	await plugin(f.api);
	// Seed a pending harness to check all before_agent_start handlers compose, not overwrite.
	const session = new Session(f.api);
	session.current = { awaiting: true, checked: { harnesses: [] }, reference: [], todo: new HarnessTodo([]) } as unknown as Applied;
	registerInstructionHooks(session);
	let systemPrompt = "TEAM BASE INSTRUCTION";
	for (const handler of f.events.get("before_agent_start") ?? []) {
		const result = await handler({ type: "before_agent_start", prompt: "value 함수의 동작 문서", systemPrompt }, f.ctx);
		if (result?.systemPrompt) systemPrompt = result.systemPrompt;
	}
	assert.match(systemPrompt, /TEAM BASE INSTRUCTION/);
	assert.match(systemPrompt, /document_prepare/);
	assert.match(systemPrompt, /value.*2/s);
	assert.match(systemPrompt, /하네스 작성/);
	assert.match(systemPrompt, /#### Scenario: <이름>\n- \*\*WHEN\*\* <조건>\n- \*\*THEN\*\* <기대 결과>/);
	const ready = await f.tools.get("document_prepare")!.execute("d1", { question: "source.py value 함수 문서", files: ["source.py"] }, undefined, undefined, f.ctx);
	assert.equal(ready.details.status, "prepared");
	const saved = await f.tools.get("document_complete")!.execute("d2", { session_id: ready.details.session_id, markdown }, undefined, undefined, f.ctx);
	assert.equal(saved.details.review.status, "required");
	assert.equal(await readFile(saved.details.document_path, "utf8"), markdown);
	const specQuery = f.tools.get("spec_query");
	assert.ok(specQuery, "unified Spec query tool is available");
	const query = await specQuery.execute("s1", { instruction: "value 함수", files: ["source.py"] }, undefined, undefined, f.ctx);
	assert.notEqual(query.isError, true);
	assert.match(JSON.stringify(query), /value 함수는 `2`를 반환한다/);
});

test("document completion through the unified plugin refuses evidence changed after preparation", async (t) => {
	const f = await setup(t);
	await plugin(f.api);
	const ready = await f.tools.get("document_prepare")!.execute("d1", { question: "source.py value 함수 문서", files: ["source.py"] }, undefined, undefined, f.ctx);
	assert.equal(ready.details.status, "prepared");
	await writeFile(join(f.cwd, "source.py"), "def value():\n    return 3\n");
	await assert.rejects(f.tools.get("document_complete")!.execute("d2", { session_id: ready.details.session_id, markdown }, undefined, undefined, f.ctx));
});

test("document and Spec tools cannot bypass first-tool harness authoring", async (t) => {
	const f = await setup(t);
	const session = new Session(f.api);
	session.current = { awaiting: true, todo: new HarnessTodo([]) } as unknown as Applied;
	registerProgressHooks(session);
	const handler = f.events.get("tool_call")![0];
	for (const toolName of ["document_prepare", "document_complete", "spec_query", "spec_apply"]) {
		const result = await handler({ toolName, input: {} }, f.ctx);
		assert.equal(result.block, true);
	}
	session.current.awaiting = false;
	assert.equal(await handler({ toolName: "document_prepare", input: {} }, f.ctx), undefined);
});

test("document startup failure leaves real Spec queries usable and reports the unavailable feature", async (t) => {
	const f = await setup(t);
	const before = process.env.DOCUMENT_AGENT_PYTHON;
	process.env.DOCUMENT_AGENT_PYTHON = join(f.cwd, "missing-python");
	try {
		await plugin(f.api);
		for (const handler of f.events.get("session_start") ?? []) await handler({ type: "session_start" }, { ...f.ctx, hasUI: true });
		assert.match(f.notices.join("\n"), /문서 기능을 시작하지 못했습니다/);
		const query = await f.tools.get("spec_query")!.execute("q", { instruction: "value", files: ["source.py"] }, undefined, undefined, f.ctx);
		assert.match(JSON.stringify(query), /value 함수는 `2`를 반환한다/);
	} finally {
		if (before === undefined) delete process.env.DOCUMENT_AGENT_PYTHON;
		else process.env.DOCUMENT_AGENT_PYTHON = before;
	}
});
