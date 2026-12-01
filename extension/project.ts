/**
 * Which project the current folder belongs to: its shared harness files, agentmem for its past episodes, and its local
 * harness store.
 *
 *   HANDOFF_PROJECT + HANDOFF_HARNESS_DIR (+ HANDOFF_MEMORY_URL, HANDOFF_MEMORY_SCOPE)   set by run.py
 *   <pi agent dir>/pi-handoff.json   folders registered by run.py: plain `pi` in such a folder finds its project
 */

import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join, sep } from "node:path";
import { ProjectHarnesses } from "./storage/harnesses.ts";
import { LocalStore } from "./storage/local.ts";
import { type Memory, projectClient, type RagClient } from "./storage/rag.ts";

const env = process.env;
export const agentDir = env.PI_CODING_AGENT_DIR?.replace(/^~(?=\/|$)/, homedir()) ?? join(homedir(), ".pi", "agent");

export interface Server {
	project: string;
	root: string; // the project folder (registered folder, else cwd)
	how: string; // how it was found
	harnessDir: string; // shared harnesses (run.py build / publish write here)
	stateDir: string; // published harnesses and run records
	memory?: Memory; // agentmem, for past episodes
}

interface Entry {
	project: string;
	root: string;
	harnessDir: string;
	stateDir?: string;
	memory?: Memory;
}

const str = (v: unknown): string | undefined => (typeof v === "string" && v ? v : undefined);

function memoryOf(v: unknown): Memory | undefined {
	if (!v || typeof v !== "object") return undefined;
	const m = v as Record<string, unknown>;
	const url = str(m.url);
	const scope = str(m.scope);
	return url && scope ? { url, scope } : undefined; // no scope: agentmem is not used (storage/rag.ts Memory)
}

/** A git repository of its own between the registered folder (exclusive) and cwd (inclusive): not that project. */
function separateRepo(cwd: string, root: string): boolean {
	for (let d = cwd; d !== root && d.startsWith(root + sep); d = dirname(d)) if (existsSync(join(d, ".git"))) return true;
	return false;
}

/** The deepest registered folder that contains cwd, unless a separate git repository lies in between. Entries from
 * before harness files (only a rag server url) are skipped. */
function registered(cwd: string): Entry | undefined {
	const file = join(agentDir, "pi-handoff.json");
	if (!existsSync(file)) return undefined;
	const data: unknown = JSON.parse(readFileSync(file, "utf8"));
	const projects = data && typeof data === "object" && "projects" in data && data.projects && typeof data.projects === "object" ? data.projects : {};
	let best: Entry | undefined;
	for (const [project, entry] of Object.entries(projects as Record<string, Record<string, unknown>>)) {
		const harnessDir = entry && str(entry.harnesses);
		if (!harnessDir || !Array.isArray(entry.paths)) continue;
		for (const path of entry.paths) {
			if (typeof path !== "string" || (cwd !== path && !cwd.startsWith(path + sep)) || separateRepo(cwd, path)) continue;
			if (!best || path.length > best.root.length) best = { project, root: path, harnessDir, stateDir: str(entry.state), memory: memoryOf(entry.memory) };
		}
	}
	return best;
}

const stateFor = (harnessDir: string) => join(dirname(harnessDir), "harness_state");

export function serverFor(cwd: string): Server | undefined {
	const reg = registered(cwd);
	if (env.HANDOFF_HARNESS_DIR) {
		const project = env.HANDOFF_PROJECT ?? reg?.project;
		if (!project) return undefined;
		const memory = env.HANDOFF_MEMORY_URL ? memoryOf({ url: env.HANDOFF_MEMORY_URL, scope: env.HANDOFF_MEMORY_SCOPE }) : reg?.memory;
		return { project, root: reg?.root ?? cwd, how: "HANDOFF_HARNESS_DIR", harnessDir: env.HANDOFF_HARNESS_DIR,
			stateDir: env.HANDOFF_HARNESS_STATE ?? stateFor(env.HANDOFF_HARNESS_DIR), memory };
	}
	if (!reg) return undefined;
	const memory = env.HANDOFF_MEMORY_URL ? memoryOf({ url: env.HANDOFF_MEMORY_URL, scope: env.HANDOFF_MEMORY_SCOPE || reg.memory?.scope }) : reg.memory;
	return { project: reg.project, root: reg.root, how: "등록된 폴더", harnessDir: reg.harnessDir, stateDir: reg.stateDir ?? stateFor(reg.harnessDir), memory };
}

/** The project's shared store: harness files + agentmem. */
export const clientFor = (server: Server): RagClient => projectClient(new ProjectHarnesses(server.harnessDir, server.stateDir), server.memory);

export const localStore = (project: string) => new LocalStore(join(agentDir, "pi-handoff", "projects", project, "harnesses"));

/** Which of the project's harnesses to list. The harness dir is the project's own, so none by default. */
export function scope(): Record<string, string> {
	if (env.HANDOFF_PROJECT_REPO) return { repo_id: env.HANDOFF_PROJECT_REPO };
	if (env.HANDOFF_PROJECT_PATH) return { path: env.HANDOFF_PROJECT_PATH };
	return {};
}
