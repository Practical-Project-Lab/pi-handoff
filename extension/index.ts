/**
 * pi-handoff: for every user instruction, choose the user's work method (harness) for it and apply it.
 *
 *   instruction ─▶ harness.list (rag server, MCP) .extend( local store's list ) (catalog.ts)
 *               ─▶ pick task harnesses with pi's current model ─▶ harness.get / local store
 *               ─▶ none fits: generate one from similar past episodes (generate.ts; rag /v1/search + pi's model)
 *               ─▶ applicability check (check.ts): environment (tools, programs, paths; code) and instruction
 *                  (rules / steps that do not fit, rules the instruction contradicts; pi's model) → the modified harness
 *               ─▶ loaded and modified harness printed; go on automatically (HANDOFF_AUTO_APPROVE) or after the user's ok
 *               ─▶ a generated harness is saved to the local store; every local harness used counts one use, and at
 *                  PUBLISH_AFTER uses it is published to the rag server (harness.publish), once
 *               ─▶ the modified procedure becomes the handoff TODO (todo.ts; like omp's todo, but seeded from the harness)
 *               ─▶ rules + TODO appended to pi's system prompt for this prompt; pi updates the TODO with handoff_todo
 *               ─▶ open items: a reminder after 12 tool calls with no TODO update, and before pi stops (at most 2)
 *
 * The server and the harness format (handoff.harness/v1): rag_db api/HARNESS.md; the client side: rag.ts.
 * TODO: answer handoff_ask from past episodes; until then handoff_ask goes straight to the user.
 *
 * Environment:
 *   HANDOFF_SERVER_URL    the project's rag server MCP endpoint (run.py sets it). Unset: the folder's server recorded
 *                         by run.py in <pi agent dir>/pi-handoff.json, so plain `pi` in a registered folder works
 *   HANDOFF_PROJECT       the project name (run.py sets it; else the registered folder's). Local harnesses live in
 *                         <pi agent dir>/pi-handoff/projects/<project>/harnesses/
 *   HANDOFF_PROJECT_REPO  only for a server shared by several projects: scope by repo_id (owner/name)
 *   HANDOFF_PROJECT_PATH  only for a server shared by several projects: scope by project path
 *   HANDOFF_AUTO_APPROVE  "1": apply the modified harness without asking (otherwise the user is asked; with no UI to
 *                         ask, pi does not start). Switch at runtime with `/harness approve auto|ask`.
 *   HANDOFF_MODE          "dev": developer mode (dev.ts) — each stage and every procedure step shown, mechanically;
 *                         default "user". Switch at runtime with `/harness dev on|off`.
 */

import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, sep } from "node:path";
import { StringEnum } from "@mariozechner/pi-ai";
import type { ExtensionAPI, ExtensionContext } from "@mariozechner/pi-coding-agent";
import { Type } from "typebox";
import { type Candidate, candidates, fetchHarnesses, type Origin, PUBLISH_AFTER, recordUse } from "./catalog.ts";
import { type Checked, checkEnvironment, checkInstruction, report } from "./check.ts";
import { DevView } from "./dev.ts";
import { generateHarness } from "./generate.ts";
import { askModel, type Harness, type Summary } from "./harness.ts";
import { type PastEpisode, type RagClient, ragClient } from "./rag.ts";
import { LocalStore } from "./store.ts";
import { HarnessTodo } from "./todo.ts";

const env = process.env;
const agentDir = env.PI_CODING_AGENT_DIR?.replace(/^~(?=\/|$)/, homedir()) ?? join(homedir(), ".pi", "agent");
const NUDGE_AFTER = 12; // tool calls without a handoff_todo update before reminding mid-run
const MAX_NUDGES = 2; // per TODO update
const MAX_STOP_REMINDERS = 2; // per instruction
const SEARCH_EPISODES = 15; // past episodes the generator looks at

interface Applied {
	instruction: string;
	checked: Checked; // the loaded harnesses and what the applicability check changed for this instruction
	todo: HarnessTodo;
	origin: Map<Harness, Origin | "new">;
	generated?: { harness: Harness; notes: string[]; searched: number };
	rag: RagClient;
	local: LocalStore;
}

