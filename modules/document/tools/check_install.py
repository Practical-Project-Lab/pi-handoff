"""Check an installed wheel from an unrelated cwd. The generation transport is explicitly mocked."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--python", type=Path, required=True, help="Python from a clean venv with the wheel installed")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    python, output = args.python.resolve(), args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME", "ANTHROPIC_API_KEY"}}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    with tempfile.TemporaryDirectory(prefix="document-installed-") as tmp:
        base = Path(tmp)
        repo = base / "target"
        repo.mkdir()
        (repo / "module.py").write_text("def value():\n    return 2\n", encoding="utf-8")
        request = {"schema_version": "1.0", "repo_root": "target", "repo_id": "smoke/installed",
                   "feature": "Installed package", "question": "Explain the supplied source only",
                   "target": {"files": ["module.py"]}, "snapshot": {"mode": "working_tree"},
                   "sources": [], "history": {"mode": "none"}, "output_dir": "prepared"}
        prepare_file = base / "prepare.json"
        prepare_file.write_text(json.dumps(request), encoding="utf-8")
        command = [str(python), "-I", "-B", "-m", "document_agent", "prepare", "--request", str(prepare_file)]
        prepared = subprocess.run(command, cwd=base, env=env, capture_output=True, timeout=30)
        (output / "prepare.stdout.json").write_bytes(prepared.stdout)
        (output / "prepare.stderr.log").write_bytes(prepared.stderr)
        request["output_dir"] = "generated-with-mock-http"
        generate_file = base / "generate.json"
        generate_file.write_text(json.dumps(request), encoding="utf-8")
        script = base / "installed_http_smoke.py"
        script.write_text('''import io, json, os, sys
from pathlib import Path
from unittest.mock import patch
import document_agent
from document_agent.cli import main
from document_agent.prompts import HEADINGS
from document_agent.writers.claude import ClaudeWriter

origin=Path(document_agent.__file__).resolve()
assert origin.is_relative_to(Path(sys.prefix).resolve()), str(origin)
document="# Installed HTTP fixture (synthetic)\\n\\n"+"\\n\\n".join("## "+h+"\\n\\nFixture observation `module.py:L1-L2`." for h in HEADINGS)+"\\n"
response={"id":"mock-installed","model":"claude-haiku-5-5","stop_reason":"end_turn","content":[{"type":"text","text":document}],"usage":{"input_tokens":10,"output_tokens":10}}
class Opener:
    def open(self,*args,**kwargs):return io.BytesIO(json.dumps(response).encode("utf-8"))
class TaggedWriter(ClaudeWriter):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.receipt["transport_is_mock"]=True
def audit(event,args):
    if event.startswith("socket."):raise RuntimeError("No network in install smoke test")
sys.addaudithook(audit)
with patch.dict(os.environ,{"ANTHROPIC_API_KEY":"offline-install-test-only"}),patch("document_agent.writers.claude.build_opener",return_value=Opener()),patch("document_agent.pipeline.ClaudeWriter",TaggedWriter):
    code=main(["generate","--request",sys.argv[1]])
Path(sys.argv[2]).write_text(json.dumps({"package_origin":str(origin),"prefix":sys.prefix,"parent_project_imported":False,"real_model_calls":0,"mock_http":True}),encoding="utf-8")
raise SystemExit(code)
''', encoding="utf-8")
        generated = subprocess.run([str(python), "-I", "-B", str(script), str(generate_file), str(output / "package-origin.json")],
                                   cwd=base, env=env, capture_output=True, timeout=30)
        (output / "generate.stdout.json").write_bytes(generated.stdout)
        (output / "generate.stderr.log").write_bytes(generated.stderr)
        # Exercise the same installed host engine over its real stdio protocol.
        host_script = base / "installed_host_smoke.py"
        host_script.write_text('''import json, subprocess, sys
from pathlib import Path
from document_agent.prompts import HEADINGS
child=subprocess.Popen([sys.executable,"-I","-B","-m","document_agent","serve","--repo-root",sys.argv[1],"--host","codex"],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,encoding="utf-8")
def call(i,method,params):
    child.stdin.write(json.dumps({"jsonrpc":"2.0","id":i,"method":method,"params":params})+"\\n")
    child.stdin.flush()
    reply=json.loads(child.stdout.readline())
    assert reply["id"]==i,reply
    return reply["result"]
try:
    call(1,"initialize",{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"installed-protocol-test","version":"1"}})
    ready=call(2,"tools/call",{"name":"document_prepare","arguments":{"question":"Explain value","files":["module.py"]}})
    assert not ready["isError"],ready
    document="# Installed host protocol fixture\\n\\n"+"\\n\\n".join("## "+h+"\\n\\nObservation `module.py:L1-L2`." for h in HEADINGS)
    done=call(3,"tools/call",{"name":"document_complete","arguments":{"session_id":ready["structuredContent"]["session_id"],"markdown":document}})
    assert not done["isError"],done
    assert Path(done["structuredContent"]["document_path"]).read_text(encoding="utf-8")==document
    child.stdin.close()
    child.wait(timeout=10)
    assert child.returncode==0
    print(json.dumps({"passed":True,"actual_host_app":False,"model_output_is_fixture":True,"server_model_requests":0}))
finally:
    if child.poll() is None:child.kill();child.wait(timeout=10)
''', encoding="utf-8")
        host_check = subprocess.run([str(python), "-I", "-B", str(host_script), str(repo)],
                                    cwd=base, env=env, capture_output=True, timeout=30)
        (output / "host.stdout.json").write_bytes(host_check.stdout)
        (output / "host.stderr.log").write_bytes(host_check.stderr)
        result = json.loads(generated.stdout) if generated.returncode == 0 else {}
        manifest_ok = False
        if generated.returncode == 0:
            import hashlib
            generated_dir = base / request["output_dir"]
            manifest = json.loads((generated_dir / "manifest.json").read_text(encoding="utf-8"))
            manifest_ok = all(hashlib.sha256((generated_dir / rel).read_bytes()).hexdigest() == digest
                              for rel, digest in manifest["files"].items())
            # Keep the explicitly marked test document and receipts as test evidence only.
            (output / "synthetic-document.md").write_bytes((generated_dir / "document.md").read_bytes())
            (output / "synthetic-result.json").write_bytes((generated_dir / "result.json").read_bytes())
        report = {"prepare_exit_code": prepared.returncode, "generate_exit_code": generated.returncode,
                  "unrelated_working_directory": True, "isolated_python": True,
                  "manifest_hashes_match": manifest_ok, "generation_transport_is_mock": result.get("generation", {}).get("transport_is_mock"),
                  "real_model_calls": 0, "review_status": result.get("review", {}).get("status"),
                  "host_stdio_exit_code": host_check.returncode,
                  "passed": prepared.returncode == generated.returncode == host_check.returncode == 0 and manifest_ok}
        (output / "results.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(report, indent=2))
        return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
