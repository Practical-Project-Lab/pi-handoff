/**
 * Local harness store: the harnesses this agent generated, one per file (handoff.harness/v1, so a harness is
 * published as it is), plus how often each was used.
 *
 *   <dir>/<id>.json   the harness
 *   <dir>/usage.json  {<id>: {uses, published?: {at, version}}}
 *
 * A harness stays here after it is published: the rag server may delete its copy at any time.
 */

import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import type { Harness, Summary } from "../harness/format.ts";

export interface Usage {
	uses: number;
	published?: { at: string; version: number };
}

export class LocalStore {
	readonly dir: string;

	constructor(dir: string) {
		this.dir = dir;
	}

	private usageFile(): string {
		return join(this.dir, "usage.json");
	}

	private allUsage(): Record<string, Usage> {
		return existsSync(this.usageFile()) ? JSON.parse(readFileSync(this.usageFile(), "utf8")) : {};
	}

	list(): Summary[] {
		if (!existsSync(this.dir)) return [];
		return readdirSync(this.dir)
			.filter((f) => f.endsWith(".json") && f !== "usage.json")
			.sort()
			.flatMap((f) => {
				const h = this.get(f.slice(0, -5));
				return h ? [{ id: h.id, name: h.name, category: h.category, scope: h.scope, version: h.version, trigger: h.trigger }] : [];
			});
	}

	get(id: string): Harness | undefined {
		const file = join(this.dir, `${id}.json`);
		return existsSync(file) ? JSON.parse(readFileSync(file, "utf8")) : undefined;
	}

	save(harness: Harness): void {
		mkdirSync(this.dir, { recursive: true });
		writeFileSync(join(this.dir, `${harness.id}.json`), `${JSON.stringify(harness, null, 1)}\n`);
	}

	usage(id: string): Usage {
		return this.allUsage()[id] ?? { uses: 0 };
	}

	/** One more use of a local harness; returns the new count. */
	recordUse(id: string): number {
		const all = this.allUsage();
		const u = all[id] ?? { uses: 0 };
		u.uses++;
		all[id] = u;
		mkdirSync(this.dir, { recursive: true });
		writeFileSync(this.usageFile(), `${JSON.stringify(all, null, 1)}\n`);
		return u.uses;
	}

	markPublished(id: string, version: number, at: string): void {
		const all = this.allUsage();
		all[id] = { ...(all[id] ?? { uses: 0 }), published: { at, version } };
		writeFileSync(this.usageFile(), `${JSON.stringify(all, null, 1)}\n`);
	}
}
