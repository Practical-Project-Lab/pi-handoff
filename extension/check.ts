/**
 * Can the harnesses be applied as they are? Runs after harness.get, before the TODO and the system prompt.
 *
 * 1. environment (code, no model), per procedure step:
 *    - tool kind: does pi have a tool for the recorded binding (shell, read, edit, write, search, ask_user)?
 *    - programs: every program the recorded command runs (and the server's `requires`), with `command -v`
 *    - paths: does the recorded file (read / edit) or its folder (write) exist here?
 *    A step whose tool or program is missing is a blocker: a non-core step is excluded, a core step stays and pi is
 *    told not to substitute it (handoff_ask). Missing paths are only noted.
 * 2. instruction (pi's current model, one call): rules made for a situation this instruction is not in, and steps
 *    this instruction rules out, are excluded for this instruction.
 *
 * The result is the modified harness; `report` prints the loaded and the modified harness mechanically.
 */

import { existsSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, isAbsolute, resolve } from "node:path";
import type { ExtensionContext } from "@mariozechner/pi-coding-agent";
import { askModel, type Harness, PI_TOOL, type Rule, type Step } from "./harness.ts";

export interface StepCheck {
	id: number; // S<id> in reports; also the TODO item id
	harness: Harness;
	step: Step;
	blockers: string[]; // pi cannot run the step as recorded
	notes: string[];
	exclude?: string; // why it is not applied to this instruction
}
export interface RuleCheck {
	id: number; // R<id> in reports
	harness: Harness;
	rule: Rule;
	exclude?: string;
	/** same situation as the rule, but the instruction explicitly asks otherwise; the user decides which wins */
	conflict?: { reason: string; winner?: "rule" | "instruction"; by?: string };
}
export interface Checked {
	harnesses: Harness[];
	steps: StepCheck[];
	rules: RuleCheck[]; // active rules only (the server resolves supersession and exceptions)
	programs: Map<string, boolean>;
	instruction: { excludedRules: number; excludedSteps: number; conflicts: number; error?: string };
}

// ---- programs a recorded shell command runs -----------------------------------------------------------------------------

const wordSet = (list: string): Record<string, true> => Object.fromEntries(list.split(" ").map((w) => [w, true]));
const WRAPPERS = wordSet("sudo env nohup time exec command builtin ! if then else elif while until do");
const BUILTINS = wordSet(
	"cd echo export set unset source . fi for in done case esac true false test [ [[ read printf exit return local eval trap wait shift alias type function pwd kill ulimit umask",
);

