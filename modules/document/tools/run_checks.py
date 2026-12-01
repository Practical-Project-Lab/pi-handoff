"""Run independent release unit tests with durable JSON/log receipts; no model calls."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.dont_write_bytecode = True
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists():
        parser.error("새 검사 출력 폴더를 지정해야 합니다.")
    output.mkdir(parents=True)
    # An accidental test-network call must fail; API transports are patched in tests.
    def audit(event, arguments):
        if event.startswith("socket."):
            raise RuntimeError("Network is disabled in release unit checks")
    sys.addaudithook(audit)
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    log = io.StringIO()
    result = unittest.TextTestRunner(stream=log, verbosity=2).run(suite)
    report = {"date_utc": datetime.now(timezone.utc).isoformat(), "tests_run": result.testsRun,
              "passed": result.testsRun - len(result.failures) - len(result.errors) - len(result.skipped),
              "failures": len(result.failures), "errors": len(result.errors),
              "skipped": [{"test": str(test), "reason": reason} for test, reason in result.skipped],
              "successful": result.wasSuccessful(), "network_disabled": True, "real_model_calls": 0,
              "scope": "independent_release_tests_not_original_159_or_node_53"}
    (output / "tests.log").write_text(log.getvalue(), encoding="utf-8")
    (output / "results.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if not result.wasSuccessful():
        print(log.getvalue(), file=sys.stderr)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    raise SystemExit(main())