// ---- the project and its rag server -----------------------------------------------------------------------------------

interface Server {
	url: string;
	project: string;
	root: string; // the project folder (registered folder, else cwd)
	how: string;
}

/** The deepest folder registered by run.py (`register`) that contains cwd. */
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

function serverFor(cwd: string): Server | undefined {
	const reg = registered(cwd);
	if (env.HANDOFF_SERVER_URL) {
		const project = env.HANDOFF_PROJECT ?? reg?.project;
		return project ? { url: env.HANDOFF_SERVER_URL, project, root: reg?.root ?? cwd, how: "HANDOFF_SERVER_URL" } : undefined;
	}
	return reg && { ...reg, how: "등록된 폴더" };
}

const localStore = (project: string) => new LocalStore(join(agentDir, "pi-handoff", "projects", project, "harnesses"));

// ---- rag server scope ----------------------------------------------------------------------------------------------------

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
	const listing = tasks.map((t) => `- ${t.id}: ${t.name} — ${t.trigger.slice(0, 300)}`).join("\n");
	const answer = await askModel(ctx, SELECT_PROMPT, `작업 종류:\n${listing}\n\n사용자 지시: ${instruction}`);
	const known = new Set(tasks.map((t) => t.id));
	const ids = Array.isArray(answer.ids) ? answer.ids.filter((id): id is string => typeof id === "string" && known.has(id)) : [];
	return { ids, reason: String(answer.reason ?? "") };
}

// ---- rendering the modified harness for pi ----------------------------------------------------------------------------

