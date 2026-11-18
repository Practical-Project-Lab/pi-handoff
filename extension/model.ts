/** One JSON call to pi's current model (harness selection, instruction check, reclassification). */

import { complete, type Message } from "@mariozechner/pi-ai";
import type { ExtensionContext } from "@mariozechner/pi-coding-agent";

/** What a model call needs from the extension context (a snapshot still works after the run ended). */
export type ModelContext = Pick<ExtensionContext, "model" | "modelRegistry" | "signal">;

/** Returns the JSON object in the model's answer. */
export async function askModel(ctx: ModelContext, systemPrompt: string, text: string): Promise<Record<string, unknown>> {
	if (!ctx.model) throw new Error("pi에 선택된 모델이 없습니다");
	const auth = await ctx.modelRegistry.getApiKeyAndHeaders(ctx.model);
	if (!auth.ok || !auth.apiKey) throw new Error(auth.ok ? `${ctx.model.provider} API 키가 없습니다` : auth.error);
	const user: Message = { role: "user", content: [{ type: "text", text }], timestamp: Date.now() };
	const reply = await complete(ctx.model, { systemPrompt, messages: [user] }, {
		apiKey: auth.apiKey,
		headers: auth.headers,
		signal: ctx.signal,
	});
	const answer = reply.content.map((c) => (c.type === "text" ? c.text : "")).join("");
	const json = answer.match(/\{[\s\S]*\}/);
	if (!json) throw new Error(`모델 응답에서 JSON을 읽지 못했습니다: ${answer.slice(0, 200)}`);
	const parsed: unknown = JSON.parse(json[0]);
	if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error(`모델 응답이 JSON 객체가 아닙니다: ${json[0].slice(0, 200)}`);
	return Object.fromEntries(Object.entries(parsed));
}
