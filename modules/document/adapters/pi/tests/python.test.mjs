import test from "node:test";
import assert from "node:assert/strict";
import {fileURLToPath} from "node:url";
import {documentPython} from "../client.mjs";

test("default interpreter belongs to the unified repository, not the target cwd", () => {
  assert.equal(documentPython({}, "darwin"), fileURLToPath(new URL("../../../../../.venv/bin/python", import.meta.url)));
  assert.equal(documentPython({}, "linux"), fileURLToPath(new URL("../../../../../.venv/bin/python", import.meta.url)));
  assert.equal(documentPython({}, "win32"), fileURLToPath(new URL("../../../../../.venv/Scripts/python.exe", import.meta.url)));
});

test("explicit document Python environment override wins on every platform", () => {
  const env = {DOCUMENT_AGENT_PYTHON: "/custom/python"};
  assert.equal(documentPython(env, "darwin"), "/custom/python");
  assert.equal(documentPython(env, "win32"), "/custom/python");
  assert.equal(documentPython({DOCUMENT_AGENT_PYTHON: ""}, "darwin"), documentPython({}, "darwin"));
});
