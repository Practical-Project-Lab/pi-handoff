import assert from "node:assert/strict";
import { test } from "node:test";
import { resolve } from "node:path";
import type { ExtensionAPI, ExtensionCommandContext, ExtensionContext } from "@mariozechner/pi-coding-agent";
import { registerDocumentExtension } from "./index.ts";
import type { DocumentCallResult, DocumentClient, DocumentExtensionOptions, DocumentTool } from "./index.ts";

type RegisteredTool = Parameters<ExtensionAPI["registerTool"]>[0];
type Command = { handler(args: string, ctx: ExtensionCommandContext): Promise<void> };

function fixture(options: Pick<DocumentExtensionOptions, "beforeCommand"> = {}) {
	const root = resolve("document-adapter-target");
	const tools = new Map<string, RegisteredTool>();
	const commands = new Map<string, Command>();
	const events = new Map<string, unknown>();
	const messages: { message: unknown; options: unknown }[] = [];
	const notices: string[] = [];
	const order: string[] = [];
	const clients: FakeClient[] = [];
	const schema = { type: "object", properties: { question: { type: "string" } }, required: ["question"], additionalProperties: false };
	const serverTools: DocumentTool[] = [
		{ name: "document_prepare", description: "Description from Python", inputSchema: schema },
		{ name: "document_complete", description: "Complete from Python", inputSchema: { type: "object" } },
		{ name: "document_discard", description: "Discard from Python", inputSchema: { type: "object" } },
	];
	class FakeClient implements DocumentClient {
		closed = false;
		calls: { name: string; args: unknown; signal?: AbortSignal }[] = [];
		failure?: Error;
		readonly cwd: string;
		constructor(cwd: string) { this.cwd = cwd; }
		async tools() { return serverTools; }
		async call(name: string, args: unknown, signal?: AbortSignal): Promise<DocumentCallResult> {
			this.calls.push({ name, args, signal });
			order.push(name);
			if (this.failure) throw this.failure;
			return { content: [{ type: "text", text: "prepared" }], structuredContent: { status: "prepared", session_id: "session-1", messages: [] } };
		}
		close() { this.closed = true; }
	}
	const pi = {
		registerTool(tool: RegisteredTool) { tools.set(tool.name, tool); },
		registerCommand(name: string, command: Command) { commands.set(name, command); },
		on(name: string, handler: unknown) { events.set(name, handler); },
		sendMessage(message: unknown, sendOptions: unknown) { messages.push({ message, options: sendOptions }); },
		sendUserMessage(message: unknown) { order.push("preflight"); messages.push({ message, options: undefined }); },
	} as unknown as ExtensionAPI;
	let idle = true;
	const context = {
		cwd: root,
		isIdle: () => idle,
		waitForIdle: async () => { order.push("idle"); },
		ui: { notify(message: string) { notices.push(message); } },
	} as unknown as ExtensionCommandContext;
	const register = () => registerDocumentExtension(pi, { root, ...options, createClient(cwd) {
		const client = new FakeClient(cwd);
		clients.push(client);
		return client;
	} });
	return { root, tools, commands, events, messages, notices, order, clients, schema, context, register, setIdle(value: boolean) { idle = value; } };
}


test("idle /doc awaits harness reset before preparing, but empty, busy and tool calls do not reset", async () => {
	let resets = 0;
	let resetContext: ExtensionContext | undefined;
	const f = fixture({ beforeCommand: async ctx => {
		resets++;
		resetContext = ctx;
		f.order.push("reset");
		await Promise.resolve();
		f.order.push("reset-done");
	} });
	const registration = await f.register();
	try {
		const doc = f.commands.get("doc")!;
		await doc.handler(" ", f.context);
		f.setIdle(false);
		await doc.handler("flow", f.context);
		assert.equal(resets, 0);
		assert.equal(f.clients[0].calls.length, 0);
		f.setIdle(true);
		await doc.handler(" flow ", f.context);
		assert.equal(resets, 1);
		assert.equal(resetContext, f.context);
		assert.deepEqual(f.order, ["reset", "reset-done", "document_prepare", "preflight", "idle"]);
		assert.deepEqual(f.clients[0].calls[0].args, { question: "flow" });
		assert.equal(f.messages.length, 2);
		assert.deepEqual(f.messages[0].options, { deliverAs: "nextTurn" });
		await f.tools.get("document_discard")!.execute("call", { session_id: "session-1" }, undefined, undefined, f.context);
		assert.equal(resets, 1);
	} finally { registration.close(); }
});

test("failed reset blocks document preparation and reports the real failure", async () => {
	const f = fixture({ beforeCommand: () => { throw new Error("reset failed"); } });
	const registration = await f.register();
	try {
		await f.commands.get("doc")!.handler("flow", f.context);
		assert.deepEqual(f.notices, ["reset failed"]);
		assert.equal(f.clients[0].calls.length, 0);
		assert.equal(f.messages.length, 0);
	} finally { registration.close(); }
});

test("tool clients are per target directory, reopen after closure, and close on shutdown", async () => {
	const f = fixture();
	const registration = await f.register();
	try {
		const tool = f.tools.get("document_prepare")!;
		const other = { ...f.context, cwd: resolve("another-document-target") };
		await tool.execute("one", {}, undefined, undefined, other);
		assert.equal(f.clients.length, 2);
		assert.equal(f.clients[1].cwd, other.cwd);
		f.clients[1].close();
		await tool.execute("two", {}, undefined, undefined, other);
		assert.equal(f.clients.length, 3);
		f.clients[2].failure = new Error("service unavailable");
		await assert.rejects(tool.execute("three", {}, undefined, undefined, other), /service unavailable/);
		(f.events.get("session_shutdown") as () => void)();
		assert.ok(f.clients.every(client => client.closed));
	} finally { registration.close(); }
});

test("registration failures propagate and close the engine instead of registering fake tools", async () => {
	let closed = false;
	const pi = { registerTool() { assert.fail("No tool can be registered without engine schemas"); } } as unknown as ExtensionAPI;
	await assert.rejects(registerDocumentExtension(pi, { createClient: () => ({
		closed: false,
		async tools() { throw new Error("engine not installed"); },
		async call() { assert.fail("No calls expected"); },
		close() { closed = true; },
	}) }), /engine not installed/);
	assert.equal(closed, true);
});