/** Simple commands of a shell line, split at ; | & && || newlines ( ) { } and $( outside quotes; heredoc bodies dropped. */
function simpleCommands(command: string): string[] {
	const src = command.replace(/<<-?\s*(['"]?)(\w+)\1[^\n]*\n[\s\S]*?(?:\n\2\b|$)/g, " ");
	const out: string[] = [];
	let cur = "";
	let quote: string | undefined;
	for (let i = 0; i < src.length; i++) {
		const c = src[i];
		if (quote) {
			if (c === quote) quote = undefined;
			else if (c === "\\" && quote === '"') i++;
			continue; // quoted text is never a command name
		}
		if (c === "'" || c === '"' || c === "`") quote = c;
		else if (c === "\\") i++;
		else if (c === "$" && src[i + 1] === "{") i = Math.max(i, src.indexOf("}", i));
		else if (";|&(){}\n".includes(c)) {
			out.push(cur);
			cur = "";
		} else cur += c;
	}
	out.push(cur);
	return out;
}

export function programsOf(command: string): string[] {
	const found = new Set<string>();
	for (const cmd of simpleCommands(command)) {
		const words = cmd.trim().split(/\s+/).filter(Boolean);
		while (words.length && (Object.hasOwn(WRAPPERS, words[0]) || /^\w+=/.test(words[0]) || /^-/.test(words[0]) || /^\d*[<>]/.test(words[0]))) words.shift();
		const name = words[0];
		if (name && /^[a-z_][\w.+-]*$/i.test(name) && !/^[A-Z0-9_]+$/.test(name) && !Object.hasOwn(BUILTINS, name)) found.add(name);
	}
	return [...found];
}

// ---- 1. environment ---------------------------------------------------------------------------------------------------

export async function checkEnvironment(
	harnesses: Harness[],
	cwd: string,
	missingPrograms: (names: string[]) => Promise<Set<string>>,
): Promise<Checked> {
	const steps: StepCheck[] = [];
	for (const h of harnesses.filter((x) => x.scope === "task"))
		for (const step of h.procedure) steps.push({ id: steps.length + 1, harness: h, step, blockers: [], notes: [] });
	const rules: RuleCheck[] = [];
	for (const h of harnesses) for (const rule of h.rules.filter((r) => r.active !== false)) rules.push({ id: rules.length + 1, harness: h, rule });

	const wanted = new Map<StepCheck, string[]>();
	for (const s of steps) {
		const b = s.step.binding;
		const programs = [...(s.step.requires ?? []), ...(b?.kind === "shell" && b.command ? programsOf(b.command) : [])];
		wanted.set(s, [...new Set(programs)]);
	}
	const all = [...new Set([...wanted.values()].flat())];
	const missing = all.length ? await missingPrograms(all) : new Set<string>();

	for (const s of steps) {
		const b = s.step.binding;
		if (b && !Object.hasOwn(PI_TOOL, b.kind)) s.blockers.push(`pi에 ${b.kind} 도구 없음`);
		const absent = (wanted.get(s) ?? []).filter((p) => missing.has(p));
		if (absent.length) s.blockers.push(`${absent.join(", ")} 없음`);
		if (b?.path && ["read", "edit", "write"].includes(b.kind)) {
			const p = b.path.startsWith("~/") ? resolve(homedir(), b.path.slice(2)) : isAbsolute(b.path) ? b.path : resolve(cwd, b.path);
			if (!existsSync(b.kind === "write" ? dirname(p) : p)) s.notes.push(`기록된 경로 없음: ${b.path}`);
		}
		if (s.blockers.length && !s.step.core) s.exclude = `환경: ${s.blockers.join(", ")}`;
	}
	return {
		harnesses,
		steps,
		rules,
		programs: new Map(all.map((p) => [p, !missing.has(p)])),
		instruction: { excludedRules: 0, excludedSteps: 0, conflicts: 0 },
	};
}

// ---- 2. instruction ---------------------------------------------------------------------------------------------------

const INSTRUCTION_PROMPT = `사용자 지시와, 이 사용자의 과거 작업에서 뽑은 규칙과 절차 단계가 있다. 이번 지시에 그대로 적용하면 안 되는 것만 골라라.
- rules (제외): 규칙이 생긴 상황(적용 조건)과 이번 지시의 상황이 다를 때만 제외한다. 예: "로그가 남은 실험은 다시 돌리지 않는다"는 설정을 바꾼 새 학습에는 해당하지 않는다. 작업 중에 해당 상황이 생길 수 있는 규칙은 제외하지 않는다.
- conflicts (충돌): 규칙이 생긴 상황과 이번 지시의 상황이 같은데, 이번 지시가 그 규칙과 반대로 하라고 명시한 규칙. 예: 규칙 "GPU 0번은 쓰지 않는다", 지시 "GPU 0번으로 돌려". 제외 대상과 겹치지 않게 한다.
- steps (제외): 이번 지시가 하지 말라고 했거나 이번 지시에 명백히 필요 없는 단계만. 예: "코드는 고치지 마" → 코드 수정.
- 확실하지 않으면 고르지 않는다. 이유는 한 문장.
JSON만 출력: {"rules": [{"id": "R1", "reason": "..."}], "conflicts": [{"id": "R2", "reason": "..."}], "steps": [{"id": "S1", "reason": "..."}]}`;

function picks(value: unknown, prefix: string): Map<number, string> {
	const out = new Map<number, string>();
	if (!Array.isArray(value)) return out;
	for (const v of value) {
		if (!v || typeof v !== "object") continue;
		const entry = Object.fromEntries(Object.entries(v));
		const id = String(entry.id ?? "").match(new RegExp(`^${prefix}(\\d+)$`));
		if (id) out.set(Number(id[1]), String(entry.reason ?? ""));
	}
	return out;
}

export async function checkInstruction(ctx: ExtensionContext, instruction: string, checked: Checked): Promise<void> {
	const steps = checked.steps.filter((s) => !s.exclude);
	if (!steps.length && !checked.rules.length) return;
	const listing = [
		"규칙:",
		...checked.rules.map((r) => `R${r.id} [${r.harness.name}] ${r.rule.kind === "prohibition" ? "금지" : "필수"}: ${r.rule.rule}${r.rule.condition ? ` (적용: ${r.rule.condition})` : ""}`),
		"",
		"절차 단계:",
		...steps.map((s) => `S${s.id} [${s.harness.name} · ${s.step.core ? "핵심" : "가끔"}] ${s.step.step}: ${s.step.capability}`),
	].join("\n");
	try {
		const answer = await askModel(ctx, INSTRUCTION_PROMPT, `${listing}\n\n사용자 지시: ${instruction}`);
		for (const [id, reason] of picks(answer.rules, "R")) {
			const r = checked.rules.find((x) => x.id === id);
			if (r && !r.exclude) {
				r.exclude = `지시: ${reason}`;
				checked.instruction.excludedRules++;
			}
		}
		for (const [id, reason] of picks(answer.conflicts, "R")) {
			const r = checked.rules.find((x) => x.id === id);
			if (r && !r.exclude) {
				r.conflict = { reason };
				checked.instruction.conflicts++;
			}
		}
		for (const [id, reason] of picks(answer.steps, "S")) {
			const s = steps.find((x) => x.id === id);
			if (s) {
				s.exclude = `지시: ${reason}`;
				checked.instruction.excludedSteps++;
			}
		}
	} catch (e) {
		checked.instruction.error = (e as Error).message;
	}
}

// ---- report (mechanical) ----------------------------------------------------------------------------------------------

const ruleText = (r: Rule) => `${r.kind === "prohibition" ? "금지" : "필수"}: ${r.rule}`;
const stepText = (s: StepCheck) => `S${s.id} ${s.step.core ? "[핵심] " : ""}${s.step.step}`;

function example(s: StepCheck): string {
	const b = s.step.binding;
	const how = b?.command ?? b?.path;
	return b && how ? ` — ${PI_TOOL[b.kind] ?? b.kind}: ${how.replace(/\s+/g, " ").slice(0, 90)}` : "";
}

/** The loaded harness, what the check found, and the modified harness that will be applied. `label`: where it came from. */
export function report(checked: Checked, label: (h: Harness) => string = () => ""): string[] {
	const out = ["── 불러온 하네스"];
	for (const h of checked.harnesses) {
		out.push(`[${h.scope === "global" ? "전역" : "작업"}] ${h.name} v${h.version}${label(h)}`);
		for (const s of checked.steps.filter((x) => x.harness === h)) out.push(`  ${stepText(s)}${example(s)}`);
		for (const r of h.rules) {
			const c = checked.rules.find((x) => x.rule === r);
			out.push(`  ${c ? `R${c.id}` : "  "} ${ruleText(r)}${c ? "" : " (서버: 비활성)"}`);
		}
	}

	out.push("── 적용 검사");
	const programs = [...checked.programs].map(([p, ok]) => `${p} ${ok ? "✓" : "✗"}`);
	out.push(`  환경: 프로그램 ${programs.join(", ") || "없음"}`);
	for (const s of checked.steps) {
		if (s.blockers.length) out.push(`  ${stepText(s)}: ${s.blockers.join(", ")} → ${s.step.core ? "핵심 단계라 남기고 대체하지 않음 (handoff_ask)" : "제외"}`);
		for (const n of s.notes) out.push(`  ${stepText(s)}: ${n} (참고)`);
	}
	const ins = checked.instruction;
	out.push(
		`  지시: ${ins.error ? `검사 실패 (${ins.error.slice(0, 120)}), 제외 없음` : `규칙 ${ins.excludedRules}개, 단계 ${ins.excludedSteps}개 제외, 충돌 ${ins.conflicts}개`}`,
	);
	for (const r of checked.rules.filter((x) => x.exclude?.startsWith("지시"))) out.push(`  R${r.id} ${ruleText(r.rule)} → 제외: ${r.exclude?.slice(4)}`);
	for (const s of checked.steps.filter((x) => x.exclude?.startsWith("지시"))) out.push(`  ${stepText(s)} → 제외: ${s.exclude?.slice(4)}`);
	for (const r of checked.rules.filter((x) => x.conflict)) {
		const c = r.conflict;
		const decided = c?.winner ? ` → ${c.winner === "rule" ? "규칙을 따름" : "이번 지시를 따름"} (${c.by})` : "";
		out.push(`  R${r.id} ${ruleText(r.rule)} ↔ 지시 충돌: ${c?.reason}${decided}`);
	}

	out.push("── 수정된 하네스 (이번 지시에 적용)");
	for (const h of checked.harnesses) {
		out.push(`[${h.scope === "global" ? "전역" : "작업"}] ${h.name} v${h.version}`);
		for (const s of checked.steps.filter((x) => x.harness === h && !x.exclude))
			out.push(`  ${stepText(s)}${s.blockers.length ? ` ⚠ ${s.blockers.join(", ")}` : ""}`);
		for (const r of checked.rules.filter((x) => x.harness === h && !x.exclude)) out.push(`  R${r.id} ${ruleText(r.rule)}`);
	}
	return out;
}
