/**
 * The step catalog: which procedure step a tool call is, the same rules handoff uses to build harnesses (handoff
 * src/handoff/abstraction.py DEFAULT_STEPS, tools/kinds.py TOOL_KINDS). Used for pi's own calls (TODO evidence,
 * developer mode) and for the recorded calls of past episodes (handoff_episodes).
 */

// agent -> recorded tool -> harness-neutral tool kind
const TOOL_KINDS: Record<string, Record<string, string>> = {
	omp: {
		bash: "shell", read: "read", edit: "edit", write: "write", grep: "search", glob: "search", find: "search",
		task: "delegate", todo: "plan", web_search: "web", ask: "ask_user", eval: "exec_code", wait: "wait", lsp: "code_intel",
		ast_edit: "edit",
	},
	"claude-code": {
		Bash: "shell", Read: "read", Edit: "edit", MultiEdit: "edit", Write: "write", Grep: "search", Glob: "search", LS: "search",
		Agent: "delegate", Task: "delegate", TodoWrite: "plan", WebSearch: "web", WebFetch: "web", AskUserQuestion: "ask_user",
		Monitor: "wait", NotebookEdit: "edit",
	},
	codex: { shell: "shell", apply_patch: "edit", update_plan: "plan", web_search: "web" },
	pi: {
		bash: "shell", read: "read", edit: "edit", write: "write", grep: "search", find: "search", ls: "search",
		handoff_ask: "ask_user", handoff_todo: "plan",
		document_prepare: "read", document_complete: "document", document_discard: "plan",
		spec_query: "read", spec_material: "read", spec_verify: "read", spec_surface: "read",
		spec_apply: "document", spec_mark: "document", spec_status: "result",
	},
};

export function kindOf(agent: string, tool: string): string {
	const kinds = TOOL_KINDS[agent] ?? TOOL_KINDS.pi;
	if (Object.hasOwn(kinds, tool)) return kinds[tool];
	return tool.startsWith("mcp") || tool.includes("__") ? "external" : "other";
}

function field(input: object, key: string): string {
	const value = Object.entries(input).find(([k]) => k === key)?.[1];
	return typeof value === "string" ? value : "";
}

/** The file a read / edit / write call targets, across agents' argument names (a URL stays whole). */
export function targetPath(input: object): string {
	const path = field(input, "path");
	if (path) return /^[a-z][\w+.-]*:\/\//i.test(path) ? path : path.replace(/:[\d+,-]+$/, ""); // omp "file:50+100"
	const other = field(input, "file_path") || field(input, "notebook_path") || field(input, "file");
	if (other) return other;
	const text = field(input, "input");
	return text.startsWith("[") ? text.slice(1).split("#", 1)[0] : ""; // omp hashline edit: "[path#TAG]"
}

type Match = (kind: string, command: string, path: string) => boolean;
const shell = (rx: RegExp): Match => (kind, command) => kind === "shell" && rx.test(command);
const edits = (rx?: RegExp): Match => (kind, _c, path) => (kind === "edit" || kind === "write") && (!rx || rx.test(path));
const resultShell = shell(/(output|outputs|results?|logs?)\/|\.log\b|metrics|\.json\b/);
const documentEdit = edits(/(^|\/)docs\/|\.md$/);

// Order = priority: the first matching step wins (same as handoff abstraction.DEFAULT_STEPS).
const STEPS: [string, Match][] = [
	["커밋", shell(/\bgit (commit|add .*&& *git commit)/)],
	["원격 반영", shell(/\bgit push\b|\bgh (repo|pr) /)],
	["GPU 확인", shell(/\bnvidia-smi\b|\bgpustat\b|\bgvis\b/)],
	["학습 실행", shell(/CUDA_VISIBLE_DEVICES=|torchrun|accelerate launch|python[^|;&]*\b(train|run_|experiment)/)],
	["테스트 실행", shell(/\bpytest\b|-m unittest|\bvalidate[_a-z]*\.py/)],
	["의존성 설치", shell(/\b(pip|uv pip) install\b|\buv add\b|\bconda (install|create)\b/)],
	["결과 확인", (kind, command, path) => kind === "result" || resultShell(kind, command, path)],
	["문서 갱신", (kind, command, path) => kind === "document" || documentEdit(kind, command, path)],
	["코드 수정", edits()],
	["코드 읽기", (kind, command) =>
		kind === "read" || kind === "search" || kind === "code_intel" ||
		(kind === "shell" && /^\s*(cd [^;&]+&&\s*)?(cat|sed -n|rg|grep|ls|find|head|wc)\b/.test(command))],
	["외부 보고", (kind) => kind === "external"],
	["하위 에이전트 위임", (kind) => kind === "delegate"],
	["웹 검색", (kind) => kind === "web"],
];

/** Step names, in catalog order: the `kind` values a harness step may have. */
export const STEP_NAMES: readonly string[] = STEPS.map(([name]) => name);

/** What each step means, for the generator's prompt (what the matcher above counts as that step). */
export const STEP_MEANING: Record<string, string> = {
	커밋: "git commit",
	"원격 반영": "git push, gh pr/repo",
	"GPU 확인": "nvidia-smi 등으로 GPU 상태 확인",
	"학습 실행": "모델 학습·실험 스크립트 실행",
	"테스트 실행": "pytest 등 테스트·검증 스크립트 실행",
	"의존성 설치": "pip/uv/conda로 패키지 설치",
	"결과 확인": "출력·로그·지표·json 결과 파일 확인, spec_status",
	"문서 갱신": "문서(.md, docs/) 편집, document_complete, spec_apply·spec_mark",
	"코드 수정": "코드·설정 파일 편집",
	"코드 읽기": "파일 읽기·검색·목록, document_prepare, Spec 조회·재료·검증·공개 표면",
	"외부 보고": "MCP 등 외부 서비스 도구 호출(Notion, Slack 기록 등). 사용자에게 답하는 것은 단계가 아니다",
	"하위 에이전트 위임": "하위 에이전트에게 작업을 맡김",
	"웹 검색": "웹 검색·웹 페이지 읽기",
};

export interface Classified {
	step: string;
	kind: string;
	command: string; // shell calls
	path: string; // read / edit / write calls
}

/** Procedure step of a tool call, or undefined (e.g. handoff_ask). `agent` = whose tool names (default pi). */
export function classifyCall(toolName: string, input: object, agent = "pi"): Classified | undefined {
	let kind = kindOf(agent, toolName);
	const command = kind === "shell" ? field(input, "command") || field(input, "cmd") : "";
	const path = ["read", "edit", "write"].includes(kind) ? targetPath(input) : "";
	if (kind === "read" && /^https?:\/\//.test(path)) kind = "web"; // omp / pi read of a URL
	const step = STEPS.find(([, match]) => match(kind, command, path))?.[0];
	return step ? { step, kind, command, path: kind === "web" ? "" : path } : undefined;
}

/** The step sequence of recorded calls (consecutive calls of the same step collapsed). */
export function stepSequence(agent: string, calls: { tool: string; input: object }[]): string[] {
	const out: string[] = [];
	for (const c of calls) {
		const s = classifyCall(c.tool, c.input, agent)?.step;
		if (s && out[out.length - 1] !== s) out.push(s);
	}
	return out;
}
