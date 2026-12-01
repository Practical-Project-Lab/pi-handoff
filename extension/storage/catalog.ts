/**
 * Which harnesses the agent can choose from, and when its own harnesses go to the project's shared harnesses.
 *
 *   candidates = project harnesses (storage/harnesses.ts)  .extend(  local store's list  )
 *   a local harness used PUBLISH_AFTER times -> published to the project, once. If it is later deleted there, it is not
 *   published again (deleting is the project's call); the agent keeps using its local copy.
 */

import type { Harness, Summary } from "../harness/format.ts";
import type { LocalStore } from "./local.ts";
import type { PublishResult, RagClient } from "./rag.ts";

export const PUBLISH_AFTER = 10;

export type Origin = "rag" | "local";
export interface Candidate extends Summary {
	origin: Origin;
}

/** The project list extended with the local list. An id in both (a published local harness) stays once, as local. */
export async function candidates(
	rag: RagClient | undefined,
	local: LocalStore,
	project: Record<string, string>,
	signal?: AbortSignal,
): Promise<{ list: Candidate[]; ragCount: number; ragError?: string }> {
	const list: Candidate[] = [];
	let ragError: string | undefined;
	if (rag) {
		try {
			list.push(...(await rag.list(project, signal)).map((s) => ({ ...s, origin: "rag" as const })));
		} catch (e) {
			ragError = (e as Error).message;
		}
	}
	const ragCount = list.length;
	const mine = local.list().map((s) => ({ ...s, origin: "local" as const }));
	const localIds = new Set(mine.map((s) => s.id));
	const merged = list.filter((s) => !localIds.has(s.id));
	merged.push(...mine);
	return { list: merged, ragCount, ragError };
}

/** Full harnesses of the chosen candidates, each from where it was listed. Ids the project no longer has: `missing`. */
export async function fetchHarnesses(
	picked: Candidate[],
	rag: RagClient | undefined,
	local: LocalStore,
	signal?: AbortSignal,
): Promise<{ harnesses: { harness: Harness; origin: Origin }[]; missing: string[]; ragError?: string }> {
	const remoteIds = picked.filter((c) => c.origin === "rag").map((c) => c.id);
	let remote: { harnesses: Harness[]; missing: string[] } = { harnesses: [], missing: remoteIds };
	let ragError: string | undefined;
	if (remoteIds.length && rag) {
		try {
			remote = await rag.get(remoteIds, signal);
		} catch (e) {
			ragError = (e as Error).message;
		}
	}
	const byId = new Map(remote.harnesses.map((h) => [h.id, h]));
	const harnesses: { harness: Harness; origin: Origin }[] = [];
	const missing = [...remote.missing];
	for (const c of picked) {
		const h = c.origin === "rag" ? byId.get(c.id) : local.get(c.id);
		if (h) harnesses.push({ harness: h, origin: c.origin });
		else if (c.origin === "local") missing.push(c.id);
	}
	return { harnesses, missing, ragError };
}

export interface UseOutcome {
	id: string;
	uses: number;
	published?: PublishResult;
	publishError?: string;
}

/** A local harness was applied to an instruction: count it, and publish it once it reaches PUBLISH_AFTER uses. */
export async function recordUse(local: LocalStore, rag: RagClient | undefined, id: string, now: Date, signal?: AbortSignal): Promise<UseOutcome> {
	const uses = local.recordUse(id);
	const harness = local.get(id);
	if (uses < PUBLISH_AFTER || local.usage(id).published || !rag || !harness) return { id, uses };
	try {
		const published = await rag.publish(harness, uses, signal);
		if (published.stored || published.reason === "exists") local.markPublished(id, published.version, now.toISOString());
		return { id, uses, published };
	} catch (e) {
		return { id, uses, publishError: (e as Error).message }; // not marked: tried again on the next use
	}
}
