/**
 * Mock rag server for tests: the harness MCP (harness.list / harness.get as rag_db implements them; harness.publish,
 * harness.record_run, harness.runs as rag_db api/HARNESS.md defines them), POST /v1/search and GET /v1/episodes/{id}.
 * In memory; `remove` deletes a harness like the server may do.
 */

import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import type { Harness } from "../../extension/harness/format.ts";
import type { RunRecord } from "../../extension/storage/rag.ts";

const REQUIRED = ["format", "id", "name", "scope", "project", "version", "status", "trigger", "procedure", "rules", "done_when", "evidence"];

export interface MockRag {
	url: string; // the MCP endpoint
	harnesses: Map<string, Harness>;
	publishes: { harness: Harness; uses: number }[];
	episodes: unknown[]; // /v1/search results' and /v1/episodes/{id}'s `episode` objects
	runs: RunRecord[];
	down: boolean; // every request answers HTTP 503
	remove(id: string): void;
	close(): Promise<void>;
}

export async function startMockRag(initial: Harness[] = []): Promise<MockRag> {
	const mock = {
		url: "",
		harnesses: new Map(initial.map((h) => [h.id, h])),
		publishes: [] as { harness: Harness; uses: number }[],
		episodes: [] as unknown[],
		runs: [] as RunRecord[],
		down: false,
		remove: (id: string) => void mock.harnesses.delete(id),
		close: () => new Promise<void>((done) => server.close(() => done())),
	};
	const tool = (name: string, args: Record<string, unknown>): Record<string, unknown> => {
		if (name === "harness.list")
			return {
				harnesses: [...mock.harnesses.values()]
					.sort((a, b) => (a.scope === b.scope ? 0 : a.scope === "global" ? -1 : 1))
					.map((h) => ({ id: h.id, name: h.name, category: h.category, scope: h.scope, project: h.project, version: h.version, trigger: h.trigger })),
			};
		if (name === "harness.record_run") {
			const run = args.run as RunRecord | undefined;
			if (!run?.harness_id || !Array.isArray(run.steps) || !run.instruction) throw Object.assign(new Error("run{harness_id, instruction, steps} required"), { invalid: true });
			mock.runs.push(run);
			return { id: `run-${mock.runs.length}` };
		}
		if (name === "harness.runs") {
			const limit = typeof args.limit === "number" ? args.limit : 10;
			return { runs: mock.runs.filter((r) => r.harness_id === args.harness_id).slice(-limit).reverse() };
		}
		if (name === "harness.get") {
			const ids = args.ids as string[];
			return { harnesses: ids.flatMap((id) => mock.harnesses.get(id) ?? []), missing: ids.filter((id) => !mock.harnesses.has(id)) };
		}
		if (name === "harness.publish") {
			const h = args.harness as Harness | undefined;
			const uses = args.uses;
			const bad =
				!h || typeof h !== "object" ? "harness required"
				: REQUIRED.find((k) => !(k in h)) ? `harness.${REQUIRED.find((k) => !(k in h))} required`
				: h.format !== "handoff.harness/v1" || h.status !== "approved" || h.scope !== "task" ? "an approved task harness in handoff.harness/v1"
				: typeof uses !== "number" || !Number.isInteger(uses) || uses < 1 ? "uses: integer >= 1"
				: undefined;
			if (bad || !h) throw Object.assign(new Error(bad ?? "harness required"), { invalid: true });
			mock.publishes.push({ harness: h, uses: uses as number });
			const existing = mock.harnesses.get(h.id);
			if (existing && existing.version >= h.version) return { id: h.id, version: existing.version, stored: false, reason: "exists" };
			mock.harnesses.set(h.id, h);
			return { id: h.id, version: h.version, stored: true };
		}
		throw new Error(`unknown tool: ${name}`);
	};
	const server: Server = createServer((req, res) => {
		let body = "";
		req.on("data", (c) => (body += c));
		req.on("end", () => {
			const send = (status: number, value: unknown) => {
				res.writeHead(status, { "Content-Type": "application/json" });
				res.end(JSON.stringify(value));
			};
			if (mock.down) return send(503, { error: { code: "INDEX_UNAVAILABLE", message: "down", retryable: true } });
			const msg = JSON.parse(body || "{}");
			if (req.url === "/v1/search") return send(200, { results: mock.episodes.map((episode, i) => ({ rank: i + 1, episode })) });
			const ep = req.url?.match(/^\/v1\/episodes\/([^?]+)/);
			if (ep) {
				const found = mock.episodes.find((e) => (e as { episode_id?: string }).episode_id === decodeURIComponent(ep[1]));
				return found ? send(200, found) : send(404, { error: { code: "NOT_FOUND", message: "no episode", retryable: false } });
			}
			if (req.url !== "/mcp" || msg.method !== "tools/call") return send(404, {});
			try {
				const out = tool(msg.params.name, msg.params.arguments ?? {});
				send(200, { jsonrpc: "2.0", id: msg.id, result: { structuredContent: out, content: [{ type: "text", text: JSON.stringify(out) }] } });
			} catch (e) {
				const error = { code: (e as { invalid?: boolean }).invalid ? "INVALID_ARGUMENT" : "INTERNAL", message: (e as Error).message };
				send(200, { jsonrpc: "2.0", id: msg.id, result: { isError: true, structuredContent: { error } } });
			}
		});
	});
	await new Promise<void>((ready) => server.listen(0, "127.0.0.1", () => ready()));
	mock.url = `http://127.0.0.1:${(server.address() as AddressInfo).port}/mcp`;
	return mock;
}

export function harness(id: string, over: Partial<Harness> = {}): Harness {
	return {
		format: "handoff.harness/v1",
		id,
		name: `작업 ${id}`,
		scope: "task",
		project: { repo_id: null, path: "/work/p" },
		version: 1,
		status: "approved",
		trigger: `${id} 지시`,
		procedure: [{ step: "코드 읽기", capability: "읽는다", core: true, support: "1/1" }],
		rules: [],
		done_when: [],
		evidence: [],
		...over,
	};
}
