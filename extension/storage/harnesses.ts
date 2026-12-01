/**
 * The project's shared harnesses, as files (no server). The same behavior rag_db's harness MCP had (api/harness.py):
 *
 *   <harness dir>/**\/*.json            harnesses written by `run.py build|publish` (handoff export-harnesses)
 *   <state dir>/published/<id>.json     local harnesses published after PUBLISH_AFTER uses
 *   <state dir>/runs/<harness_id>.jsonl one run per line (what each step of that run did)
 *
 * Only approved harnesses in the handoff.harness/v1 format are served. Inside the harness dir a later file wins; a
 * published harness replaces a harness-dir one only with a higher version. Rule / exception activity is resolved
 * when a harness is fetched.
 */

import { randomUUID } from "node:crypto";
import { appendFileSync, existsSync, mkdirSync, readdirSync, readFileSync, renameSync, statSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import type { Harness, Summary } from "../harness/format.ts";

export const FORMAT = "handoff.harness/v1";
export const RUNS_MAX = 100;
const SAFE_ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/; // ids become file names
const STEP_STATUS = ["pending", "in_progress", "done", "skipped"];
const RULE_REQUIRED = ["id", "kind", "rule", "evidence", "exceptions", "superseded_by"];
const HARNESS_REQUIRED = ["format", "id", "name", "scope", "project", "version", "status", "trigger", "procedure", "rules", "done_when", "evidence"];

/** harness.publish result. stored=false + reason "exists": the project already has this id at this version or later. */
export interface PublishResult {
	id: string;
	version: number;
	stored: boolean;
	reason?: "exists";
}

/** One run of a harness: the instruction and what each step actually did (the harness's details). */
export interface RunStep {
	title: string;
	kind?: string;
	status: string; // pending / in_progress / done / skipped
	detail?: string; // what the agent says it did in this step
	reason?: string; // why it was skipped
	calls: string[]; // the commands / files of the tool calls classified into this step
}
export interface RunRecord {
	id?: string; // set when recorded
	received_at?: string;
	harness_id: string;
	harness_version: number;
	category: string;
	instruction: string;
	at: string;
	project: { path?: string | null };
	modified: boolean; // step titles or rules changed during the run
	steps: RunStep[];
}

/** A project's harnesses and run records. `repo_id` / `path` narrow list() like rag_db's harness.list did. */
export type ProjectFilter = { repo_id?: string; path?: string };

const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === "object" && !Array.isArray(v);

function jsonFiles(dir: string): string[] {
	if (!existsSync(dir)) return [];
	const out: string[] = [];
	for (const name of readdirSync(dir).sort()) {
		const p = join(dir, name);
		if (statSync(p).isDirectory()) out.push(...jsonFiles(p));
		else if (name.endsWith(".json")) out.push(p);
	}
	return out;
}

function readHarnesses(dir: string): Map<string, Harness> {
	const out = new Map<string, Harness>();
	for (const file of jsonFiles(dir)) {
		let h: unknown;
		try {
			h = JSON.parse(readFileSync(file, "utf8"));
		} catch (e) {
			console.error(`[handoff] 하네스 파일을 건너뜀 ${file}: ${(e as Error).message}`);
			continue;
		}
		if (!isObj(h) || h.format !== FORMAT || h.status !== "approved") continue;
		const bad = malformed(h);
		if (bad) {
			console.error(`[handoff] 하네스 파일을 건너뜀 ${file}: ${bad}`); // one broken file must not hide the others
			continue;
		}
		out.set(h.id as string, h as unknown as Harness);
	}
	return out;
}

function inProject(h: Harness, project: ProjectFilter): boolean {
	const own = h.project ?? {};
	if (project.repo_id) return own.repo_id === project.repo_id;
	if (!project.path) return true;
	const path = project.path.replace(/\/+$/, "");
	const mine = (own.path ?? "").replace(/\/+$/, "");
	return !!path && !!mine && (path === mine || path.startsWith(`${mine}/`));
}

/** A copy with rules[].active / exceptions[].active for `now`: superseded rules and ended or expired exceptions are inactive. */
export function resolveActivity(h: Harness, now: Date): Harness {
	const copy: Harness = structuredClone(h);
	for (const rule of copy.rules) {
		rule.active = !rule.superseded_by;
		for (const e of rule.exceptions ?? []) e.active = !e.ended && (!e.until || new Date(e.until).getTime() >= now.getTime());
	}
	return copy;
}

/** What is wrong with the shape of `h` (any scope or status), or undefined. Files that fail it are not served. */
export function malformed(h: unknown): string | undefined {
	if (!isObj(h)) return "harness must be an object";
	for (const k of HARNESS_REQUIRED) if (!(k in h)) return `harness.${k} is required`;
	if (h.format !== FORMAT) return `harness.format must be ${FORMAT}`;
	if (typeof h.id !== "string" || !SAFE_ID.test(h.id)) return "harness.id: letters, digits, . _ - (max 128)";
	if (h.scope !== "task" && h.scope !== "global") return "harness.scope must be task | global";
	if (h.status !== "approved" && h.status !== "draft") return "harness.status must be approved | draft";
	if (!Number.isInteger(h.version) || (h.version as number) < 1) return "harness.version must be an integer >= 1";
	for (const k of ["name", "trigger"]) if (typeof h[k] !== "string" || !(h[k] as string).trim()) return `harness.${k} must be a non-empty string`;
	if ("category" in h && h.category !== undefined && typeof h.category !== "string") return "harness.category must be a string";
	if (!isObj(h.project)) return "harness.project must be an object";
	for (const k of ["procedure", "rules", "done_when", "evidence"]) if (!Array.isArray(h[k])) return `harness.${k} must be an array`;
	if (!(h.done_when as unknown[]).every((x) => typeof x === "string")) return "harness.done_when must be strings";
	if (!(h.evidence as unknown[]).every((x) => typeof x === "string")) return "harness.evidence must be strings";
	for (const [i, p] of (h.procedure as unknown[]).entries()) {
		if (!isObj(p) || typeof p.step !== "string" || typeof p.capability !== "string" || typeof p.core !== "boolean" || typeof p.support !== "string")
			return `harness.procedure[${i}] needs step, capability, support (strings) and core (boolean)`;
		if (p.requires !== undefined && !(Array.isArray(p.requires) && p.requires.every((x) => typeof x === "string"))) return `harness.procedure[${i}].requires must be strings`;
		if (p.binding !== undefined && !(isObj(p.binding) && typeof p.binding.kind === "string")) return `harness.procedure[${i}].binding needs kind`;
	}
	for (const [i, r] of (h.rules as unknown[]).entries()) {
		const at = `harness.rules[${i}]`;
		if (!isObj(r) || !RULE_REQUIRED.every((k) => k in r)) return `${at} needs ${RULE_REQUIRED.join(", ")}`;
		if (typeof r.id !== "string" || typeof r.rule !== "string" || !["prohibition", "requirement"].includes(r.kind as string))
			return `${at}: id and rule are strings, kind is prohibition | requirement`;
		if (!Array.isArray(r.evidence) || !r.evidence.every((x) => typeof x === "string")) return `${at}.evidence must be strings`;
		if (r.superseded_by !== null && typeof r.superseded_by !== "string") return `${at}.superseded_by must be a string or null`;
		if (!Array.isArray(r.exceptions)) return `${at}.exceptions must be an array`;
		for (const [j, e] of r.exceptions.entries()) {
			if (!isObj(e) || typeof e.allow !== "string") return `${at}.exceptions[${j}] needs allow (string)`;
			if (e.until !== undefined && e.until !== null && (typeof e.until !== "string" || (e.until !== "" && Number.isNaN(Date.parse(e.until)))))
				return `${at}.exceptions[${j}].until must be a date-time, "" or null`; // "" = no deadline (handoff's convention)
			if (e.ended !== undefined && typeof e.ended !== "boolean") return `${at}.exceptions[${j}].ended must be a boolean`;
		}
	}
	return undefined;
}

/** Why `h` cannot be published, or undefined. */
export function invalidHarness(h: unknown): string | undefined {
	const bad = malformed(h);
	if (bad) return bad;
	if ((h as Record<string, unknown>).status !== "approved" || (h as Record<string, unknown>).scope !== "task") return "only an approved task harness can be published";
	return undefined;
}

export function invalidRun(run: unknown): string | undefined {
	if (!isObj(run)) return "run must be an object";
	if (typeof run.harness_id !== "string" || !SAFE_ID.test(run.harness_id)) return "run.harness_id is required (letters, digits, . _ -)";
	if (typeof run.instruction !== "string" || !run.instruction.trim()) return "run.instruction is required";
	if (!Array.isArray(run.steps)) return "run.steps (array) is required";
	for (const [i, st] of run.steps.entries()) {
		if (!isObj(st) || typeof st.title !== "string" || !STEP_STATUS.includes(st.status as string)) return `run.steps[${i}] needs title and status (${STEP_STATUS.join(" | ")})`;
		const calls = st.calls ?? [];
		if (!Array.isArray(calls) || calls.length > 8) return `run.steps[${i}].calls: at most 8 strings`;
	}
	return undefined;
}

function atomicWrite(path: string, text: string): void {
	mkdirSync(dirname(path), { recursive: true });
	const tmp = `${path}.${randomUUID()}.tmp`;
	writeFileSync(tmp, text);
	renameSync(tmp, path);
}

export class ProjectHarnesses {
	readonly harnessDir: string;
	readonly stateDir: string;

	constructor(harnessDir: string, stateDir: string) {
		this.harnessDir = harnessDir;
		this.stateDir = stateDir;
	}

	/** id -> harness: the harness dir, then published ones that are newer. */
	all(): Map<string, Harness> {
		const out = readHarnesses(this.harnessDir);
		for (const [id, h] of readHarnesses(join(this.stateDir, "published"))) {
			const have = out.get(id);
			if (!have || (h.version ?? 0) > (have.version ?? 0)) out.set(id, h);
		}
		return out;
	}

	/** Summaries, global harnesses first. */
	list(project: ProjectFilter = {}): Summary[] {
		const found = [...this.all().values()].filter((h) => inProject(h, project));
		found.sort((a, b) => (a.scope === b.scope ? a.name.localeCompare(b.name) : a.scope === "global" ? -1 : 1));
		return found.map((h) => ({ id: h.id, name: h.name, ...(h.category ? { category: h.category } : {}), scope: h.scope, version: h.version, trigger: h.trigger }));
	}

	get(ids: string[], now = new Date()): { harnesses: Harness[]; missing: string[] } {
		const all = this.all();
		const harnesses: Harness[] = [];
		const missing: string[] = [];
		for (const id of ids) {
			const h = all.get(id);
			try {
				if (h) harnesses.push(resolveActivity(h, now));
				else missing.push(id);
			} catch (e) {
				// checked on read already; one harness must still never fail the others
				console.error(`[handoff] 하네스 ${id}를 건너뜀: ${(e as Error).message}`);
				missing.push(id);
			}
		}
		return { harnesses, missing };
	}

	publish(harness: Harness, uses: number, now = new Date()): PublishResult {
		const bad = invalidHarness(harness) ?? (Number.isInteger(uses) && uses >= 1 ? undefined : "uses must be an integer >= 1");
		if (bad) throw new Error(`INVALID_ARGUMENT: ${bad}`);
		const have = this.all().get(harness.id);
		if (have && (have.version ?? 0) >= harness.version) return { id: harness.id, version: have.version, stored: false, reason: "exists" };
		const stored = { ...harness, published: { uses, at: now.toISOString() } };
		atomicWrite(join(this.stateDir, "published", `${harness.id}.json`), `${JSON.stringify(stored, null, 1)}\n`);
		return { id: harness.id, version: harness.version, stored: true };
	}

	recordRun(run: RunRecord, now = new Date()): { id: string } {
		const bad = invalidRun(run);
		if (bad) throw new Error(`INVALID_ARGUMENT: ${bad}`);
		const rec = { ...run, id: `run-${randomUUID().replace(/-/g, "").slice(0, 12)}`, received_at: now.toISOString() };
		const file = join(this.stateDir, "runs", `${run.harness_id}.jsonl`);
		mkdirSync(dirname(file), { recursive: true });
		appendFileSync(file, `${JSON.stringify(rec)}\n`); // one write per line: concurrent runs do not interleave
		return { id: rec.id };
	}

	runs(harnessId: string, limit = 10): RunRecord[] {
		if (!SAFE_ID.test(harnessId)) throw new Error("INVALID_ARGUMENT: harness_id (letters, digits, . _ -)");
		const n = Math.max(1, Math.min(RUNS_MAX, Math.floor(limit)));
		const file = join(this.stateDir, "runs", `${harnessId}.jsonl`);
		if (!existsSync(file)) return [];
		const out: RunRecord[] = [];
		for (const line of readFileSync(file, "utf8").split("\n")) {
			if (!line.trim()) continue;
			try {
				out.push(JSON.parse(line));
			} catch {
				// a torn last line after a crash
			}
		}
		return out.reverse().slice(0, n);
	}
}