/** Active rules the applicability check kept for this instruction. */
function renderRules(checked: Checked, h: Harness): string[] {
	const kept = checked.rules.filter((r) => r.harness === h && !r.exclude).map((r) => r.rule);
	if (!kept.length) return [];
	const lines = ["### 규칙"];
	for (const r of kept) {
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
	const { checked } = applied;
	const lines = ["# 작업 방식 (handoff: 이 사용자의 과거 작업에서 정리한 하네스, 이번 지시에 맞게 확인됨)"];
	for (const h of checked.harnesses) {
		if (h.scope === "global") {
			lines.push("", "## 전역 규칙", ...renderRules(checked, h));
			continue;
		}
		lines.push("", `## ${h.name} (v${h.version})`, `적용 조건: ${h.trigger.slice(0, 200)}`);
		for (const l of h.loops ?? []) lines.push(`- 절차 반복: ${l.from} → ${l.to}`);
		lines.push(...renderRules(checked, h));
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
	let autoApprove = env.HANDOFF_AUTO_APPROVE === "1";
	let dev: DevView | undefined; // the instruction being worked on, in developer mode
	let callsSinceUpdate = 0; // tool calls since the last handoff_todo update
	let nudges = 0; // mid-run reminders since the last handoff_todo update
	let stopReminders = 0; // reminders at agent_end for this instruction

	/** The TODO widget; in developer mode the dev panel shows it (with tool-call counts) instead. */
	function showTodo(ctx: ExtensionContext): void {
		if (!ctx.hasUI || dev) return;
		ctx.ui.setWidget("handoff-todo", current?.todo.items.length ? current.todo.forUser(false) : undefined);
	}

	/** Shown to the user in both modes: a notification, or stderr without a UI. */
	function print(ctx: ExtensionContext, lines: string[], type: "info" | "warning" = "info"): void {
		if (ctx.hasUI) ctx.ui.notify(lines.join("\n"), type);
		else console.error(lines.map((l) => `[handoff] ${l}`).join("\n"));
	}

	async function missingPrograms(names: string[], cwd: string): Promise<Set<string>> {
		const safe = names.filter((n) => /^[\w.+-]+$/.test(n));
		const script = 'for b in "$@"; do command -v "$b" >/dev/null 2>&1 || echo "$b"; done';
		const r = await pi.exec("sh", ["-c", script, "sh", ...safe], { cwd, timeout: 10000 });
		return new Set(r.stdout.split("\n").map((s) => s.trim()).filter(Boolean));
	}

	async function prepare(ctx: ExtensionContext, instruction: string, server: Server): Promise<Applied> {
		let t = Date.now();
		const ms = () => `${Date.now() - t}ms${((t = Date.now()), "")}`;
		const rag = ragClient(server.url);
		const local = localStore(server.project);
		// 2-4. rag server list .extend( local list )
		const { list, ragError } = await candidates(rag, local, project(), ctx.signal);
		if (ragError) print(ctx, [`rag 서버 목록을 받지 못해 로컬 하네스만 씁니다: ${ragError}`], "warning");
		const count = (o: Origin, scope?: string) => list.filter((c) => c.origin === o && (!scope || c.scope === scope)).length;
		dev?.stage(`① 목록: rag ${count("rag")}개 (전역 ${count("rag", "global")})${ragError ? " ✗ 오류" : ""} + 로컬 ${count("local")}개 → ${list.length}개 · ${ms()}`);
		const tasks = list.filter((c) => c.scope === "task");
		const picked = await selectTasks(ctx, instruction, tasks);
		const names = picked.ids.map((id) => `${tasks.find((s) => s.id === id)?.name ?? id} (${tasks.find((s) => s.id === id)?.origin})`);
		dev?.stage(`② 선택 (${ctx.model?.id ?? "?"}): ${names.join(", ") || "없음"} — ${picked.reason.slice(0, 120)} · ${ms()}`);
		const chosen = [...list.filter((c) => c.scope === "global"), ...picked.ids.flatMap((id) => tasks.find((c) => c.id === id) ?? [])];
		const got = await fetchHarnesses(chosen, rag, local, ctx.signal);
		if (got.ragError) print(ctx, [`rag 서버에서 하네스를 받지 못했습니다: ${got.ragError}`], "warning");
		const origin = new Map<Harness, Origin | "new">(got.harnesses.map((x) => [x.harness, x.origin]));
		const harnesses = got.harnesses.map((x) => x.harness);
		dev?.stage(
			`③ 하네스: ${harnesses.map((h) => `${h.name} v${h.version} [${origin.get(h)}] (단계 ${h.procedure.length}, 규칙 ${h.rules.filter((r) => r.active !== false).length}/${h.rules.length})`).join(", ") || "없음"}` +
				`${got.missing.length ? ` / 서버에서 지워짐: ${got.missing.join(", ")}` : ""} · ${ms()}`,
		);
		// none fits: the agent generates one (kept locally once the user proceeds with it)
		let generated: Applied["generated"];
		if (!harnesses.some((h) => h.scope === "task")) {
			let episodes: PastEpisode[] = [];
			try {
				episodes = await rag.search(instruction, SEARCH_EPISODES, ctx.signal);
			} catch (e) {
				print(ctx, [`과거 에피소드를 검색하지 못해 지시만으로 하네스를 설계합니다: ${(e as Error).message}`], "warning");
			}
			try {
				const g = await generateHarness(ctx, instruction, episodes, { project: server.project, workdir: server.root, now: new Date() });
				generated = { ...g, searched: episodes.length };
				harnesses.push(g.harness);
				origin.set(g.harness, "new");
				dev?.stage(`②′ 생성 (${ctx.model?.id ?? "?"}): ${g.harness.name} — 검색 ${episodes.length}개 중 근거 ${g.harness.evidence.length}개, 단계 ${g.harness.procedure.map((s) => s.step).join(" → ")}, 규칙 ${g.harness.rules.length}개 (코드가 뺀 것 ${g.notes.length}) · ${ms()}`);
			} catch (e) {
				print(ctx, [`하네스를 만들지 못했습니다. 전역 규칙만 적용합니다: ${(e as Error).message}`], "warning");
				dev?.stage(`②′ 생성 실패: ${(e as Error).message}`);
			}
		}
		const checked = await checkEnvironment(harnesses, ctx.cwd, (names) => missingPrograms(names, ctx.cwd));
		const programs = [...checked.programs].map(([p, ok]) => `${p}${ok ? " ✓" : " ✗"}`).join(", ") || "없음";
		const blocked = checked.steps.filter((s) => s.blockers.length).map((s) => `S${s.id} ${s.step.step}`).join(", ") || "없음";
		dev?.stage(`④ 적용 검사 · 환경: 프로그램 ${programs} / 기록대로 못 하는 단계 ${blocked} · ${ms()}`);
		await checkInstruction(ctx, instruction, checked);
		// a rule the instruction explicitly contradicts in the rule's own situation: the user decides
		for (const r of checked.rules.filter((x) => x.conflict)) {
			const c = r.conflict!;
			const RULE = "규칙을 따른다";
			const choice = ctx.hasUI
				? await ctx.ui.select(`handoff: 규칙과 이번 지시가 충돌합니다 — R${r.id} ${r.rule.rule} (${c.reason})`, ["이번 지시를 따른다", RULE])
				: undefined;
			// UI: the user picks (closing the dialog keeps the rule); no UI: the latest instruction wins
			c.winner = !ctx.hasUI ? "instruction" : choice && choice !== RULE ? "instruction" : "rule";
			c.by = !ctx.hasUI ? "UI 없음: 최신 지시 우선" : choice ? "사용자 선택" : "선택 안 함: 규칙 유지";
			if (c.winner === "instruction") r.exclude = "충돌: 이번 지시를 따름";
		}
		const ins = checked.instruction;
		dev?.stage(`④ 적용 검사 · 지시 (${ctx.model?.id ?? "?"}): ${ins.error ? `실패 ${ins.error.slice(0, 80)}` : `규칙 ${ins.excludedRules}개, 단계 ${ins.excludedSteps}개 제외, 충돌 ${ins.conflicts}개`} · ${ms()}`);
		return { instruction, checked, todo: new HarnessTodo(checked.steps), origin, generated, rag, local };
	}

	function label(applied: Applied): (h: Harness) => string {
		return (h) => {
			const o = applied.origin.get(h);
			if (o === "new") return ` · 이번에 생성 (검색한 에피소드 ${applied.generated?.searched ?? 0}개 중 근거 ${h.evidence.length}개)`;
			if (o === "local") {
				const u = applied.local.usage(h.id);
				return ` · 로컬 (사용 ${u.uses}회${u.published ? ", rag에 올림" : ""})`;
			}
			return " · rag";
		};
	}

	/** Apply the modified harness? HANDOFF_AUTO_APPROVE: yes; otherwise the user decides; no UI to ask: do not start. */
	async function approval(ctx: ExtensionContext): Promise<"go" | "bare" | "stop"> {
		if (autoApprove) return "go";
		if (!ctx.hasUI) return "stop";
		const GO = "수정된 하네스로 진행";
		const BARE = "하네스 없이 진행";
		const choice = await ctx.ui.select("handoff: 위 수정된 하네스로 진행할까요?", [GO, BARE, "시작하지 않음"]);
		return choice === GO ? "go" : choice === BARE ? "bare" : "stop";
	}

	pi.on("input", async (event, ctx) => {
		if (!enabled || event.source === "extension" || event.text.startsWith("/")) return { action: "continue" };
		current = undefined;
		callsSinceUpdate = nudges = stopReminders = 0;
		ctx.ui.setWidget("handoff-todo", undefined);
		const server = serverFor(ctx.cwd);
		if (!server) {
			ctx.ui.setStatus("handoff", "handoff: 이 폴더의 프로젝트 없음");
			print(ctx, ["이 폴더의 프로젝트(rag 서버, 로컬 하네스)를 알 수 없어 하네스 없이 진행합니다. 프로젝트 폴더에서 python3 <pi-handoff>/run.py로 한 번 실행하면 연결됩니다."], "warning");
			return { action: "continue" };
		}
		dev = devMode ? new DevView(ctx) : undefined;
		dev?.start(event.text);
		dev?.stage(`프로젝트: ${server.project} · 서버 ${server.url} (${server.how}) · 로컬 ${localStore(server.project).dir}`);
		ctx.ui.setStatus("handoff", "handoff: 하네스 요청 중…");
		let applied: Applied;
		try {
			applied = await prepare(ctx, event.text, server);
		} catch (e) {
			ctx.ui.setStatus("handoff", "handoff: 오류");
			dev?.stage(`✗ 오류: ${(e as Error).message}`);
			ctx.ui.notify(`하네스를 준비하지 못했습니다. 하네스 없이 진행합니다: ${(e as Error).message}`, "error");
			return { action: "continue" };
		}
		const { checked } = applied;
		const tasks = checked.harnesses.filter((h) => h.scope === "task");
		if (checked.harnesses.length) {
			const notes = applied.generated?.notes.map((n) => `  ${n}`) ?? [];
			print(ctx, ["handoff 하네스", ...report(checked, label(applied)), ...(notes.length ? ["── 생성 때 코드가 뺀 것", ...notes] : [])]);
		}
		if (!tasks.length) ctx.ui.notify("이 지시에 맞는 작업 하네스가 없고 새로 만들지도 못했습니다. 전역 규칙만 적용합니다.", "info");
		else {
			const decision = await approval(ctx);
			const how = autoApprove ? "자동 (HANDOFF_AUTO_APPROVE)" : ctx.hasUI ? "사용자 선택" : "UI 없음";
			dev?.stage(`⑤ 진행 확인: ${{ go: "수정된 하네스로 진행", bare: "하네스 없이 진행", stop: "시작하지 않음" }[decision]} · ${how}`);
			if (decision === "stop") {
				print(ctx, [ctx.hasUI ? "시작하지 않았습니다." : "확인받을 UI가 없어 시작하지 않았습니다: HANDOFF_AUTO_APPROVE=1 (run.py --auto-approve)로 자동 진행합니다."], "warning");
				ctx.ui.setStatus("handoff", "handoff: 시작 안 함");
				return { action: "handled" };
			}
			if (decision === "bare") {
				ctx.ui.setStatus("handoff", "handoff: 이번 지시는 하네스 없음");
				return { action: "continue" };
			}
		}
		current = applied;
		// local harnesses: a generated one is kept; each use counts, and at PUBLISH_AFTER uses it goes to the rag server
		if (applied.generated) applied.local.save(applied.generated.harness);
		for (const h of tasks.filter((x) => applied.origin.get(x) !== "rag")) {
			const u = await recordUse(applied.local, applied.rag, h.id, new Date(), ctx.signal);
			const what =
				u.published ? ` → rag 서버에 올림 (harness.publish: ${u.published.stored ? "저장됨" : "이미 있음"})`
				: u.publishError ? ` → rag 서버에 올리지 못함, 다음 사용 때 다시: ${u.publishError}`
				: u.uses < PUBLISH_AFTER ? ` (${PUBLISH_AFTER}회가 되면 rag 서버에 올림)` : "";
			const line = `로컬 하네스 ${h.name}${applied.origin.get(h) === "new" ? " (새로 저장)" : ""}: 사용 ${u.uses}회${what}`;
			dev?.stage(`⑤′ ${line}`);
			if (u.published || u.publishError || applied.origin.get(h) === "new") print(ctx, [line], u.publishError ? "warning" : "info");
		}
		dev?.stage(`⑥ TODO: ${applied.todo.items.length}개 (건너뜀 ${applied.todo.items.length - applied.todo.open().length}) → handoff TODO`);
		dev?.stage(`⑦ 적용: 시스템 프롬프트에 ${render(applied).length.toLocaleString()}자 추가 (/harness show)`);
		dev?.applied(applied.todo);
		ctx.ui.setStatus("handoff", `handoff: ${tasks.map((h) => `${h.name} v${h.version}`).join(", ") || "전역 규칙만"}`);
		showTodo(ctx);
		pi.appendEntry("handoff", {
			instruction: event.text,
			server: server.url,
			harnesses: checked.harnesses.map((h) => ({ id: h.id, name: h.name, version: h.version, origin: applied.origin.get(h) })),
			excluded_rules: checked.rules.filter((r) => r.exclude).map((r) => ({ harness: r.harness.id, rule: r.rule.id, reason: r.exclude })),
			excluded_steps: checked.steps.filter((s) => s.exclude).map((s) => ({ harness: s.harness.id, step: s.step.step, reason: s.exclude })),
			blocked_steps: checked.steps.filter((s) => s.blockers.length && !s.exclude).map((s) => ({ harness: s.harness.id, step: s.step.step, blockers: s.blockers })),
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
		description: "handoff: status | list | show | approve auto|ask | dev on|off | off | on",
		handler: async (args, ctx) => {
			const sub = args.trim() || "status";
			if (sub === "off" || sub === "on") {
				enabled = sub === "on";
				current = undefined;
				ctx.ui.setWidget("handoff-todo", undefined);
				ctx.ui.setStatus("handoff", enabled ? "handoff: 켜짐" : "handoff: 꺼짐");
			} else if (sub === "list") {
				const server = serverFor(ctx.cwd);
				if (!server) return ctx.ui.notify("이 폴더의 프로젝트를 알 수 없습니다.", "warning");
				const local = localStore(server.project);
				const { list, ragError } = await candidates(ragClient(server.url), local, project());
				const line = (c: Candidate) => {
					const u = c.origin === "local" ? local.usage(c.id) : undefined;
					const where = u ? `로컬 ${u.uses}회${u.published ? ", rag에 올림" : ""}` : "rag";
					return `${c.scope === "global" ? "[전역]" : "-"} ${c.name} v${c.version} (${c.id} · ${where})`;
				};
				ctx.ui.notify([...list.map(line), ...(ragError ? [`rag 서버 오류: ${ragError}`] : [])].join("\n") || "하네스 없음", "info");
			} else if (sub === "show") {
				ctx.ui.notify(current ? [...report(current.checked, label(current)), "── 시스템 프롬프트에 붙인 내용", render(current)].join("\n") : "이번 지시에 적용된 하네스가 없습니다.", "info");
			} else if (sub === "approve auto" || sub === "approve ask") {
				autoApprove = sub === "approve auto";
				ctx.ui.notify(autoApprove ? "하네스 확인 후 자동으로 진행합니다." : "하네스 확인 후 진행 여부를 묻습니다.", "info");
			} else if (sub === "dev on" || sub === "dev off") {
				devMode = sub === "dev on";
				if (!devMode) ctx.ui.setWidget("handoff-dev", undefined);
				ctx.ui.notify(`개발 모드 ${devMode ? "켜짐: 다음 지시부터 단계별로 표시" : "꺼짐"}`, "info");
			} else if (sub === "status") {
				const blocked = current?.checked.steps.filter((s) => s.blockers.length && !s.exclude) ?? [];
				const msg = current
					? `적용 중: ${current.checked.harnesses.map((h) => `${h.name} v${h.version}`).join(", ")}` +
						(blocked.length ? `\n기록대로 못 하는 핵심 단계: ${blocked.map((s) => `S${s.id} ${s.step.step} (${s.blockers.join(", ")})`).join(", ")}` : "") +
						(current.todo.items.length ? `\n${current.todo.forUser(devMode).join("\n")}` : "")
					: "이번 지시에 적용된 하네스가 없습니다.";
				const approve = autoApprove ? "자동 진행" : "확인 후 진행";
				const server = serverFor(ctx.cwd);
				const where = server ? `${server.project} · ${server.url} (${server.how})` : "연결 없음";
				ctx.ui.notify(`${msg}\n모드: ${devMode ? "개발" : "사용자"}  하네스 확인: ${approve}  서버: ${where}  범위: ${JSON.stringify(project())}`, "info");
			} else {
				ctx.ui.notify(`알 수 없는 하위 명령: ${sub}`, "warning");
			}
		},
	});

	pi.on("session_shutdown", async () => {
		current = undefined;
	});
}
