/**
 * A project for tests: its harness files in a temp dir (what run.py build / publish write; storage/harnesses.ts reads
 * them) and a mock agentmem for past episodes (POST /v1/search, GET /v1/episodes/{id}).
 *
 * `down` makes the project unreachable: the harness and state dirs become plain files (reads and writes fail) and
 * agentmem answers HTTP 503.
 */

import { existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { createServer, type Server } from "node:http";
import type { AddressInfo } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";
import type { Harness } from "../../extension/harness/format.ts";
import { ProjectHarnesses, type RunRecord } from "../../extension/storage/harnesses.ts";
import { projectClient, type RagClient } from "../../extension/storage/rag.ts";

export interface MockProject {
	harnessDir: string;
	stateDir: string;
	memoryUrl: string; // the mock agentmem
	scope: string; // the agentmem project this project is (episodes need project.repo_id = scope)
	harnesses: {
		set(id: string, h: Harness): void; // a harness file written by run.py build / publish
		get(id: string): Harness | undefined; // what the project serves (published ones without their `published` note)
		remove(id: string): void; // deleted by hand, like a person may do
	};
	readonly publishes: { harness: Harness; uses: number }[]; // accepted publish calls (stored or "exists")
	readonly runs: RunRecord[]; // oldest first
	episodes: unknown[]; // /v1/search results' and /v1/episodes/{id}'s `episode` objects
	down: boolean;
	client(): RagClient;
	reset(): void;
	close(): Promise<void>;
}

const jsonIn = (dir: string, ext: string) => (existsSync(dir) ? readdirSync(dir).filter((f) => f.endsWith(ext)).sort().map((f) => join(dir, f)) : []);

export async function startMockProject(initial: Harness[] = []): Promise<MockProject> {
	const root = mkdtempSync(join(tmpdir(), "handoff-project-"));
	const harnessDir = join(root, "harnesses");
	const stateDir = join(root, "harness_state");
	let down = false;
	const store = () => new ProjectHarnesses(harnessDir, stateDir);
	const strip = (h: Harness & { published?: unknown }): Harness => {
		const { published: _, ...rest } = h;
		return rest as Harness;
	};
	const mock: MockProject = {
		harnessDir,
		stateDir,
		memoryUrl: "",
		scope: "team/p",
		harnesses: {
			set(id, h) {
				mkdirSync(harnessDir, { recursive: true });
				writeFileSync(join(harnessDir, `${id}.json`), JSON.stringify(h));
			},
			get(id) {
				const h = store().all().get(id);
				return h && strip(h);
			},
			remove(id) {
				rmSync(join(harnessDir, `${id}.json`), { force: true });
				rmSync(join(stateDir, "published", `${id}.json`), { force: true });
			},
		},
		publishes: [],
		get runs() {
			return jsonIn(join(stateDir, "runs"), ".jsonl").flatMap((f) => readFileSync(f, "utf8").split("\n").filter(Boolean).map((l) => JSON.parse(l)));
		},
		episodes: [],
		get down() {
			return down;
		},
		set down(v: boolean) {
			if (v === down) return;
			for (const dir of [harnessDir, stateDir]) {
				if (v) {
					if (existsSync(dir)) renameSync(dir, `${dir}.aside`);
					writeFileSync(dir, "not a directory");
				} else {
					rmSync(dir, { force: true });
					if (existsSync(`${dir}.aside`)) renameSync(`${dir}.aside`, dir);
				}
			}
			down = v;
		},
		client() {
			const inner = projectClient(store(), { url: mock.memoryUrl, scope: mock.scope });
			return {
				...inner,
				async publish(h, uses, signal) {
					const out = await inner.publish(h, uses, signal);
					mock.publishes.push({ harness: h, uses });
					return out;
				},
			};
		},
		reset() {
			mock.down = false;
			rmSync(harnessDir, { recursive: true, force: true });
			rmSync(stateDir, { recursive: true, force: true });
			mock.episodes.length = 0;
			mock.publishes.length = 0;
			for (const h of initial) mock.harnesses.set(h.id, h);
		},
		close: () => new Promise<void>((done) => server.close(() => (rmSync(root, { recursive: true, force: true }), done()))),
	};
	const server: Server = createServer((req, res) => {
		req.resume();
		req.on("end", () => {
			const send = (status: number, value: unknown) => {
				res.writeHead(status, { "Content-Type": "application/json" });
				res.end(JSON.stringify(value));
			};
			if (down) return send(503, { error: { code: "INDEX_UNAVAILABLE", message: "down", retryable: true } });
			if (req.url === "/v1/search") return send(200, { results: mock.episodes.map((episode, i) => ({ rank: i + 1, episode })) });
			const ep = req.url?.match(/^\/v1\/episodes\/([^?]+)/);
			if (ep) {
				const found = mock.episodes.find((e) => (e as { episode_id?: string }).episode_id === decodeURIComponent(ep[1]));
				return found ? send(200, found) : send(404, { error: { code: "NOT_FOUND", message: "no episode", retryable: false } });
			}
			send(404, { error: { code: "NOT_FOUND", message: String(req.url), retryable: false } });
		});
	});
	await new Promise<void>((ready) => server.listen(0, "127.0.0.1", () => ready()));
	mock.memoryUrl = `http://127.0.0.1:${(server.address() as AddressInfo).port}`;
	mock.reset();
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
