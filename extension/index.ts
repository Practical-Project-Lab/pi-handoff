/**
 * pi-handoff: for every user instruction, choose the user's work method (harness) for it and apply it.
 *
 *   instruction ─▶ harness.list (rag server, MCP) .extend( local store's list ) (catalog.ts)
 *               ─▶ pick task harnesses with pi's current model ─▶ harness.get / local store
 *               ─▶ applicability check (check.ts): environment (tools, programs, paths; code) and instruction
 *                  (rules / steps that do not fit, rules the instruction contradicts; pi's model) → the modified harness
 *               ─▶ loaded and modified harness printed; go on automatically (HANDOFF_AUTO_APPROVE) or after the user's ok
 *               ─▶ none fits: pi's first tool call is handoff_harness create (author.ts): the harness for this
 *                  instruction and its category, written by pi like omp's todo, the existing harnesses as reference;
 *                  other tools are blocked until then
 *               ─▶ the procedure becomes the handoff TODO (todo.ts); pi records each step's detail on done, and may
 *                  change step titles / rules (handoff_todo add, handoff_harness revise)
 *               ─▶ run end (lifecycle.ts): details to the rag server; titles and rules unchanged → stays as classified;
 *                  changed → classified again (update / another harness in the category / new category); every local
 *                  harness used counts one use, published to the rag server at PUBLISH_AFTER uses (catalog.ts)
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
 *   HANDOFF_AUTO_APPROVE  "1": apply the (modified or authored) harness without asking (otherwise the user is asked;
 *                         with no UI to ask, pi does not start). Switch at runtime with `/harness approve auto|ask`.
 *   HANDOFF_MODE          "dev": developer mode (dev.ts) — each stage and every procedure step shown, mechanically;
 *                         default "user". Switch at runtime with `/harness dev on|off`.
 */

import { existsSync, readFileSync } from "node:fs";
import { homedir } from "node:os";
import { join, sep } from "node:path";
import { StringEnum } from "@mariozechner/pi-ai";
import type { ExtensionAPI, ExtensionContext } from "@mariozechner/pi-coding-agent";
import { Type } from "typebox";
import { type AuthorInput, authorHarness, referenceText, STEP_KINDS, toRules, toSteps } from "./author.ts";
import { type Candidate, candidates, fetchHarnesses, type Origin } from "./catalog.ts";
import { type Checked, checkEnvironment, checkInstruction, report } from "./check.ts";
import { DevView } from "./dev.ts";
import { askModel, categoryOf, type Harness, type Rule, type Summary } from "./harness.ts";
import { DECIDE_PROMPT, finalize, readDecision } from "./lifecycle.ts";
import { type RagClient, ragClient } from "./rag.ts";
import { STEP_NAMES, stepSequence } from "./steps.ts";
import { LocalStore } from "./store.ts";
import { HarnessTodo } from "./todo.ts";

const env = process.env;
const agentDir = env.PI_CODING_AGENT_DIR?.replace(/^~(?=\/|$)/, homedir()) ?? join(homedir(), ".pi", "agent");
const NUDGE_AFTER = 12; // tool calls without a handoff_todo update before reminding mid-run
const MAX_NUDGES = 2; // per TODO update
const MAX_STOP_REMINDERS = 2; // per instruction
const REFERENCE_MAX = 20; // existing task harnesses shown to pi when it authors one (harness.get takes 20)
// tools pi may call before it has authored the harness
const BEFORE_HARNESS: Record<string, true> = { handoff_harness: true, handoff_episodes: true, handoff_details: true, handoff_ask: true };

