/**
 * The project's rag server, from the agent's side.
 *
 *   MCP POST /mcp (stateless JSON-RPC, protocol 2026-07-28; rag_db api/HARNESS.md)
 *     harness.list     {project?}              -> {harnesses: Summary[]}                       (rag_db: implemented)
 *     harness.get      {ids}                   -> {harnesses: Harness[], missing: string[]}    (rag_db: implemented)
 *     harness.publish  {harness, uses}         -> PublishResult                                (rag_db: defined only)
 *   REST POST /v1/search                        -> past episodes for harness generation          (rag_db: implemented)
 *
 * The server may delete any harness at any time: a listed id can come back in `missing`, and the agent never relies
 * on a harness staying there (its own harnesses stay in the local store, store.ts).
 */

import type { Harness, Summary } from "./harness.ts";

const PROTOCOL_VERSION = "2026-07-28";
const META_VERSION = "io.modelcontextprotocol/protocolVersion";

/** harness.publish output. stored=false + reason "exists": the server already has this id at this version or later. */
export interface PublishResult {
	id: string;
	version: number;
	stored: boolean;
	reason?: "exists";
}

/** A past episode as the generator sees it: the user's instruction and the recorded tool calls. */
export interface PastEpisode {
	id: string; // <session>#<n>
	agent: string; // omp / claude-code / codex / pi: whose tool names the calls use
	request: string;
	steering: string[]; // user messages while the agent worked
	calls: { tool: string; input: object }[];
}

export interface RagClient {
	url: string;
	list(project: Record<string, string>, signal?: AbortSignal): Promise<Summary[]>;
	get(ids: string[], signal?: AbortSignal): Promise<{ harnesses: Harness[]; missing: string[] }>;
	publish(harness: Harness, uses: number, signal?: AbortSignal): Promise<PublishResult>;
	search(query: string, limit: number, signal?: AbortSignal): Promise<PastEpisode[]>;
}

const obj = (v: unknown): Record<string, unknown> =>
	v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v)) : {};

let rpcId = 0;
async function callTool(url: string, name: string, args: Record<string, unknown>, signal?: AbortSignal): Promise<Record<string, unknown>> {
	const res = await fetch(url, {
		method: "POST",
		headers: { "Content-Type": "application/json" },
		body: JSON.stringify({
			jsonrpc: "2.0",
			id: ++rpcId,
			method: "tools/call",
			params: { _meta: { [META_VERSION]: PROTOCOL_VERSION }, name, arguments: args },
		}),
		signal,
	});
	if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
	const msg = obj(await res.json());
	if ("error" in msg) throw new Error(`${name}: ${JSON.stringify(msg.error)}`);
	const result = obj(msg.result);
	if (!("structuredContent" in result)) throw new Error(`${name}: no structuredContent`);
	if (result.isError) throw new Error(`${name}: ${JSON.stringify(result.structuredContent)}`);
	return obj(result.structuredContent);
}

function episodeOf(value: unknown): PastEpisode | undefined {
	const ep = obj(value);
	const l1 = obj(obj(ep.messages).L1);
	const l3 = obj(obj(ep.messages).L3);
	const id = typeof ep.episode_id === "string" ? ep.episode_id : "";
	if (!id) return undefined;
	const items = Array.isArray(l3.items) ? l3.items.map(obj) : [];
	return {
		id,
		agent: String(obj(ep.source).agent ?? "omp"),
		request: String(l1.request ?? ""),
		steering: Array.isArray(l1.steering) ? l1.steering.map(String) : [],
		calls: items.filter((i) => typeof i.tool === "string").map((i) => ({ tool: String(i.tool), input: obj(i.input) })),
	};
}

/** `url` = the MCP endpoint (…/mcp); the REST API is at the same base. */
export function ragClient(url: string): RagClient {
	const base = url.replace(/\/mcp\/?$/, "");
	return {
		url,
		// shapes guaranteed by the server's outputSchema (rag_db api/harness.py TOOLS)
		async list(project, signal) {
			return (await callTool(url, "harness.list", { project }, signal)).harnesses as Summary[];
		},
		async get(ids, signal) {
			const out = await callTool(url, "harness.get", { ids }, signal);
			return { harnesses: out.harnesses as Harness[], missing: (out.missing as string[] | undefined) ?? [] };
		},
		async publish(harness, uses, signal) {
			const out = await callTool(url, "harness.publish", { harness, uses }, signal);
			return { id: String(out.id), version: Number(out.version), stored: out.stored === true, reason: out.reason === "exists" ? "exists" : undefined };
		},
		async search(query, limit, signal) {
			const res = await fetch(`${base}/v1/search`, {
				method: "POST",
				headers: { "Content-Type": "application/json" },
				body: JSON.stringify({ query, limit, detail: ["L1", "L3"], l3_limit: 60, category_mode: "boost" }),
				signal,
			});
			if (!res.ok) throw new Error(`${base}/v1/search: HTTP ${res.status}`);
			const results = obj(await res.json()).results;
			return (Array.isArray(results) ? results : []).flatMap((r) => episodeOf(obj(r).episode) ?? []);
		},
	};
}
