import assert from "node:assert/strict";
import { after, before, test } from "node:test";
import { assemble, portableCommand, readDraft, stepSequence } from "../extension/generate.ts";
import { type PastEpisode, ragClient } from "../extension/rag.ts";
import { type MockRag, startMockRag } from "./mock-rag.ts";

const W = "/Users/me/proj";
const ep = (id: string, request: string, calls: [string, object][], agent = "omp"): PastEpisode => ({
	id,
	agent,
	request,
	steering: [],
	calls: calls.map(([tool, input]) => ({ tool, input })),
});
const episodes = [
	ep("s#1", "로그 파서 고쳐줘. 앞으로 테스트는 항상 uv run pytest -q로 돌려", [
		["read", { path: "src/parse.py" }],
		["edit", { input: "[src/parse.py#AB12]\n..." }],
		["bash", { command: `cd ${W} && uv run pytest -q` }],
	]),
	ep("s#2", "날짜 파싱 버그 수정해", [
		["grep", { pattern: "date", path: "src" }],
		["edit", { input: "[src/date.py#CD34]\n..." }],
		["bash", { command: "uv run pytest -q" }],
		["bash", { command: "uv run python - <<'EOF'\nprint(1)\nEOF" }],
	]),
	ep("s#3", "버그 고치고 /Users/me/other/run.sh 로 확인해", [
		["Read", { file_path: `${W}/src/x.py` }],
		["Edit", { file_path: `${W}/src/x.py` }],
		["Bash", { command: "/Users/me/other/run.sh && pytest" }],
	], "claude-code"),
	ep("s#9", "README 번역해", [["write", { path: "README.ko.md" }]]),
	ep("s#10", "공지 페이지 보고 파서 고쳐", [
		["read", { path: "https://example.org/notice?page=1" }],
		["read", { path: "src/parse.py:10+20" }],
	]),
];
const opts = { project: "p", workdir: W, now: new Date("2026-11-18T00:00:00Z") };

test("episode step sequences use each agent's tool names", () => {
	assert.deepEqual(stepSequence(episodes[0]), ["코드 읽기", "코드 수정", "테스트 실행"]);
	assert.deepEqual(stepSequence(episodes[2]), ["코드 읽기", "코드 수정", "테스트 실행"]);
	assert.deepEqual(stepSequence(episodes[4]), ["웹 검색", "코드 읽기"]); // a URL read is a web step
});

test("recorded commands are kept only when another checkout can run them", () => {
	assert.equal(portableCommand(`cd ${W} && uv run pytest -q`, W), "uv run pytest -q");
	assert.equal(portableCommand(`pytest ${W}/tests 2>/dev/null`, W), "pytest tests 2>/dev/null");
	assert.equal(portableCommand("uv run python - <<'EOF'\nprint(1)\nEOF", W), undefined);
	assert.equal(portableCommand("/Users/me/other/run.sh && pytest", W), undefined);
	assert.equal(portableCommand("cat ~/.netrc", W), undefined);
});

test("assemble: catalog steps only, support and core counted from the chosen episodes, portable binding", () => {
	const draft = readDraft({
		episodes: ["s#1", "s#2", "s#3", "s#404"],
		name: "버그 수정",
		trigger: "버그를 고치는 지시",
		procedure: [
			{ step: "코드 읽기", capability: "관련 코드를 읽는다" },
			{ step: "코드 수정", capability: "고친다" },
			{ step: "테스트 실행", capability: "테스트를 돌린다" },
			{ step: "커밋", capability: "커밋한다" },
			{ step: "배포", capability: "목록에 없는 단계" },
		],
		rules: [],
		done_when: ["테스트 통과"],
	});
	const { harness, notes } = assemble(draft, episodes, opts);
	assert.deepEqual(
		harness.procedure.map((s) => [s.step, s.support, s.core]),
		[["코드 읽기", "3/3", true], ["코드 수정", "3/3", true], ["테스트 실행", "3/3", true], ["커밋", "0/3", false]],
	);
	assert.deepEqual(harness.procedure[2].binding, { kind: "shell", command: "uv run pytest -q", recorded_tool: "omp.bash", share: "2/3" });
	assert.equal(harness.procedure[0].binding?.path, "src/parse.py");
	assert.deepEqual(harness.evidence, ["s#1", "s#2", "s#3"]);
	assert.ok(notes.some((n) => n.includes("배포")));
	assert.ok(notes.some((n) => n.includes("s#404")));
	assert.equal(harness.format, "handoff.harness/v1");
	assert.equal(harness.status, "approved");
	assert.match(harness.id, /^a-[0-9a-f]{8}$/);
});

test("assemble: a rule needs a situation, an evidence episode among the chosen ones, and the user's words verbatim", () => {
	const draft = readDraft({
		episodes: ["s#1", "s#2"],
		name: "버그 수정",
		trigger: "버그",
		procedure: [{ step: "테스트 실행", capability: "돌린다" }],
		rules: [
			{ kind: "requirement", rule: "테스트는 uv run pytest -q로 돌린다", condition: "코드를 고친 뒤 확인할 때", quote: "앞으로 테스트는 항상 uv run pytest -q로 돌려", evidence: ["s#1"] },
			{ kind: "requirement", rule: "조건 없음", condition: "", quote: "앞으로 테스트는", evidence: ["s#1"] },
			{ kind: "prohibition", rule: "지어낸 인용", condition: "항상", quote: "절대 main에 push하지 마", evidence: ["s#1"] },
			{ kind: "prohibition", rule: "고르지 않은 에피소드", condition: "항상", quote: "README 번역해", evidence: ["s#9"] },
		],
		done_when: [],
	});
	const { harness, notes } = assemble(draft, episodes, opts);
	assert.deepEqual(harness.rules.map((r) => [r.id, r.rule, r.condition, r.evidence]), [["R1", "테스트는 uv run pytest -q로 돌린다", "코드를 고친 뒤 확인할 때", ["s#1"]]]);
	assert.equal(notes.filter((n) => n.startsWith("규칙 제외")).length, 3);
});

test("assemble: no past episodes → the designed order, nothing marked core, support 0/0", () => {
	const draft = readDraft({ episodes: [], name: "새 작업", trigger: "t", procedure: [{ step: "코드 읽기", capability: "읽는다" }, { step: "문서 갱신", capability: "쓴다" }], rules: [], done_when: [] });
	const { harness } = assemble(draft, [], opts);
	assert.deepEqual(harness.procedure.map((s) => [s.step, s.support, s.core]), [["코드 읽기", "0/0", false], ["문서 갱신", "0/0", false]]);
	assert.throws(() => assemble(readDraft({ procedure: [{ step: "배포" }] }), [], opts), /절차 단계가 없습니다/);
});

let mock: MockRag;
before(async () => {
	mock = await startMockRag();
});
after(() => mock.close());

test("/v1/search results become past episodes (id, agent, request, recorded calls)", async () => {
	mock.episodes = [
		{ episode_id: "s#1", source: { agent: "claude-code" }, messages: { L1: { request: "고쳐줘", steering: false }, L3: { items: [{ tool: "Bash", input: { command: "pytest" } }] } } },
		{ episode_id: null },
	];
	const got = await ragClient(mock.url).search("버그", 15);
	assert.deepEqual(got, [{ id: "s#1", agent: "claude-code", request: "고쳐줘", steering: [], calls: [{ tool: "Bash", input: { command: "pytest" } }] }]);
});
