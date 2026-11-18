/**
 * Which project the current folder belongs to: its rag server and its local harness store.
 *
 *   HANDOFF_SERVER_URL + HANDOFF_PROJECT   set by run.py
 *   <pi agent dir>/pi-handoff.json         folders registered by run.py: plain `pi` in such a folder finds its project
 */

import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, sep } from "node:path";
import { LocalStore } from "./storage/local.ts";

const env = process.env;
export const agentDir = env.PI_CODING_AGENT_DIR?.replace(/^~(?=\/|$)/, homedir()) ?? join(homedir(), ".pi", "agent");

export interface Server {
	url: string; // MCP endpoint
	project: string;
	root: string; // the project folder (registered folder, else cwd)
	how: string; // how it was found
}

/** The deepest registered folder that contains cwd. */
function registered(cwd: string): { url: string; project: string; root: string } | undefined {
	const file = join(agentDir, "pi-handoff.json");
	if (!existsSync(file)) return undefined;
	const data: unknown = JSON.parse(readFileSync(file, "utf8"));
	const projects = data && typeof data === "object" && "projects" in data && data.projects && typeof data.projects === "object" ? data.projects : {};
	let best: { url: string; project: string; root: string } | undefined;
	for (const [project, entry] of Object.entries(projects)) {
		if (!entry || typeof entry !== "object" || !("url" in entry) || !("paths" in entry) || !Array.isArray(entry.paths)) continue;
		for (const path of entry.paths) {
			if (typeof path !== "string" || (cwd !== path && !cwd.startsWith(path + sep))) continue;
			if (!best || path.length > best.root.length) best = { url: String(entry.url), project, root: path };
		}
	}
	return best;
}

export function serverFor(cwd: string): Server | undefined {
	const reg = registered(cwd);
	if (env.HANDOFF_SERVER_URL) {
		const project = env.HANDOFF_PROJECT ?? reg?.project;
		return project ? { url: env.HANDOFF_SERVER_URL, project, root: reg?.root ?? cwd, how: "HANDOFF_SERVER_URL" } : undefined;
	}
	return reg && { ...reg, how: "등록된 폴더" };
}

export const localStore = (project: string) => new LocalStore(join(agentDir, "pi-handoff", "projects", project, "harnesses"));

/** harness.list scope. Each project has its own rag server, so none by default; a shared server needs one. */
export function scope(): Record<string, string> {
	if (env.HANDOFF_PROJECT_REPO) return { repo_id: env.HANDOFF_PROJECT_REPO };
	if (env.HANDOFF_PROJECT_PATH) return { path: env.HANDOFF_PROJECT_PATH };
	return {};
}
