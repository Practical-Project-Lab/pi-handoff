/**
 * pi-handoff: for every user instruction, fetch the user's work methods (harnesses) from the rag server and apply them.
 *
 *   instruction ─▶ harness.list (MCP) ─▶ pick task harnesses with pi's current model ─▶ harness.get (MCP)
 *               ─▶ check the binaries their core steps need
 *               ─▶ the harness procedure becomes the handoff TODO (todo.ts; like omp's todo, but seeded from the harness)
 *               ─▶ rules + TODO appended to pi's system prompt for this prompt; pi updates the TODO with handoff_todo
 *               ─▶ open items: a reminder after 12 tool calls with no TODO update, and before pi stops (at most 2)
 *
 * The server and the harness format (handoff.harness/v1): rag_db api/HARNESS.md.
 * TODO (server side): generate a harness when none fits; answer handoff_ask from past episodes. Until then handoff_ask
 * goes straight to the user.
 *
 * Environment:
 *   HANDOFF_SERVER_URL    the project's rag server MCP endpoint (default http://localhost:8765/mcp)
 *   HANDOFF_PROJECT_REPO  only for a server shared by several projects: scope by repo_id (owner/name)
 *   HANDOFF_PROJECT_PATH  only for a server shared by several projects: scope by project path
 *   HANDOFF_AUTO_APPROVE  "1": without a UI (pi -p / json mode) start even if a core step's binary is missing
 *   HANDOFF_MODE          "dev": developer mode (dev.ts) — each stage and every procedure step shown, mechanically;
 *                         default "user". Switch at runtime with `/harness dev on|off`.
 */

import { complete, type Message, StringEnum } from "@mariozechner/pi-ai";
import type { ExtensionAPI, ExtensionContext } from "@mariozechner/pi-coding-agent";
import { Type } from "typebox";
import { DevView } from "./dev.ts";
import { HarnessTodo } from "./todo.ts";

const PROTOCOL_VERSION = "2026-07-28";
const META_VERSION = "io.modelcontextprotocol/protocolVersion";
const env = process.env;
const serverUrl = env.HANDOFF_SERVER_URL ?? "http://localhost:8765/mcp";
const autoApprove = env.HANDOFF_AUTO_APPROVE === "1";
const NUDGE_AFTER = 12; // tool calls without a handoff_todo update before reminding mid-run
const MAX_NUDGES = 2; // per TODO update
const MAX_STOP_REMINDERS = 2; // per instruction

// ---- handoff.harness/v1 (rag_db api/harness.py HARNESS_SCHEMA) -------------------------------------------------------

interface Binding {
	kind: string;
	command?: string;
	path?: string;
	recorded_tool?: string;
}
interface Step {
	step: string;
	capability: string;
	core: boolean;
	support: string;
	binding?: Binding;
	requires?: string[];
}
interface Rule {
	id: string;
	kind: "prohibition" | "requirement";
	rule: string;
	condition?: string;
	example?: string;
	exceptions: { allow: string; until?: string | null; active?: boolean }[];
	active?: boolean;
}
interface Harness {
	id: string;
	name: string;
	scope: "task" | "global";
	version: number;
	trigger: string;
	procedure: Step[];
	loops?: { from: string; to: string }[];
	rules: Rule[];
	done_when: string[];
	clarifications?: { question: string; steps: string[]; rules: string[] }[];
}
interface Summary {
	id: string;
	name: string;
	scope: "task" | "global";
	version: number;
	trigger: string;
}
interface Applied {
	instruction: string;
	harnesses: Harness[];
	missing: string[]; // binaries required by steps that are not installed here
	todo: HarnessTodo;
}

// ---- MCP client (stateless JSON-RPC over HTTP, protocol 2026-07-28) ---------------------------------------------------