interface Applied {
	instruction: string;
	server: Server;
	checked: Checked; // the loaded harnesses and what the applicability check changed for this instruction
	todo: HarnessTodo;
	origin: Map<Harness, Origin | "new">;
	rules: Map<string, Rule[]>; // harness id -> its rules as the run has them (steps live in the TODO)
	titles: Map<string, { name: string; trigger: string }>; // harness id -> name / trigger after handoff_harness revise
	candidates: Candidate[]; // the merged list this instruction chose from
	reference: Harness[]; // existing task harnesses, when pi has to author one
	awaiting: boolean; // no harness fits: pi has to call handoff_harness create (or none) first
	finalized: boolean;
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

/** Each project has its own rag server, so no scope by default; a shared server needs one. */
function project(): Record<string, string> {
	if (env.HANDOFF_PROJECT_REPO) return { repo_id: env.HANDOFF_PROJECT_REPO };
	if (env.HANDOFF_PROJECT_PATH) return { path: env.HANDOFF_PROJECT_PATH };
	return {};
}

// ---- choosing task harnesses with pi's current model ------------------------------------------------------------------

const SELECT_PROMPT = `사용자 지시를 아래 작업 하네스 중 해당하는 것에 매칭한다. 하네스는 카테고리(작업 종류)별로 묶여 있고, 한 카테고리에 상황이 다른 하네스가 여러 개 있을 수 있다.
- 지시의 주된 작업에 맞는 하네스 하나를 먼저 고른다. 같은 카테고리 안에서는 지시의 상황에 맞는 것을 고른다. 그 작업만으로 지시를 끝낼 수 없고 지시가 다른 종류의 작업을 별도 단계로 명시할 때만 추가로 고르며, 수행 순서대로 적는다. 결과를 보고하는 것은 모든 작업에 포함되므로 그 자체로 추가 근거가 되지 않는다.
- 어느 것도 맞지 않으면 빈 배열.
JSON만 출력: {"ids": ["..."], "reason": "..."}`;

async function selectTasks(ctx: ExtensionContext, instruction: string, tasks: Summary[]): Promise<{ ids: string[]; reason: string }> {
	if (!tasks.length) return { ids: [], reason: "작업 하네스 없음" };
	const listing = tasks.map((t) => `- ${t.id} [${categoryOf(t)}]: ${t.name} — ${t.trigger.slice(0, 300)}`).join("\n");
	const answer = await askModel(ctx, SELECT_PROMPT, `작업 하네스:\n${listing}\n\n사용자 지시: ${instruction}`);
	const known = new Set(tasks.map((t) => t.id));
	const ids = Array.isArray(answer.ids) ? answer.ids.filter((id): id is string => typeof id === "string" && known.has(id)) : [];
	return { ids, reason: String(answer.reason ?? "") };
}

// ---- rendering for pi ---------------------------------------------------------------------------------------------------

/** The harness's rules as the run has them, minus the ones the applicability check excluded for this instruction. */
function renderRules(applied: Applied, h: Harness): string[] {
	const excluded = new Set(applied.checked.rules.filter((r) => r.harness === h && r.exclude).map((r) => r.rule));
	const kept = (applied.rules.get(h.id) ?? []).filter((r) => !excluded.has(r));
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

const TODO_GUIDE =
	"이 작업의 하네스 절차로 만든 목록이다. 사용자 화면에도 진행 상태와 함께 보인다. 순서대로 진행하며 `handoff_todo`로 갱신한다: 단계를 시작할 때 start, 끝나면 done과 detail(이 단계에서 이번에 실제로 한 일: 고친 파일, 실행한 명령, 결과를 한두 문장), 이번 지시에 해당하지 않으면 skip과 이유. 갱신은 실제 작업 도구 호출과 같은 응답에서 한다. " +
	"단계 제목은 이 작업 종류에 계속 쓰는 절차다. 이번 작업에 필요한 단계가 없으면 add로 넣고, 단계나 규칙 자체를 바꿔야 하면 handoff_harness revise로 바꾼다. 바뀐 하네스는 작업이 끝난 뒤 다시 분류된다.";

function authorGuide(applied: Applied): string[] {
	const categories = [...new Set(applied.reference.map(categoryOf))];
	return [
		"",
		"# 하네스 작성 (handoff)",
		"이 지시에 맞는 하네스가 없다. 다른 도구를 쓰기 전에 `handoff_harness`를 op: create로 호출해 이 작업의 하네스를 작성한다(omp의 todo처럼 이 지시를 어떤 단계로, 어떤 순서로 할지). 작성하면 그 단계가 handoff TODO가 되고, 그때부터 다른 도구를 쓸 수 있다.",
		"- category: 아래 기존 카테고리 중 같은 작업 종류가 있으면 그 이름, 없으면 새 이름과 new_category: true.",
		"- name, trigger: 이번 지시 하나가 아니라 같은 종류의 지시 전체에 쓸 이름과 적용 조건.",
		"- steps: 단계 제목을 순서대로. 제목은 다음에도 쓸 절차(예: 프로젝트 폴더 확인 및 수정할 부분 확정 → 코드 수정 → 실험 → 결과 보고서 작성)이고, 이번에 고칠 파일 같은 세부는 넣지 않는다(세부는 작업 중 done의 detail). 각 단계의 kind는 맞는 것이 있으면 단계 종류 중 하나, core는 이 작업 종류에서 빠지면 안 되는 단계.",
		"- rules: 사용자가 지시에서 말한, 같은 종류의 작업에 계속 적용할 금지·필수 규칙만, 적용 상황(condition)과 함께. 없으면 빈 배열.",
		"- 기존 하네스를 참고한다. 필요하면 handoff_episodes(과거 에피소드), handoff_details(하네스의 실행 디테일)로 볼 수 있다. 꼭 볼 필요는 없다.",
		"- 절차가 필요 없는 지시(단순한 질문, 한 줄 답)면 op: none과 reason.",
		`단계 종류: ${STEP_KINDS}`,
		`기존 카테고리: ${categories.join(", ") || "없음"}`,
		"기존 하네스:",
		...(applied.reference.length ? referenceText(applied.reference) : ["(없음)"]),
	];
}

function render(applied: Applied): string {
	const lines = ["# 작업 방식 (handoff: 이 사용자의 작업 하네스, 이번 지시에 맞게 확인됨)"];
	for (const h of applied.checked.harnesses) {
		if (h.scope === "global") {
			lines.push("", "## 전역 규칙", ...renderRules(applied, h));
			continue;
		}
		lines.push("", `## ${h.name} (v${h.version}, 카테고리 ${categoryOf(h)})`, `적용 조건: ${h.trigger.slice(0, 200)}`);
		for (const l of h.loops ?? []) lines.push(`- 절차 반복: ${l.from} → ${l.to}`);
		lines.push(...renderRules(applied, h));
		if (h.done_when.length) lines.push("### 완료 조건", ...h.done_when.map((d) => `- ${d}`));
		for (const c of h.clarifications ?? []) lines.push(`- 보충(${c.question.slice(0, 60)}): ${[...c.steps, ...c.rules].join("; ")}`);
	}
	if (applied.awaiting) lines.push(...authorGuide(applied));
	if (applied.todo.items.length) lines.push("", "# 작업 목록 (handoff TODO)", TODO_GUIDE, applied.todo.forModel());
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
const text = (t: string) => ({ content: [{ type: "text" as const, text: t }], details: {} });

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
		const names = picked.ids.map((id) => {
			const c = tasks.find((s) => s.id === id);
			return `${c?.name ?? id} [${c ? categoryOf(c) : "?"} · ${c?.origin}]`;
		});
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
		// none fits: pi authors one (handoff_harness create); the existing task harnesses are its reference
		const awaiting = !harnesses.some((h) => h.scope === "task");
		const reference = awaiting ? (await fetchHarnesses(tasks.slice(0, REFERENCE_MAX), rag, local, ctx.signal)).harnesses.map((x) => x.harness) : [];
		if (awaiting) dev?.stage(`②′ 맞는 하네스 없음 → pi가 handoff_harness로 작성 (참고 하네스 ${reference.length}개, 카테고리 ${new Set(reference.map(categoryOf)).size}개)`);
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
		const rules = new Map(harnesses.map((h) => [h.id, h.rules.filter((r) => r.active !== false)]));
		return { instruction, server, checked, todo: new HarnessTodo(checked.steps), origin, rules, titles: new Map(), candidates: list, reference, awaiting, finalized: false, rag, local };
	}

	function label(applied: Applied): (h: Harness) => string {
		return (h) => {
			const o = applied.origin.get(h);
			const cat = ` · 카테고리 ${categoryOf(h)}`;
			if (o === "new") return `${cat} · 이번에 pi가 작성`;
			if (o === "local") {
				const u = applied.local.usage(h.id);
				return `${cat} · 로컬 (사용 ${u.uses}회${u.published ? ", rag에 올림" : ""})`;
			}
			return `${cat} · rag`;
		};
	}

	/** Apply the harness? HANDOFF_AUTO_APPROVE: yes; otherwise the user decides; no UI to ask: do not start. */
	async function approval(ctx: ExtensionContext, question: string): Promise<"go" | "bare" | "stop"> {
		if (autoApprove) return "go";
		if (!ctx.hasUI) return "stop";
		const GO = "이 하네스로 진행";
		const BARE = "하네스 없이 진행";
		const choice = await ctx.ui.select(question, [GO, BARE, "시작하지 않음"]);
		return choice === GO ? "go" : choice === BARE ? "bare" : "stop";
	}

	const howApproved = (ctx: ExtensionContext) => (autoApprove ? "자동 (HANDOFF_AUTO_APPROVE)" : ctx.hasUI ? "사용자 선택" : "UI 없음");
	const noUiStop = "확인받을 UI가 없어 시작하지 않았습니다: HANDOFF_AUTO_APPROVE=1 (run.py --auto-approve)로 자동 진행합니다.";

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
		if (checked.harnesses.length) print(ctx, ["handoff 하네스", ...report(checked, label(applied))]);
		if (tasks.length) {
			const decision = await approval(ctx, "handoff: 위 수정된 하네스로 진행할까요?");
			dev?.stage(`⑤ 진행 확인: ${{ go: "하네스로 진행", bare: "하네스 없이 진행", stop: "시작하지 않음" }[decision]} · ${howApproved(ctx)}`);
			if (decision === "stop") {
				print(ctx, [ctx.hasUI ? "시작하지 않았습니다." : noUiStop], "warning");
				ctx.ui.setStatus("handoff", "handoff: 시작 안 함");
				return { action: "handled" };
			}
			if (decision === "bare") {
				ctx.ui.setStatus("handoff", "handoff: 이번 지시는 하네스 없음");
				return { action: "continue" };
			}
		} else print(ctx, ["이 지시에 맞는 작업 하네스가 없습니다. pi가 먼저 하네스를 작성합니다."]);
		current = applied;
		dev?.stage(`⑥ TODO: ${applied.todo.items.length}개 (건너뜀 ${applied.todo.items.length - applied.todo.open().length}) → handoff TODO`);
		dev?.stage(`⑦ 적용: 시스템 프롬프트에 ${render(applied).length.toLocaleString()}자 추가 (/harness show)`);
		dev?.applied(applied.todo);
		ctx.ui.setStatus("handoff", `handoff: ${tasks.map((h) => `${h.name} v${h.version}`).join(", ") || "하네스 작성 대기"}`);
		showTodo(ctx);
		pi.appendEntry("handoff", {
			instruction: event.text,
			server: server.url,
			harnesses: checked.harnesses.map((h) => ({ id: h.id, name: h.name, category: categoryOf(h), version: h.version, origin: applied.origin.get(h) })),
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

	// before the harness exists, only the handoff tools run; after, every tool call is classified and counted on the TODO
	pi.on("tool_call", async (event) => {
		if (!current) return;
		if (current.awaiting && !Object.hasOwn(BEFORE_HARNESS, event.toolName)) {
			dev?.stage(`⛔ ${event.toolName} 막음: 하네스 작성 전`);
			return { block: true, reason: "먼저 handoff_harness를 op: create로 호출해 이 작업의 하네스를 작성한다 (절차가 필요 없는 지시면 op: none)." };
		}
		if (event.toolName.startsWith("handoff_")) return;
		callsSinceUpdate++;
		dev?.toolCall(event.toolName, current.todo.observe(event.toolName, event.input));
	});

	// mid-run: open items and no TODO update for a while -> a reminder appended to this tool result
	pi.on("tool_result", async (event) => {
		if (!current || event.toolName.startsWith("handoff_") || callsSinceUpdate < NUDGE_AFTER || nudges >= MAX_NUDGES) return;
		const open = current.todo.open().length;
		if (!open) return;
		nudges++;
		callsSinceUpdate = 0;
		dev?.stage(`⟳ 작업 중 리마인더 ${nudges}/${MAX_NUDGES}: TODO ${open}개 열림`);
		const note = reminder(`handoff TODO 항목 ${open}개가 아직 열려 있다. 마지막 handoff_todo 갱신 뒤 끝낸 단계가 있으면 지금 done과 detail로 표시하고, 아니면 계속 진행한다.`);
		return { content: [...event.content, { type: "text" as const, text: note }] };
	});

	// before pi stops: no harness authored yet, or TODO items still open -> a follow-up reminder, so the same run
	// continues (also in pi -p) (like omp's todo completion reminder)
	pi.on("turn_end", async (event) => {
		const msg = event.message;
		if (!current || !("role" in msg) || msg.role !== "assistant") return;
		if (msg.stopReason === "aborted" || msg.stopReason === "error" || msg.content.some((c) => c.type === "toolCall")) return;
		const open = current.todo.open();
		if ((!current.awaiting && !open.length) || stopReminders >= MAX_STOP_REMINDERS) return;
		const said = msg.content.flatMap((c) => (c.type === "text" ? [c.text] : [])).join("").trim();
		if (/[?？]$/.test(said)) return; // waiting for the user's answer
		stopReminders++;
		dev?.stage(`⟳ 종료 전 리마인더 ${stopReminders}/${MAX_STOP_REMINDERS}: ${current.awaiting ? "하네스 미작성" : `TODO ${open.length}개 열림`}`);
		const body = current.awaiting
			? "이 지시의 handoff 하네스를 아직 작성하지 않았다. handoff_harness를 op: create로 호출해 작성하고 그 절차대로 진행하거나, 절차가 필요 없는 지시였으면 op: none과 이유로 표시한다. 그다음 사용자에게 줄 최종 답변을 다시 쓴다."
			: `handoff TODO에 끝나지 않은 항목 ${open.length}개가 있다:\n${open.map((i) => `${i.id}. ${i.step.step}`).join("\n")}\n수행했으면 handoff_todo done과 detail, 아직이면 계속 진행하고, 이번 지시에 해당하지 않으면 handoff_todo skip과 이유로 표시한다. 다른 방식으로 대체하지 않는다. 그다음 사용자에게 줄 최종 답변을 다시 쓴다.`;
		pi.sendMessage({ customType: "handoff-todo-reminder", content: reminder(body), display: false }, { deliverAs: "followUp" });
	});

	// run end: details to the rag server; a harness whose titles or rules changed is classified again
	pi.on("agent_end", async (_event, ctx) => {
		dev?.finish();
		const applied = current;
		if (!applied || applied.finalized) return;
		applied.finalized = true;
		// pi -p tears the session down while this runs: take what is needed from ctx now
		const ui = ctx.hasUI ? ctx.ui : undefined;
		const model = { model: ctx.model, modelRegistry: ctx.modelRegistry, signal: undefined };
		if (applied.todo.items.length)
			pi.appendEntry("handoff-todo", {
				items: applied.todo.items.map(({ id, harnessId, step, core, status, reason, detail, runs }) => ({ id, harness: harnessId, step: step.step, core, status, reason, detail, runs })),
			});
		const used = applied.checked.harnesses.filter((h) => h.scope === "task");
		const categories = [...new Set([...applied.candidates.map(categoryOf), ...used.map(categoryOf)])];
		const lines: string[] = [];
		for (const h of used) {
			const siblingIds = applied.candidates.filter((c) => c.scope === "task" && c.id !== h.id && categoryOf(c) === categoryOf(h));
			const siblings = (await fetchHarnesses(siblingIds, applied.rag, applied.local)).harnesses.map((x) => x.harness);
			const out = await finalize(
				{
					harness: h,
					origin: applied.origin.get(h) ?? "rag",
					...applied.titles.get(h.id),
					steps: applied.todo.stepsOf(h.id),
					rules: applied.rules.get(h.id) ?? [],
					run: applied.todo.runSteps(h.id),
				},
				{
					instruction: applied.instruction,
					project: applied.server.project,
					workdir: applied.server.root,
					now: new Date(),
					rag: applied.rag,
					local: applied.local,
					siblings,
					categories,
					decide: async (t) => readDecision(await askModel(model, DECIDE_PROMPT, t)),
				},
			);
			lines.push(...out.lines);
		}
		if (lines.length) {
			for (const l of lines) dev?.stage(`⑧ ${l}`);
			const all = ["handoff 작업 종료", ...lines.map((l) => `  ${l}`)];
			if (ui) ui.notify(all.join("\n"), lines.some((l) => l.includes("못함")) ? "warning" : "info");
			else console.error(all.map((l) => `[handoff] ${l}`).join("\n"));
		}
	});

	pi.registerTool({
		name: "handoff_harness",
		label: "Handoff Harness",
		description:
			"The handoff harness of this instruction (its procedure: step titles in order, rules, done criteria). " +
			"create = no harness fits (the system prompt says so): write one, with its category; call it before any other tool. " +
			"revise = change the step titles or rules of the harness in use (not the per-run detail of a step). none = this instruction needs no procedure.",
		promptSnippet: "Write or revise the handoff harness (procedure) of this task",
		promptGuidelines: [
			"When the system prompt says no handoff harness fits, call handoff_harness with op create (or none) before any other tool.",
		],
		parameters: Type.Object({
			op: StringEnum(["create", "revise", "none"] as const),
			category: Type.Optional(Type.String({ description: "create: an existing category name, or a new one with new_category" })),
			new_category: Type.Optional(Type.Boolean()),
			name: Type.Optional(Type.String({ description: "create / revise: the harness name (the task type it is for)" })),
			trigger: Type.Optional(Type.String({ description: "create / revise: which instructions the harness is for" })),
			steps: Type.Optional(
				Type.Array(
					Type.Object({
						title: Type.String({ description: "step title, kept across runs (no per-run details)" }),
						capability: Type.Optional(Type.String({ description: "what the step does" })),
						kind: Type.Optional(StringEnum(STEP_NAMES, { description: "which step kind the title is (system prompt: 단계 종류)" })),
						core: Type.Optional(Type.Boolean({ description: "the task type cannot skip it" })),
					}),
				),
			),
			rules: Type.Optional(
				Type.Array(Type.Object({ kind: StringEnum(["prohibition", "requirement"] as const), rule: Type.String(), condition: Type.String({ description: "the situation it applies in" }) })),
			),
			done_when: Type.Optional(Type.Array(Type.String())),
			harness_id: Type.Optional(Type.String({ description: "revise: id of the harness in use; omit for the first one" })),
			reason: Type.Optional(Type.String({ description: "none: why no procedure is needed" })),
		}),
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			const applied = current;
			if (!applied) return text("이번 지시에는 handoff가 없다.");
			if (params.op === "none") {
				if (!applied.awaiting) return text("이미 하네스가 있다. none은 하네스를 작성하기 전에만 쓴다.");
				applied.awaiting = false;
				dev?.stage(`하네스 없이 진행 (pi 판단): ${params.reason ?? ""}`);
				ctx.ui.setStatus("handoff", "handoff: 이번 지시는 하네스 없음");
				return text("하네스 없이 진행한다.");
			}
			if (params.op === "create") {
				if (!applied.awaiting) return text("이미 하네스가 있다. 바꾸려면 op: revise.");
				const categories = [...new Set(applied.candidates.map(categoryOf))];
				const made = authorHarness(params as AuthorInput, { project: applied.server.project, workdir: applied.server.root, now: new Date(), categories });
				if ("error" in made) return text(`오류: ${made.error}`);
				const h = made.harness;
				const exists = categories.includes(categoryOf(h));
				print(ctx, [
					"handoff 하네스 (pi가 작성)",
					`[작업] ${h.name} · 카테고리 ${categoryOf(h)} (${exists ? "기존" : "새"})`,
					...h.procedure.map((s, i) => `  ${i + 1}. ${s.core ? "[핵심] " : ""}${s.step}${s.kind ? ` (${s.kind})` : ""}`),
					...h.rules.map((r) => `  ${r.id} ${r.kind === "prohibition" ? "금지" : "필수"}: ${r.rule} (적용: ${r.condition})`),
					...made.notes.map((n) => `  (코드가 뺀 것) ${n}`),
				]);
				const decision = await approval(ctx, "handoff: pi가 작성한 위 하네스로 진행할까요?");
				dev?.stage(`⑤ 작성한 하네스 ${h.name} [${categoryOf(h)}${exists ? "" : ", 새 카테고리"}] 진행 확인: ${decision} · ${howApproved(ctx)}`);
				applied.awaiting = false;
				if (decision === "stop") {
					print(ctx, [ctx.hasUI ? "시작하지 않았습니다." : noUiStop], "warning");
					ctx.abort();
					return text("사용자가 시작하지 않기로 했다. 작업을 멈춘다.");
				}
				if (decision === "bare") return text("사용자가 하네스 없이 진행하기로 했다.");
				applied.checked.harnesses.push(h);
				applied.origin.set(h, "new");
				applied.rules.set(h.id, h.rules);
				applied.todo.addHarness(h.id, h.name, h.procedure);
				ctx.ui.setStatus("handoff", `handoff: ${h.name} (작성)`);
				showTodo(ctx);
				dev?.applied(applied.todo);
				const rules = renderRules(applied, h);
				return text(`하네스를 적용한다. 이제 다른 도구를 쓸 수 있다.\n${rules.join("\n")}\n\n# handoff TODO\n${TODO_GUIDE}\n${applied.todo.forModel()}`);
			}
			// revise
			const tasks = applied.checked.harnesses.filter((h) => h.scope === "task");
			const target = tasks.find((h) => h.id === params.harness_id) ?? (params.harness_id ? undefined : tasks[0]);
			if (!target) return text(`고칠 하네스가 없다${params.harness_id ? `: ${params.harness_id}` : ""}.`);
			const notes: string[] = [];
			if (params.steps) {
				const steps = toSteps(params.steps, notes);
				if (!steps.length) return text("오류: steps가 비어 있다.");
				applied.todo.replaceSteps(target.id, steps);
			}
			if (params.rules) applied.rules.set(target.id, toRules(params.rules, notes));
			if (params.name?.trim() || params.trigger?.trim())
				applied.titles.set(target.id, { name: params.name?.trim() || target.name, trigger: params.trigger?.trim() || target.trigger });
			showTodo(ctx);
			dev?.todoUpdate(`하네스 revise ${target.name}: ${params.steps ? "단계" : ""}${params.steps && params.rules ? "·" : ""}${params.rules ? "규칙" : ""}${notes.length ? ` (${notes.join("; ")})` : ""}`);
			return text(`${notes.length ? `참고: ${notes.join("; ")}\n` : ""}${renderRules(applied, target).join("\n")}\n\n${applied.todo.forModel()}`);
		},
	});

	pi.registerTool({
		name: "handoff_todo",
		label: "Handoff TODO",
		description:
			"Update the handoff TODO: this task's harness procedure, listed with ids. " +
			"start = working on it now, done = finished (detail: what was actually done in this step this time), skip = not part of this instruction (reason required), " +
			"add = a step title this kind of task needs that the list lacks (after: put it after that id), view = current list.",
		promptSnippet: "Track progress on the handoff TODO (the procedure of this task)",
		promptGuidelines: [
			"When a handoff TODO is in the system prompt, mark each step with handoff_todo as you go (start, done with detail, or skip with a reason), in the same response as the real tool calls.",
		],
		parameters: Type.Object({
			op: StringEnum(["start", "done", "skip", "add", "view"] as const),
			ids: Type.Optional(Type.Array(Type.Number(), { description: "Item ids (start / done / skip)" })),
			detail: Type.Optional(Type.String({ description: "done: what this step did this time (files, commands, results)" })),
			reason: Type.Optional(Type.String({ description: "skip: why the step is not part of this instruction" })),
			text: Type.Optional(Type.String({ description: "add: the new step's title" })),
			after: Type.Optional(Type.Number({ description: "add: put it after this item id" })),
			kind: Type.Optional(Type.String({ description: "add: its step kind" })),
		}),
		async execute(_toolCallId, params, _signal, _onUpdate, ctx) {
			if (!current?.todo.items.length) return text("이번 지시에는 handoff TODO가 없다.");
			const primary = current.checked.harnesses.find((h) => h.scope === "task")?.id;
			const error = current.todo.update(params.op, params, primary);
			if (!error) callsSinceUpdate = nudges = 0;
			showTodo(ctx);
			dev?.todoUpdate(`TODO ${params.op} ${(params.ids ?? []).join(",")}${params.text ? ` "${params.text}"` : ""}${params.detail ? ` — ${params.detail.slice(0, 80)}` : ""}${error ? ` ✗ ${error}` : ""}`);
			return text(`${error ? `오류: ${error}\n` : ""}${current.todo.forModel()}`);
		},
	});

	pi.registerTool({
		name: "handoff_episodes",
		label: "Handoff Episodes",
		description: "Look at this project's past episodes (a user instruction and the steps the agent took) on the rag server: query = search, id = one episode.",
		promptSnippet: "Look up past episodes of this project",
		parameters: Type.Object({ query: Type.Optional(Type.String()), id: Type.Optional(Type.String()) }),
		async execute(_toolCallId, params, signal) {
			if (!current) return text("이번 지시에는 handoff가 없다.");
			try {
				if (params.id) {
					const ep = await current.rag.episode(params.id, signal);
					if (!ep) return text(`없는 에피소드: ${params.id}`);
					const calls = ep.calls.slice(0, 20).map((c) => `  - ${c.tool} ${JSON.stringify(c.input).slice(0, 160)}`);
					return text([`${ep.id} 사용자: ${ep.request.slice(0, 1000)}`, `단계: ${stepSequence(ep.agent, ep.calls).join(" → ")}`, "도구 호출:", ...calls].join("\n"));
				}
				if (!params.query) return text("query나 id가 필요하다.");
				const eps = await current.rag.search(params.query, 5, signal);
				return text(eps.map((e) => `- ${e.id} 사용자: ${e.request.replace(/\s+/g, " ").slice(0, 200)}\n  단계: ${stepSequence(e.agent, e.calls).join(" → ")}`).join("\n") || "결과 없음");
			} catch (e) {
				return text(`rag 서버 오류: ${(e as Error).message}`);
			}
		},
	});

	pi.registerTool({
		name: "handoff_details",
		label: "Handoff Details",
		description: "Look at a harness's past run details on the rag server: the instruction of each run and what each step did.",
		promptSnippet: "Look up what a handoff harness's steps did in past runs",
		parameters: Type.Object({ harness_id: Type.String(), limit: Type.Optional(Type.Number()) }),
		async execute(_toolCallId, params, signal) {
			if (!current) return text("이번 지시에는 handoff가 없다.");
			try {
				const runs = await current.rag.runs(params.harness_id, params.limit ?? 5, signal);
				return text(
					runs
						.map((r) => [`- ${r.at} ${r.instruction.slice(0, 200)}`, ...r.steps.map((s) => `  ${s.status === "done" ? "✓" : s.status === "skipped" ? "–" : "○"} ${s.title}${s.detail ? `: ${s.detail}` : ""}${s.reason ? ` (건너뜀: ${s.reason})` : ""}`)].join("\n"))
						.join("\n") || "실행 기록 없음",
				);
			} catch (e) {
				return text(`rag 서버 오류: ${(e as Error).message}`);
			}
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
					return `${c.scope === "global" ? "[전역]" : `[${categoryOf(c)}]`} ${c.name} v${c.version} (${c.id} · ${where})`;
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
					? `적용 중: ${current.checked.harnesses.map((h) => `${h.name} v${h.version}`).join(", ") || "없음"}${current.awaiting ? " (하네스 작성 대기)" : ""}` +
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
