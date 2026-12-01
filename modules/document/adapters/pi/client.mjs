import {spawn} from "node:child_process";
import {createInterface} from "node:readline";
import {fileURLToPath} from "node:url";

export function documentPython(env = process.env, platform = process.platform) {
  return env.DOCUMENT_AGENT_PYTHON || fileURLToPath(new URL(platform === "win32"
    ? "../../../../.venv/Scripts/python.exe" : "../../../../.venv/bin/python", import.meta.url));
}

export class PythonClient {
  constructor({root, python, env = process.env, timeout = 120000} = {}) {
    this.pending = new Map();
    this.sequence = 0;
    this.timeout = timeout;
    this.closed = false;
    // Load the installed engine even when the target repo defines a module with the same name.
    this.child = spawn(python ?? documentPython(env), ["-I", "-B", "-m", "document_agent", "serve", "--repo-root", root, "--host", "pi"],
      {cwd: root, env,
        stdio: ["pipe", "pipe", "pipe"], windowsHide: true, shell: false});
    // Never expose child stderr: it may contain user paths or credentials.
    this.child.stderr.resume();
    this.child.stdin.on("error", () => this.fail("Python 문서 서비스에 요청을 보낼 수 없습니다."));
    this.child.once("error", () => this.fail("Python 문서 서비스를 시작할 수 없습니다. 패키지 설치와 DOCUMENT_AGENT_PYTHON을 확인하세요."));
    this.child.once("exit", () => this.fail("Python 문서 서비스가 종료됐습니다. 준비 중인 문서는 다시 요청하세요."));
    const lines = createInterface({input: this.child.stdout, crlfDelay: Infinity});
    lines.on("line", line => {
      if (Buffer.byteLength(line, "utf8") > 3000000) return this.fail("문서 서비스 응답 크기 상한을 초과했습니다.");
      let reply;
      try { reply = JSON.parse(line); }
      catch { return this.fail("문서 서비스 응답을 읽을 수 없습니다."); }
      const job = this.pending.get(reply.id);
      if (!job) return;
      this.pending.delete(reply.id);
      if (reply.error) job.reject(new Error("문서 서비스가 요청을 거부했습니다."));
      else job.resolve(reply.result);
    });
    this.ready = this.request("initialize", {protocolVersion: "2025-11-25", capabilities: {},
      clientInfo: {name: "handoff-document-agent-pi", version: "0.3.0rc1"}}).then(() => {
      this.child.stdin.write(JSON.stringify({jsonrpc: "2.0", method: "notifications/initialized"}) + "\n");
    });
  }

  fail(message) {
    this.closed = true;
    for (const job of this.pending.values()) job.reject(new Error(message));
    this.pending.clear();
    this.child.kill();
  }

  request(method, params) {
    if (this.closed) return Promise.reject(new Error("문서 서비스 연결이 종료됐습니다. Pi를 다시 시작하세요."));
    const id = ++this.sequence;
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => this.fail("문서 서비스 제한 시간이 지났습니다. 다시 준비하세요."), this.timeout);
      this.pending.set(id, {resolve(value) { clearTimeout(timer); resolve(value); },
        reject(error) { clearTimeout(timer); reject(error); }});
      this.child.stdin.write(JSON.stringify({jsonrpc: "2.0", id, method, params}) + "\n");
    });
  }

  async tools() {
    await this.ready;
    return (await this.request("tools/list", {})).tools;
  }

  async call(name, args, signal) {
    await this.ready;
    if (signal?.aborted) throw new Error("문서 요청이 취소됐습니다.");
    const abort = () => this.fail("문서 요청이 취소됐습니다. 준비 중인 문서는 다시 요청하세요.");
    signal?.addEventListener("abort", abort, {once: true});
    try { return await this.request("tools/call", {name, arguments: args}); }
    finally { signal?.removeEventListener("abort", abort); }
  }

  close() {
    this.fail("문서 서비스 연결을 종료했습니다.");
  }
}
