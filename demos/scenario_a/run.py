#!/usr/bin/env python3
"""Scenario A - real WASM/VM performance analysis with the doctor skill.

Runs, against the LOCAL read-only VM harness (no devnet, no libwasmer change):
  1. analyze.py  -> analysis.json (static WASM + measured VM lifecycle stages)
  2. diagnose.py -> diagnosis.json + report.md (rule engine)

Then verifies the documented expected result (see expected_result.json).

Usage:
    python demos/scenario_a/run.py                # full run (~1 min)
    python demos/scenario_a/run.py --samples 10   # shorter
    python demos/scenario_a/run.py --reuse        # reuse existing analysis.json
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
SKILL = os.path.join(POC_ROOT, "skills", "chainmaker-performance-doctor", "scripts")
ANALYZE = os.path.join(SKILL, "analyze.py")
DIAGNOSE = os.path.join(SKILL, "diagnose.py")
WASM = os.path.join(POC_ROOT, "data", "compute-go-cvw.wasm")
OUT = os.path.join(POC_ROOT, "reports", "phase3", "demo_a")
EXPECTED = os.path.join(HERE, "expected_result.json")


def run(cmd: list[str]) -> int:
    print("$", " ".join(cmd))
    proc = subprocess.run(cmd, cwd=POC_ROOT)
    return proc.returncode


def sections(report: str) -> set[int]:
    return {int(m.group(1)) for m in re.finditer(r"^## ([1-8])\. ", report, re.M)}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--samples", type=int, default=30)
    ap.add_argument("--warmup", type=int, default=3)
    ap.add_argument("--reuse", action="store_true",
                    help="reuse reports/phase3/demo_a/analysis.json")
    args = ap.parse_args()

    with open(EXPECTED, encoding="utf-8") as f:
        expected = json.load(f)["expected"]

    if not args.reuse:
        rc = run([sys.executable, ANALYZE, "--wasm", WASM, "--method", "bigNumCal",
                  "--mode", "runtime", "--samples", str(args.samples),
                  "--warmup", str(args.warmup), "--trace-mode", "audit",
                  "--output", OUT])
        if rc != 0:
            print(f"FAIL: analyze.py exited {rc}")
            return rc

    rc = run([sys.executable, DIAGNOSE,
              "--analysis", os.path.join(OUT, "analysis.json"),
              "--output", OUT])
    if rc != 0:
        print(f"FAIL: diagnose.py exited {rc}")
        return rc

    with open(os.path.join(OUT, "analysis.json"), encoding="utf-8") as f:
        analysis = json.load(f)
    with open(os.path.join(OUT, "diagnosis.json"), encoding="utf-8") as f:
        diag = json.load(f)
    with open(os.path.join(OUT, "report.md"), encoding="utf-8") as f:
        report = f.read()

    checks = []
    dyn = analysis["dynamic"]
    checks.append(("dynamic status is MEASURED", dyn["status"] == "MEASURED"))
    checks.append(("correctness.ok is true", (dyn.get("correctness") or {}).get("ok") is True))
    checks.append(("timeline.json written (audit mode)",
                   os.path.isfile(os.path.join(OUT, "raw_analysis", "timeline.json"))))
    checks.append(("perturbation disclosed",
                   (dyn.get("perturbation") or {}).get("classification")
                   == "TRACE_INSTRUMENTED_NOT_BASELINE"))
    triggered = {f["rule_id"] for f in diag["facts"]}
    checks.append((f"expected rules triggered: {expected['triggered_rules']}",
                   triggered == set(expected["triggered_rules"])))
    checks.append(("no rule evaluation errors",
                   all(r["status"] != "ERROR" for r in diag["rule_results"])))
    checks.append(("report has all 8 sections", sections(report) == set(range(1, 9))))
    checks.append(("stage-P50 ratio is named as a ratio, not a total share",
                   "vm.instance_to_call_p50_ratio" in analysis["metrics"]))
    checks.append(("report states stage ratio != end-to-end share and "
                   "instrumented != unperturbed",
                   all(s in report for s in expected.get("scope_statements", []))))
    root_causes = [f for f in diag["facts"] if f.get("root_cause_hypotheses")]
    checks.append(("root causes are listed as HYPOTHESIS candidates",
                   bool(root_causes) and "根因假设" in report))

    print("\n=== SCENARIO A VERIFICATION ===")
    ok = True
    for name, passed in checks:
        print(f"[{'PASS' if passed else 'FAIL'}] {name}")
        ok = ok and passed
    print(f"    triggered   : {sorted(triggered)}")
    print(f"    call_method : {analysis['metrics']['vm.call_method_p50_ms']['value']} ms "
          f"(P50, instrumented)")
    print(f"    instance    : {analysis['metrics']['vm.new_instance_total_p50_ms']['value']} ms "
          f"(P50, instrumented)")
    print(f"    artifacts   : {OUT}")
    print("\nRESULT:", "PASS" if ok else "FAIL")
    print("\n报告：")
    print(f"  {os.path.join(OUT, 'report.md')}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
