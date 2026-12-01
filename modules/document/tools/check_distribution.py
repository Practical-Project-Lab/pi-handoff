"""Check wheel/sdist members and compare packaged Python bytes with this source tree."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import re
import tarfile
import zipfile
from release_files import LOCAL_ONLY

ROOT = Path(__file__).resolve().parents[1]
FORBIDDEN = {"outputs", "verification", ".venv", ".build-tools", ".build-deps", "node_modules", ".runtime",
             "__pycache__", "rag_prototype", "downloads", "runs"}


def inspect(name: str, raw: bytes) -> list[str]:
    path = PurePosixPath(name)
    issues = []
    if path.is_absolute() or ".." in path.parts or any(part in FORBIDDEN for part in path.parts):
        issues.append("forbidden_member")
    if any(path.as_posix() == rel or path.as_posix().endswith("/" + rel) for rel in LOCAL_ONLY):
        issues.append("local_only_member")
    if (path.name == ".env" or path.name.startswith(".env.")) and path.name != ".env.example":
        issues.append("environment_file")
    if path.suffix.lower() in {".db", ".sqlite", ".sqlite3", ".exe", ".pyd", ".dll", ".pyc"}:
        issues.append("runtime_or_data_binary")
    try:
        text = raw.decode("utf-8")
    except UnicodeError:
        text = ""
    if re.search(r"[A-Za-z]:[\\/]Users[\\/]|/[U]sers/|/[h]ome/", text):
        issues.append("hardcoded_local_path")
    if re.search(r"\bsk-ant-[A-Za-z0-9_-]{30,}|\bgh[pousr]_[A-Za-z0-9]{30,}", text):
        issues.append("credential_pattern_candidate")
    return issues


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dist-dir", type=Path, default=ROOT / "dist")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    rows = []
    for archive in sorted(args.dist_dir.glob("*")):
        if archive.suffix == ".whl":
            with zipfile.ZipFile(archive) as stream:
                members = {n: stream.read(n) for n in stream.namelist() if not n.endswith("/")}
            packaged_sources = {"src/" + n: raw for n, raw in members.items() if n.startswith("document_agent/")}
            expected_files = []
        elif archive.name.endswith(".tar.gz"):
            with tarfile.open(archive) as stream:
                members = {m.name: stream.extractfile(m).read() for m in stream.getmembers() if m.isfile()}
            packaged_sources = {"/".join(PurePosixPath(n).parts[1:]): raw for n, raw in members.items()}
            expected_files = ["README.md", "pyproject.toml", "MANIFEST.in", ".gitignore", ".gitattributes", ".env.example"]
            for directory, suffixes in [("docs", {".md", ".json"}), ("tools", {".py", ".mjs"}), ("tests", {".py"}),
                                        ("adapters/pi", {".mjs", ".json"}),
                                        ("examples/repository", {".py", ".cs", ".md"})]:
                expected_files.extend(p.relative_to(ROOT).as_posix() for p in (ROOT / directory).rglob("*")
                                      if p.is_file() and p.suffix in suffixes)
            expected_files.extend(p.relative_to(ROOT).as_posix() for p in (ROOT / "examples").glob("*.json"))
            expected_files = [rel for rel in expected_files if rel not in LOCAL_ONLY]
        else:
            continue
        problems = [{"member": name, "issues": found} for name, raw in members.items() if (found := inspect(name, raw))]
        mismatches = [rel for rel, raw in packaged_sources.items()
                      if (rel.startswith("src/document_agent/") or rel in expected_files)
                      and (not (ROOT / rel).is_file() or (ROOT / rel).read_bytes() != raw)]
        expected = [p.relative_to(ROOT).as_posix() for p in (ROOT / "src/document_agent").rglob("*")
                    if p.is_file() and "__pycache__" not in p.parts and p.suffix in {".py", ".md", ".json"}]
        missing = sorted(set(expected + expected_files) - set(packaged_sources))
        rows.append({"archive": archive.name, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
                     "members": len(members), "problems": problems, "source_mismatches": mismatches,
                     "missing_package_files": missing, "passed": not problems and not mismatches and not missing})
    report = {"archives": rows, "passed": len(rows) >= 2 and all(r["passed"] for r in rows),
              "scope": "distribution_file_and_pattern_checks_not_a_secret_detection_guarantee"}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
