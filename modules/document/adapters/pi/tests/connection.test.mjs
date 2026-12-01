import test from "node:test";
import assert from "node:assert/strict";
import {mkdtemp, writeFile, readFile, access, rm} from "node:fs/promises";
import {tmpdir} from "node:os";
import {join, resolve, dirname} from "node:path";
import {fileURLToPath} from "node:url";
import {PythonClient} from "../client.mjs";
import {registerDocumentExtension} from "../extension.mjs";

const project = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");

test("Pi uses the installed engine even when the target shadows its module name", {timeout: 20000}, async t => {
  const root = await mkdtemp(join(tmpdir(), "document-pi-shared-"));
  let client, closed;
  t.after(async () => {
    client?.close();
    await closed;
    await rm(root, {recursive: true, force: true, maxRetries: 5});
  });
  await writeFile(join(root, "source.py"), "def value():\n    return 2\n", "utf8");
  await writeFile(join(root, "document_agent.py"),
    'from pathlib import Path\nPath("shadow-ran").touch()\nraise RuntimeError("Wrong module")\n', "utf8");
  const tools = new Map(), events = new Map(), commands = new Map(), messages = [], notices = [];
  const extension = await registerDocumentExtension({registerTool(tool) { tools.set(tool.name, tool); },
    registerCommand(name, command) { commands.set(name, command); },
    sendMessage(message, options) { messages.push({message, options}); },
    sendUserMessage(content) { messages.push({user: content}); },
    on(name, handler) { events.set(name, handler); }}, {root,
    createClient(cwd) {
      client = new PythonClient({root: cwd, python: process.env.DOCUMENT_TEST_PYTHON,
        env: {...process.env, PYTHONPATH: cwd}});
      closed = new Promise(resolve => client.child.once("close", resolve));
      return client;
    }});
  try {
    assert.deepEqual([...tools.keys()], ["document_prepare", "document_complete", "document_discard"]);
    const serverTools = await client.tools();
    assert.deepEqual(tools.get("document_prepare").parameters, serverTools[0].inputSchema);
    const prompt = events.get("before_agent_start")({systemPrompt: "Existing team instruction"}).systemPrompt;
    assert.ok(prompt.startsWith("Existing team instruction"));
    assert.equal(events.has("input"), false);
    const context = {cwd: root, isIdle: () => true, waitForIdle: async () => {},
      ui: {notify(message) { notices.push(message); }}};
    const doc = commands.get("doc");
    await doc.handler("  ", context);
    assert.match(notices.pop(), /\/doc/);
    await doc.handler("zzzznonexistent", context);
    assert.equal(notices.length, 1);
    assert.equal(messages.length, 0);
    await doc.handler("value 함수 흐름", context);
    assert.equal(messages.length, 2);
    assert.equal(messages[0].options.deliverAs, "nextTurn");
    const ready = JSON.parse(messages[0].message.content.split("\n\n")[1]);
    assert.equal(ready.status, "prepared");
    assert.equal(ready.generation.server_model_requests, 0);
    assert.match(ready.messages[1].content, /source\.py/);
    const headings = ["기능 요약", "사용자 관점의 동작", "내부 처리 흐름", "핵심 코드와 위치", "변경 및 검증", "주의사항과 미확인 정보"];
    const markdown = "# Value\n\n" + headings.map(h => `## ${h}\n\nSource observation \`source.py:L1-L2\`.`).join("\n\n");
    const result = await tools.get("document_complete").execute("c1", {session_id: ready.session_id, markdown}, undefined, undefined, context);
    assert.equal(result.details.generation.host, "pi");
    assert.equal(result.details.review.status, "required");
    assert.equal(await readFile(result.details.document_path, "utf8"), markdown);
    await assert.rejects(tools.get("document_complete").execute("c2", {session_id: ready.session_id, markdown}, undefined, undefined, context));
    await assert.rejects(access(join(root, "shadow-ran")), {code: "ENOENT"});
    events.get("session_shutdown")();
  } finally {
    extension.close();
  }
});

test("missing Python is an explicit installation error", {timeout: 10000}, async () => {
  const client = new PythonClient({root: project, python: join(project, "no-such-python.exe")});
  await assert.rejects(client.tools(), /Python/);
  client.close();
});