let rpcId = 0;
async function callTool<T>(name: string, args: Record<string, unknown>, signal?: AbortSignal): Promise<T> {
	const res = await fetch(serverUrl, {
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
	if (!res.ok) throw new Error(`${serverUrl}: HTTP ${res.status}`);
	const msg: unknown = await res.json();
	if (!msg || typeof msg !== "object") throw new Error(`${name}: not a JSON-RPC response`);
	if ("error" in msg) throw new Error(`${name}: ${JSON.stringify(msg.error)}`);
	const result = "result" in msg && msg.result && typeof msg.result === "object" ? msg.result : undefined;
	if (!result || !("structuredContent" in result)) throw new Error(`${name}: no structuredContent`);
	if ("isError" in result && result.isError) throw new Error(`${name}: ${JSON.stringify(result.structuredContent)}`);
	// shape guaranteed by the server: it answers with the tool's outputSchema (rag_db api/harness.py TOOLS)
	const content = result.structuredContent as T;
	return content;
}

/** Each project has its own rag server, so no scope by default; a shared server needs one. */
function project(): Record<string, string> {
	if (env.HANDOFF_PROJECT_REPO) return { repo_id: env.HANDOFF_PROJECT_REPO };
	if (env.HANDOFF_PROJECT_PATH) return { path: env.HANDOFF_PROJECT_PATH };
	return {};
}

// ---- choosing task harnesses with pi's current model ------------------------------------------------------------------

const SELECT_PROMPT = `사용자 지시를 아래 작업 종류(하네스) 중 해당하는 것에 매칭한다.
- 지시의 주된 작업 종류 하나를 먼저 고른다. 그 작업만으로 지시를 끝낼 수 없고 지시가 다른 종류의 작업을 별도 단계로 명시할 때만 추가로 고르며, 수행 순서대로 적는다. 결과를 보고하는 것은 모든 작업에 포함되므로 그 자체로 추가 근거가 되지 않는다.
- 어느 것도 맞지 않으면 빈 배열.
JSON만 출력: {"ids": ["..."], "reason": "..."}`;

async function selectTasks(ctx: ExtensionContext, instruction: string, tasks: Summary[]): Promise<{ ids: string[]; reason: string }> {
	if (!tasks.length) return { ids: [], reason: "작업 하네스 없음" };
	if (!ctx.model) throw new Error("pi에 선택된 모델이 없어 하네스를 고를 수 없습니다");
	const auth = await ctx.modelRegistry.getApiKeyAndHeaders(ctx.model);
	if (!auth.ok || !auth.apiKey) throw new Error(auth.ok ? `${ctx.model.provider} API 키가 없습니다` : auth.error);
	const listing = tasks.map((t) => `- ${t.id}: ${t.name} — ${t.trigger.slice(0, 300)}`).join("\n");
	const user: Message = {
		role: "user",
		content: [{ type: "text", text: `작업 종류:\n${listing}\n\n사용자 지시: ${instruction}` }],
		timestamp: Date.now(),
	};
	const reply = await complete(ctx.model, { systemPrompt: SELECT_PROMPT, messages: [user] }, {
		apiKey: auth.apiKey,
		headers: auth.headers,
		signal: ctx.signal,
	});
	const text = reply.content.map((c) => (c.type === "text" ? c.text : "")).join("");
	const json = text.match(/\{[\s\S]*\}/);
	if (!json) throw new Error(`하네스 선택 응답을 읽지 못했습니다: ${text.slice(0, 200)}`);
	const known = new Set(tasks.map((t) => t.id));
	const parsed: unknown = JSON.parse(json[0]);
	const ids = parsed && typeof parsed === "object" && "ids" in parsed ? parsed.ids : undefined;
	const reason = parsed && typeof parsed === "object" && "reason" in parsed ? String(parsed.reason) : "";
	return { ids: Array.isArray(ids) ? ids.filter((id): id is string => typeof id === "string" && known.has(id)) : [], reason };
}

// ---- rendering a harness for pi ---------------------------------------------------------------------------------------

function renderRules(h: Harness): string[] {
	const active = h.rules.filter((r) => r.active !== false);
	if (!active.length) return [];
	const lines = ["### 규칙"];
	for (const r of active) {
		lines.push(
			`- ${r.kind === "prohibition" ? "금지" : "필수"}: ${r.rule}` +
				(r.condition ? ` (적용: ${r.condition})` : "") +
				(r.example ? ` 예: ${r.example}` : ""),
		);
		for (const e of r.exceptions.filter((x) => x.active))
			lines.push(`  - 현재 유효한 예외: ${e.allow}${e.until ? ` (${e.until}까지)` : ""}`);
	}
	return lines;
}

function render(applied: Applied): string {
	const lines = ["# 작업 방식 (handoff: 이 사용자의 과거 작업에서 정리한 하네스)"];
	for (const h of applied.harnesses) {
		if (h.scope === "global") {
			lines.push("", "## 전역 규칙", ...renderRules(h));
			continue;
		}
		lines.push("", `## ${h.name} (v${h.version})`, `적용 조건: ${h.trigger.slice(0, 200)}`);
		for (const l of h.loops ?? []) lines.push(`- 절차 반복: ${l.from} → ${l.to}`);
		lines.push(...renderRules(h));
		if (h.done_when.length) lines.push("### 완료 조건", ...h.done_when.map((d) => `- ${d}`));
		for (const c of h.clarifications ?? []) lines.push(`- 보충(${c.question.slice(0, 60)}): ${[...c.steps, ...c.rules].join("; ")}`);
	}
	if (applied.todo.items.length)
		lines.push(
			"",
			"# 작업 목록 (handoff TODO)",
			"이 작업 종류에서 과거에 반복된 절차로 만든 목록이다. 사용자 화면에도 이 목록이 진행 상태와 함께 보인다. 순서대로 진행하며 `handoff_todo`로 상태를 갱신한다: 단계를 시작할 때 start, 끝나면 done, 이번 지시에 해당하지 않으면 skip과 이유(예: 바꿀 코드가 없는데 코드 수정). 목록에 없는 단계가 이번 지시에 필요하면 add로 추가한다. 갱신은 실제 작업 도구 호출과 같은 응답에서 한다. 각 단계는 과거 예의 방식대로 한다.",
			applied.todo.forModel(),
		);
	lines.push(
		"",
		"# 규칙과 이번 지시",
		"위 규칙은 과거 대화에서 사용자가 정한 작업 방식이다. 이번 지시가 명시적으로 요구한 일을 규칙이 막는 것처럼 보이면, 규칙이 생긴 상황과 지금 상황이 같은지 먼저 본다. 상황이 다르면 지시대로 한다.",
		"",
		"# 막혔을 때",
		"위 규칙이나 핵심 단계를 이 환경에서 지킬 수 없을 때, 또는 작업 방식으로 판단할 수 없는 결정이 필요할 때만 다른 방식으로 바꾸지 말고 `handoff_ask` 도구로 질문하고, 받은 답에 따라 계속한다. 규칙과 무관한 구현 수단(라이브러리, 스크립트 작성 방법 등)은 환경에 맞게 골라 작업을 끝낸다.",
	);
	return lines.join("\n");
}

const reminder = (text: string) => `<system-reminder>\n${text}\n</system-reminder>`;

// ---- extension ----------------------------------------------------------------------------------------------------------

export default function piHandoff(pi: ExtensionAPI) {
	let current: Applied | undefined;
	let enabled = true;
	let devMode = env.HANDOFF_MODE === "dev";
	let dev: DevView | undefined; // the instruction being worked on, in developer mode
	let callsSinceUpdate = 0; // tool calls since the last handoff_todo update
	let nudges = 0; // mid-run reminders since the last handoff_todo update
	let stopReminders = 0; // reminders at agent_end for this instruction

	/** The TODO widget; in developer mode the dev panel shows it (with tool-call counts) instead. */
	function showTodo(ctx: ExtensionContext): void {
		if (!ctx.hasUI || dev) return;
		ctx.ui.setWidget("handoff-todo", current?.todo.items.length ? current.todo.forUser(false) : undefined);
	}

	const confirm = (ctx: ExtensionContext, title: string, message: string) =>
		ctx.hasUI ? ctx.ui.confirm(title, message) : Promise.resolve(autoApprove);

	async function missingBinaries(names: string[], cwd: string): Promise<string[]> {
		const out: string[] = [];
		for (const name of new Set(names)) {
			const r = await pi.exec("sh", ["-c", `command -v ${name}`], { cwd, timeout: 5000 });
			if (r.code !== 0) out.push(name);
		}
		return out;
	}

	async function prepare(ctx: ExtensionContext, instruction: string): Promise<Applied> {
		let t = Date.now();
		const ms = () => `${Date.now() - t}ms${((t = Date.now()), "")}`;
		const { harnesses: summaries } = await callTool<{ harnesses: Summary[] }>("harness.list", { project: project() }, ctx.signal);
		const tasks = summaries.filter((s) => s.scope === "task");
		dev?.stage(`① harness.list: ${summaries.length}개 (전역 ${summaries.length - tasks.length}, 작업 ${tasks.length}) · ${ms()}`);
		const picked = await selectTasks(ctx, instruction, tasks);
		const names = picked.ids.map((id) => tasks.find((s) => s.id === id)?.name ?? id);
		dev?.stage(`② 선택 (${ctx.model?.id ?? "?"}): ${names.join(", ") || "없음"} — ${picked.reason.slice(0, 120)} · ${ms()}`);
		const ids = [...summaries.filter((s) => s.scope === "global").map((s) => s.id), ...picked.ids];
		const harnesses = ids.length ? (await callTool<{ harnesses: Harness[] }>("harness.get", { ids }, ctx.signal)).harnesses : [];
		dev?.stage(`③ harness.get: ${harnesses.map((h) => `${h.name} v${h.version} (단계 ${h.procedure.length}, 규칙 ${h.rules.filter((r) => r.active !== false).length}/${h.rules.length})`).join(", ") || "없음"} · ${ms()}`);
		const required = [...new Set(harnesses.flatMap((h) => h.procedure.flatMap((s) => s.requires ?? [])))];
		const missing = await missingBinaries(required, ctx.cwd);
		dev?.stage(`④ 환경 확인: ${required.length ? required.map((r) => `${r}${missing.includes(r) ? " ✗" : " ✓"}`).join(", ") : "필요한 바이너리 없음"} · ${ms()}`);
		const todo = new HarnessTodo(harnesses, new Set(missing));
		const applied = { instruction, harnesses, missing, todo };
		dev?.stage(`⑤ TODO: 절차 ${todo.items.length}단계 (핵심 ${todo.items.filter((i) => i.core).length}) → handoff TODO`);
		dev?.stage(`⑥ 적용: 시스템 프롬프트에 ${render(applied).length.toLocaleString()}자 추가 (/harness show)`);
		dev?.applied(todo);
		return applied;
	}

	pi.on("input", async (event, ctx) => {
		if (!enabled || event.source === "extension" || event.text.startsWith("/")) return { action: "continue" };
		current = undefined;
		callsSinceUpdate = nudges = stopReminders = 0;
		ctx.ui.setWidget("handoff-todo", undefined);
		dev = devMode ? new DevView(ctx) : undefined;
		dev?.start(event.text);
		ctx.ui.setStatus("handoff", "handoff: 하네스 요청 중…");
		let applied: Applied;
		try {
			applied = await prepare(ctx, event.text);
		} catch (e) {
			ctx.ui.setStatus("handoff", "handoff: 오류");
			dev?.stage(`✗ 오류: ${(e as Error).message}`);
			ctx.ui.notify(`rag 서버에서 하네스를 받지 못했습니다. 하네스 없이 진행합니다: ${(e as Error).message}`, "error");
			return { action: "continue" };
		}
		const tasks = applied.harnesses.filter((h) => h.scope === "task");
		ctx.ui.setStatus("handoff", `handoff: ${tasks.map((h) => `${h.name} v${h.version}`).join(", ") || "작업 하네스 없음"}`);
		if (!tasks.length) ctx.ui.notify("이 지시에 맞는 작업 하네스가 없습니다. 전역 규칙만 적용합니다 (하네스 자동 생성은 TODO).", "info");
		const blocked = tasks.flatMap((h) =>
			h.procedure
				.filter((s) => s.core && (s.requires ?? []).some((r) => applied.missing.includes(r)))
				.map((s) => `${h.name} / ${s.step}: ${(s.requires ?? []).filter((r) => applied.missing.includes(r)).join(", ")} 없음`),
		);
		if (blocked.length) {
			const go = await confirm(ctx, "handoff: 지금 환경에서 실행할 수 없는 핵심 단계", `${blocked.join("\n")}\n\n다른 방식으로 대체하지 않고 그대로 진행할까요?`);
			dev?.stage(`⑦ 실행 불가 핵심 단계 확인: ${go ? "진행" : "중단"} (${blocked.join("; ")})`);
			if (!go) {
				ctx.ui.notify("시작하지 않았습니다. 환경을 고친 뒤 다시 지시하세요.", "warning");
				return { action: "handled" };
			}
		}
		current = applied;
		showTodo(ctx);
		pi.appendEntry("handoff", {
			instruction: event.text,
			server: serverUrl,
			harnesses: applied.harnesses.map((h) => ({ id: h.id, name: h.name, version: h.version })),
			missing: applied.missing,
		});
		return { action: "continue" };
	});

	// rendered on every agent start, so a reminder turn sees the TODO as it is now
	pi.on("before_agent_start", async (event) => {
		if (!current) return;
		return { systemPrompt: `${event.systemPrompt}\n\n${render(current)}` };
	});

	// every tool call is classified into a procedure step and counted on the TODO
	pi.on("tool_call", async (event) => {
		if (!current || event.toolName === "handoff_todo") return;
		callsSinceUpdate++;
		dev?.toolCall(event.toolName, current.todo.observe(event.toolName, event.input));
	});

	// mid-run: open items and no TODO update for a while -> a reminder appended to this tool result
	pi.on("tool_result", async (event) => {
		if (!current || event.toolName === "handoff_todo" || callsSinceUpdate < NUDGE_AFTER || nudges >= MAX_NUDGES) return;
		const open = current.todo.open().length;
		if (!open) return;
		nudges++;
		callsSinceUpdate = 0;
		dev?.stage(`⟳ 작업 중 리마인더 ${nudges}/${MAX_NUDGES}: TODO ${open}개 열림`);
		const text = reminder(`handoff TODO 항목 ${open}개가 아직 열려 있다. 마지막 handoff_todo 갱신 뒤 끝낸 단계가 있으면 지금 done으로 표시하고, 아니면 계속 진행한다.`);
		return { content: [...event.content, { type: "text" as const, text }] };
	});

	// before pi stops: its final turn (no tool calls) leaves TODO items open -> a follow-up reminder, so the same run
	// continues (also in pi -p) to finish or mark them (like omp's todo completion reminder)
	pi.on("turn_end", async (event) => {
		const msg = event.message;
		if (!current?.todo.items.length || !("role" in msg) || msg.role !== "assistant") return;
		if (msg.stopReason === "aborted" || msg.stopReason === "error" || msg.content.some((c) => c.type === "toolCall")) return;
		const open = current.todo.open();
		if (!open.length || stopReminders >= MAX_STOP_REMINDERS) return;
		const said = msg.content.flatMap((c) => (c.type === "text" ? [c.text] : [])).join("").trim();
		if (/[?？]$/.test(said)) return; // waiting for the user's answer
		stopReminders++;
		dev?.stage(`⟳ 종료 전 리마인더 ${stopReminders}/${MAX_STOP_REMINDERS}: TODO ${open.length}개 열림`);
		pi.sendMessage(
			{
				customType: "handoff-todo-reminder",
				content: reminder(
					`handoff TODO에 끝나지 않은 항목 ${open.length}개가 있다:\n` +
						open.map((i) => `${i.id}. ${i.text}`).join("\n") +
						"\n수행했으면 handoff_todo done, 아직이면 계속 진행하고, 이번 지시에 해당하지 않으면 handoff_todo skip과 이유로 표시한다. 다른 방식으로 대체하지 않는다. 그다음 사용자에게 줄 최종 답변을 다시 쓴다.",
				),
				display: false,
			},
			{ deliverAs: "followUp" },
		);
	});

	pi.on("agent_end", async () => {
		dev?.finish();
		if (!current?.todo.items.length) return;
		pi.appendEntry("handoff-todo", {
			items: current.todo.items.map(({ id, harness, step, text, core, status, reason, runs }) => ({ id, harness, step, text, core, status, reason, runs })),
		});
	});

	pi.registerTool({
		name: "handoff_todo",
		label: "Handoff TODO",
		description:
			"Update the handoff TODO: the user's past procedure for this kind of task, listed in the system prompt with ids. " +
			"start = working on it now, done = finished, skip = not part of this instruction (reason required), add = a step this instruction needs that the list lacks, view = current list.",
		promptSnippet: "Track progress on the handoff TODO (the user's procedure for this task)",
		promptGuidelines: [
			"When a handoff TODO is in the system prompt, mark each step with handoff_todo as you go (start, done, or skip with a reason), in the same response as the real tool calls.",
		],
		parameters: Type.Object({
			op: StringEnum(["start", "done", "skip", "add", "view"] as const),
			ids: Type.Optional(Type.Array(Type.Number(), { description: "Item ids (start / done / skip)" })),
			text: Type.Optional(Type.String({ description: "New step (add)" })),
			reason: Type.Optional(Type.String({ description: "Why the step is not part of this instruction (skip)" })),
		}),
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			const text = (t: string) => ({ content: [{ type: "text" as const, text: t }], details: {} });
			if (!current?.todo.items.length) return text("이번 지시에는 handoff TODO가 없다.");
			const error = current.todo.update(params.op, params.ids ?? [], params.text, params.reason);
			if (!error) callsSinceUpdate = nudges = 0;
			showTodo(ctx);
			dev?.todoUpdate(`TODO ${params.op} ${(params.ids ?? []).join(",")}${params.text ? ` "${params.text}"` : ""}${error ? ` ✗ ${error}` : ""}`);
			return text(`${error ? `오류: ${error}\n` : ""}${current.todo.forModel()}`);
		},
	});

	pi.registerTool({
		name: "handoff_ask",
		label: "Handoff Ask",
		description:
			"Ask the user how they want this kind of task done when the handoff work method in the system prompt does not decide it, " +
			"or when one of its rules or core steps cannot be followed here.",
		promptSnippet: "Ask the user's established way of doing this task",
		promptGuidelines: ["Use handoff_ask instead of switching to a different method when a handoff rule or core step cannot be followed here."],
		parameters: Type.Object({ question: Type.String({ description: "One concrete question" }) }),
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			// TODO: ask the rag server first (answer from the harness's evidence episodes), then fall back to the user
			const text = (t: string) => ({ content: [{ type: "text" as const, text: t }], details: {} });
			if (!ctx.hasUI) return text("사용자에게 물을 수 없다. 작업을 멈추고 이 질문을 최종 답변에 남긴다.");
			const reply = await ctx.ui.input(`handoff: ${params.question}`, "답을 입력하세요");
			return text(reply ? `사용자 답: ${reply}` : "사용자가 답하지 않았다. 작업을 멈추고 질문을 최종 답변에 남긴다.");
		},
	});

	pi.registerCommand("harness", {
		description: "handoff: status | list | show | dev on|off | off | on",
		handler: async (args, ctx) => {
			const sub = args.trim() || "status";
			if (sub === "off" || sub === "on") {
				enabled = sub === "on";
				current = undefined;
				ctx.ui.setWidget("handoff-todo", undefined);
				ctx.ui.setStatus("handoff", enabled ? "handoff: 켜짐" : "handoff: 꺼짐");
			} else if (sub === "list") {
				const { harnesses } = await callTool<{ harnesses: Summary[] }>("harness.list", { project: project() });
				ctx.ui.notify(harnesses.map((h) => `${h.scope === "global" ? "[전역]" : "-"} ${h.name} v${h.version} (${h.id})`).join("\n") || "하네스 없음", "info");
			} else if (sub === "show") {
				ctx.ui.notify(current ? render(current) : "이번 지시에 적용된 하네스가 없습니다.", "info");
			} else if (sub === "dev on" || sub === "dev off") {
				devMode = sub === "dev on";
				if (!devMode) ctx.ui.setWidget("handoff-dev", undefined);
				ctx.ui.notify(`개발 모드 ${devMode ? "켜짐: 다음 지시부터 단계별로 표시" : "꺼짐"}`, "info");
			} else if (sub === "status") {
				const msg = current
					? `적용 중: ${current.harnesses.map((h) => `${h.name} v${h.version}`).join(", ")}` +
						(current.missing.length ? `\n이 환경에 없는 바이너리: ${current.missing.join(", ")}` : "") +
						(current.todo.items.length ? `\n${current.todo.forUser(devMode).join("\n")}` : "")
					: "이번 지시에 적용된 하네스가 없습니다.";
				ctx.ui.notify(`${msg}\n모드: ${devMode ? "개발" : "사용자"}  서버: ${serverUrl}  범위: ${JSON.stringify(project())}`, "info");
			} else {
				ctx.ui.notify(`알 수 없는 하위 명령: ${sub}`, "warning");
			}
		},
	});

	pi.on("session_shutdown", async () => {
		current = undefined;
	});
}
