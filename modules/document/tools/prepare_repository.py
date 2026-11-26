"""Prepare only deployable repository files; never copy a workspace wholesale."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import zipfile

from check_distribution import inspect
from release_files import LOCAL_ONLY

ROOT = Path(__file__).resolve().parents[1]


def selected_files():
    files = {ROOT / name for name in ("README.md", "pyproject.toml", "MANIFEST.in", ".gitignore", ".gitattributes", ".env.example")}
    for folder, suffixes in [("src/document_agent", {".py", ".md", ".json"}), ("tests", {".py"}),
                             ("tools", {".py", ".mjs"}), ("docs", {".md", ".json"}),
                             ("adapters/pi", {".mjs", ".json"}), ("examples/repository", {".py", ".cs", ".md"}),
                             (".github/workflows", {".yml"})]:
        files.update(p for p in (ROOT / folder).rglob("*") if p.is_file() and p.suffix in suffixes
                     and "__pycache__" not in p.parts and "node_modules" not in p.parts)
    files.update((ROOT / "examples").glob("*.json"))
    return sorted(p for p in files if p.relative_to(ROOT).as_posix() not in LOCAL_ONLY)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output == ROOT or ROOT.is_relative_to(output) or output.exists():
        parser.error("소스와 분리된 새 출력 폴더를 지정하세요.")
    rows, problems = [], []
    for source in selected_files():
        rel, raw = source.relative_to(ROOT).as_posix(), source.read_bytes()
        issues = inspect(rel, raw)
        if issues:
            problems.append({"path": rel, "issues": issues})
        rows.append({"path": rel, "sha256": hashlib.sha256(raw).hexdigest(), "bytes": len(raw)})
    if problems:
        print(json.dumps({"passed": False, "problems": problems}, indent=2))
        return 1
    output.mkdir(parents=True)
    repository = output / "repository"
    for row in rows:
        target = repository / row["path"]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / row["path"], target)
    report = {"schema_version": "1.0", "passed": True, "files": rows, "source_root": str(ROOT),
              "repository_root": str(repository), "scope": "explicit_source_allowlist_not_a_secret_detection_guarantee"}
    (output / "repository-manifest.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    with zipfile.ZipFile(output / "repository.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for row in rows:
            archive.write(repository / row["path"], row["path"])
    print(json.dumps({"passed": True, "files": len(rows), "bytes": sum(row["bytes"] for row in rows),
                      "repository": str(repository)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
