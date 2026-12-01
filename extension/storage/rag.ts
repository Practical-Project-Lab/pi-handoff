/**
 * The project's shared store, from the agent's side ("rag" for history: this used to be a rag_db server per project).
 *
 *   harnesses   files in the project's harness dir (storage/harnesses.ts): list / get / publish / record_run / runs
 *   episodes    agentmem (Practical-Project-Lab/agentmem) REST: POST /v1/search, GET /v1/episodes/{id}
 *
 * Harnesses work without agentmem; episode lookups then fail with a message saying agentmem is not connected.
 * A published harness may be removed from the harness dir by hand at any time: a listed id can come back in
 * `missing`, and the agent never relies on it staying there (its own harnesses stay in storage/local.ts).
 */

import type { Harness, Summary } from "../harness/format.ts";
import { ProjectHarnesses, type ProjectFilter, type PublishResult, type RunRecord } from "./harnesses.ts";

export type { PublishResult, RunRecord, RunStep } from "./harnesses.ts";

/** A past episode: the user's instruction and the recorded tool calls. */
export interface PastEpisode {
	id: string; // <session>#<n>
	agent: string; // omp / claude-code / codex / pi: whose tool names the calls use
	request: string;
	steering: string[]; // user messages while the agent worked
	calls: { tool: string; input: object }[];
}

/** Where agentmem is and which of its projects this one is (memory_status.projects; optional when it holds one). */
export interface Memory {
	url: string; // agentmem server base URL, e.g. http://127.0.0.1:8765
	scope?: string;
}

export interface RagClient {
	where: string; // for status lines
	list(project: ProjectFilter, signal?: AbortSignal): Promise<Summary[]>;
	get(ids: string[], signal?: AbortSignal): Promise<{ harnesses: Harness[]; missing: string[] }>;
	publish(harness: Harness, uses: number, signal?: AbortSignal): Promise<PublishResult>;
	recordRun(run: RunRecord, signal?: AbortSignal): Promise<{ id: string }>;
	runs(harnessId: string, limit: number, signal?: AbortSignal): Promise<RunRecord[]>;
	search(query: string, limit: number, signal?: AbortSignal): Promise<PastEpisode[]>;
	episode(id: string, signal?: AbortSignal): Promise<PastEpisode | undefined>;
}

const obj = (v: unknown): Record<string, unknown> =>
	v && typeof v === "object" && !Array.isArray(v) ? Object.fromEntries(Object.entries(v)) : {};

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

async function agentmemError(res: Response, what: string): Promise<Error> {
	const body = obj(await res.json().catch(() => ({})));
	const message = String(obj(body.error).message ?? "");
	return new Error(`agentmem ${what}: HTTP ${res.status}${message ? ` ${message}` : ""}`);
}

/** Past episodes from agentmem. */
export function memoryClient(memory: Memory): Pick<RagClient, "search" | "episode"> {
	const base = memory.url.replace(/\/+$/, "");
	return {
		async search(query, limit, signal) {
			const body: Record<string, unknown> = { query, limit, detail: ["L1", "L3"], l3_limit: 60, category_mode: "ignore" };
			if (memory.scope) Object.assign(body, { scope: memory.scope, filters: { repo_id: memory.scope } });
			const res = await fetch(`${base}/v1/search`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body), signal });
			if (!res.ok) throw await agentmemError(res, "/v1/search");
			const results = obj(await res.json()).results;
			return (Array.isArray(results) ? results : []).flatMap((r) => episodeOf(obj(r).episode) ?? []);
		},
		async episode(id, signal) {
			const res = await fetch(`${base}/v1/episodes/${encodeURIComponent(id)}?detail=L1,L3&l3_limit=60`, { signal });
			if (res.status === 404) return undefined;
			if (!res.ok) throw await agentmemError(res, `/v1/episodes/${id}`);
			return episodeOf(await res.json());
		},
	};
}

const NO_MEMORY = "agentmem이 연결되지 않아 과거 에피소드를 볼 수 없습니다 (run.py --memory-url, 또는 HANDOFF_MEMORY_URL)";

/** The project's harness files plus, when given, agentmem for past episodes. */
export function projectClient(harnesses: ProjectHarnesses, memory?: Memory): RagClient {
	const episodes = memory ? memoryClient(memory) : undefined;
	return {
		where: `하네스 ${harnesses.harnessDir}${memory ? ` · agentmem ${memory.url}${memory.scope ? ` (${memory.scope})` : ""}` : " · agentmem 없음"}`,
		async list(project) {
			return harnesses.list(project);
		},
		async get(ids) {
			return harnesses.get(ids);
		},
		async publish(harness, uses) {
			return harnesses.publish(harness, uses);
		},
		async recordRun(run) {
			return harnesses.recordRun(run);
		},
		async runs(harnessId, limit) {
			return harnesses.runs(harnessId, limit);
		},
		async search(query, limit, signal) {
			if (!episodes) throw new Error(NO_MEMORY);
			return episodes.search(query, limit, signal);
		},
		async episode(id, signal) {
			if (!episodes) throw new Error(NO_MEMORY);
			return episodes.episode(id, signal);
		},
	};
}
