#!/usr/bin/env python3
"""Scenario B - multi-node consensus/execution log diagnosis (SIMULATED).

The logs under `logs/` are generated fixtures that imitate ChainMaker v2.3.5
TBFT `system.log` lines. They are NOT real采集 data; the runner passes
`--simulated` so every fact is labeled SIMULATED in the report.

Usage:
    python demos/scenario_b/run.py             # regenerate fixtures + diagnose
    python demos/scenario_b/run.py --no-regen  # reuse existing logs/
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
POC_ROOT = os.path.dirname(os.path.dirname(HERE))
DIAGNOSE = os.path.join(POC_ROOT, "skills", "chainmaker-performance-doctor",
                        "scripts", "diagnose.py")
GEN = os.path.join(HERE, "generate_simulated_logs.py")
LOGS = os.path.join(HERE, "logs")
CONFIG = os.path.join(HERE, "config", "chainmaker.yml")
OUT = os.path.join(POC_ROOT, "reports", "phase3", "demo_b")
EXPECTED = os.path.join(HERE, "expected_result.json")


def sections(report: str) -> set[int]:
    return {int(m.group(1)) for m in re.finditer(r"^## ([1-8])\. ", report, re.M)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-regen", action="store_true")
    ap.add_argument("--force-fallback-yaml", action="store_true",
                    help="exercise the built-in minimal YAML parser")
    args = ap.parse_args()

    with open(EXPECTED, encoding="utf-8") as f:
        expected = json.load(f)["expected"]

    if not args.no_regen:
        rc = subprocess.run([sys.executable, GEN], cwd=POC_ROOT).returncode
        if rc != 0:
            print(f"FAIL: generator exited {rc}")
            return rc

    env = dict(os.environ)
    if args.force_fallback_yaml:
        env["CM_DOCTOR_NO_YAML"] = "1"
    cmd = [sys.executable, DIAGNOSE, "--logs", LOGS, "--config", CONFIG,
           "--simulated", "--output", OUT]
    print("$", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=POC_ROOT, env=env)
    if proc.returncode != 0:
        print(f"FAIL: diagnose.py exited {proc.returncode}")
        return proc.returncode

    with open(os.path.join(OUT, "diagnosis.json"), encoding="utf-8") as f:
        diag = json.load(f)
    with open(os.path.join(OUT, "report.md"), encoding="utf-8") as f:
        report = f.read()

    triggered = {f["rule_id"] for f in diag["facts"]}
    missing = {m["rule_id"] for m in diag["missing_evidence"]}

    checks = [
        ("all log evidence labeled SIMULATED",
         all(f["evidence_class"] == "SIMULATED" for f in diag["facts"])),
        (f"expected triggered set {expected['triggered_rules']}",
         triggered == set(expected["triggered_rules"])),
        (f"expected MISSING_EVIDENCE set {expected['missing_evidence_rules']}",
         missing == set(expected["missing_evidence_rules"])),
        ("no rule evaluation errors",
         all(r["status"] != "ERROR" for r in diag["rule_results"])),
        ("report declares SIMULATED", "SIMULATED" in report),
        ("report has all 8 sections", sections(report) == set(range(1, 9))),
        ("cross-node skew is HYPOTHESIS, not fact",
         all(f["classification"] == "HYPOTHESIS"
             for f in diag["facts"] if f["rule_id"] in ("NW-001", "NW-003"))),
    ]

    print("\n=== SCENARIO B VERIFICATION ===")
    ok = True
    for name, passed in checks:
        print(f"[{'PASS' if passed else 'FAIL'}] {name}")
        ok = ok and passed
    print(f"    triggered : {sorted(triggered)}")
    print(f"    missing   : {sorted(missing)}")
    print(f"    artifacts : {OUT}")
    print("\nRESULT:", "PASS" if ok else "FAIL")
    print("\n报告：")
    print(f"  {os.path.join(OUT, 'report.md')}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
