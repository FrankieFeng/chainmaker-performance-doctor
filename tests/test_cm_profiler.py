#!/usr/bin/env python3
"""Regression tests for cm_profiler.py (Phase 2 reliability fixes).

Run from the POC root:
    python -m unittest discover -s tests -v

Covers Task 1 acceptance:
  * two different real WASM contracts reconcile (no off-by-one),
  * reconciliation is a real per-opcode three-way check (not a tautology),
  * an invalid WASM aborts before opcode/size analysis.

These tests use the real WABT tools (native, or via WSL on Windows).
They do not need the ChainMaker VM and do not touch any network.
Optional dynamic test: set CM_RUN_DYNAMIC=1 (requires the local Go module).
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROFILER = os.path.join(ROOT, "cm_profiler.py")
CONTRACTS = ["compute-go-cvw.wasm", "fact-go.wasm"]


def run_analyze(wasm: str, outdir: str, extra: list[str] | None = None):
    cmd = [sys.executable, PROFILER, "analyze", "--wasm", wasm,
           "--output", outdir, "--mode", "static"] + (extra or [])
    return subprocess.run(cmd, capture_output=True, text=True, timeout=900)


class StaticReconciliationTests(unittest.TestCase):
    def _analyze(self, name: str):
        wasm = os.path.join(ROOT, "data", name)
        self.assertTrue(os.path.isfile(wasm), f"missing test fixture: {wasm}")
        tmp = tempfile.mkdtemp(prefix="cmprof-test-")
        proc = run_analyze(wasm, tmp)
        self.assertEqual(proc.returncode, 0,
                         msg=f"analyze failed\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        with open(os.path.join(tmp, "opcode_distribution.json"), encoding="utf-8") as f:
            dist = json.load(f)
        with open(os.path.join(tmp, "profile.json"), encoding="utf-8") as f:
            profile = json.load(f)
        return dist, profile, tmp

    def test_two_contracts_reconcile(self):
        seen = {}
        for name in CONTRACTS:
            with self.subTest(contract=name):
                dist, profile, _ = self._analyze(name)
                # 1) The historical off-by-one: parsed must equal reported.
                self.assertEqual(dist["total_opcodes_parsed"],
                                 dist["total_opcodes_reported"])
                self.assertGreater(dist["total_opcodes_reported"], 0)
                # 2) Independent reconciliation, per-opcode and totals.
                rec = dist["reconciliation"]
                self.assertTrue(rec["reconciliation_ok"])
                self.assertEqual(rec["mismatch_count"], 0)
                self.assertTrue(all(rec["checks"].values()),
                                msg=f"failed checks: {rec['checks']}")
                # 3) code + non-code init expressions == wasm-stats total.
                self.assertEqual(
                    dist["code_section_opcodes"] + dist["non_code_init_expression_opcodes"],
                    dist["total_opcodes_reported"])
                # 4) profile classifies evidence.
                self.assertEqual(profile["evidence_classes"]["static_opcodes"]["_source"],
                                 "STATIC")
                self.assertTrue(profile["static"]["reconciliation_ok"])
                seen[name] = dist["total_opcodes_reported"]
        # Regression value: the two contracts are genuinely different inputs.
        self.assertEqual(len(set(seen.values())), 2, msg=f"totals: {seen}")

    def test_invalid_wasm_aborts(self):
        tmp = tempfile.mkdtemp(prefix="cmprof-bad-")
        bad = os.path.join(tmp, "broken.wasm")
        # Valid magic/version, then garbage: wasm-validate must reject it.
        with open(bad, "wb") as f:
            f.write(b"\x00asm\x01\x00\x00\x00" + b"\xff" * 32)
        out = os.path.join(tmp, "report")
        proc = run_analyze(bad, out)
        self.assertEqual(proc.returncode, 1,
                         msg=f"expected abort exit 1\nSTDOUT:\n{proc.stdout}\n"
                             f"STDERR:\n{proc.stderr}")
        with open(os.path.join(out, "profile.json"), encoding="utf-8") as f:
            profile = json.load(f)
        self.assertEqual(profile["status"], "INVALID_WASM")
        # Must NOT continue into static analysis.
        self.assertFalse(os.path.exists(os.path.join(out, "opcode_distribution.json")))
        self.assertFalse(os.path.exists(os.path.join(out, "function_inventory.json")))


@unittest.skipUnless(os.environ.get("CM_RUN_DYNAMIC") == "1",
                     "set CM_RUN_DYNAMIC=1 to run the local VM harness test")
class DynamicHarnessTests(unittest.TestCase):
    def test_compute_bignumcal_measured(self):
        wasm = os.path.join(ROOT, "data", "compute-go-cvw.wasm")
        out = tempfile.mkdtemp(prefix="cmprof-dyn-")
        proc = run_analyze(wasm, out, ["--mode", "runtime", "--method", "bigNumCal",
                                       "--samples", "10", "--warmup", "1"])
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        with open(os.path.join(out, "profile.json"), encoding="utf-8") as f:
            profile = json.load(f)
        dyn = profile["dynamic"]
        self.assertEqual(dyn["status"], "MEASURED")
        self.assertTrue(dyn["correctness"]["ok"])
        self.assertGreater(dyn["stages"]["call_method"]["p50"], 0)
        self.assertTrue(os.path.exists(os.path.join(out, "timeline.json")))
        # Phase 3: requested != observed, warmup really applied, perturbation disclosed.
        acc = dyn["sample_accounting"]
        self.assertEqual(acc["requested_samples"], 10)
        self.assertGreaterEqual(acc["calls_observed"], 10)
        self.assertGreater(acc["instances_observed"], 0)
        self.assertTrue(all(v >= 1 for v in acc["warmup_dropped_per_stage"].values()))
        self.assertEqual(dyn["trace_mode"], "audit")
        self.assertEqual(dyn["meta"]["perturbation"]["classification"],
                         "TRACE_INSTRUMENTED_NOT_BASELINE")
        self.assertIsNotNone(dyn["instrumentation_overhead_reference_ms"])
        self.assertTrue(dyn["internal_consistency"]["ok"])

    def test_timing_mode_omits_timeline(self):
        wasm = os.path.join(ROOT, "data", "compute-go-cvw.wasm")
        out = tempfile.mkdtemp(prefix="cmprof-timing-")
        proc = run_analyze(wasm, out, ["--mode", "runtime", "--method", "bigNumCal",
                                       "--samples", "5", "--warmup", "0",
                                       "--trace-mode", "timing"])
        self.assertEqual(proc.returncode, 0, msg=proc.stdout + proc.stderr)
        self.assertFalse(os.path.exists(os.path.join(out, "timeline.json")))
        with open(os.path.join(out, "profile.json"), encoding="utf-8") as f:
            dyn = json.load(f)["dynamic"]
        self.assertEqual(dyn["status"], "MEASURED")
        self.assertEqual(dyn["trace_mode"], "timing")
        # The perturbation disclosure must still be present.
        self.assertIn("TRACE_INSTRUMENTED", dyn["meta"]["perturbation"]["classification"])


class RuntimeContractTests(unittest.TestCase):
    """CLI must never report success when runtime analysis did not measure.

    These paths return before `go test` runs, so they need neither the VM nor
    a long timeout; they do need the harness interpreter (WSL on Windows).
    """

    def _run(self, extra):
        wasm = os.path.join(ROOT, "data", "compute-go-cvw.wasm")
        out = tempfile.mkdtemp(prefix="cmprof-contract-")
        return run_analyze(wasm, out, extra), out

    def test_unsupported_method_exits_nonzero_without_fabricating(self):
        proc, out = self._run(["--mode", "runtime", "--method", "hashCal"])
        if proc.returncode == 5 and "harness exited" in (proc.stderr or ""):
            self.skipTest("dynamic harness interpreter unavailable in this environment")
        self.assertEqual(proc.returncode, 6,
                         msg=f"expected UNSUPPORTED exit 6\n{proc.stdout}\n{proc.stderr}")
        with open(os.path.join(out, "profile.json"), encoding="utf-8") as f:
            dyn = json.load(f)["dynamic"]
        self.assertEqual(dyn["status"], "UNSUPPORTED")
        self.assertIn("bigNumCal", dyn.get("supported_methods", []))
        self.assertEqual(dyn.get("stages"), None)  # never fabricate timings

    def test_runtime_without_method_is_usage_error(self):
        proc, out = self._run(["--mode", "runtime"])
        self.assertEqual(proc.returncode, 2,
                         msg=f"expected usage exit 2\n{proc.stdout}\n{proc.stderr}")
        self.assertFalse(os.path.exists(os.path.join(out, "profile.json")))

    def test_static_mode_without_method_still_exit_zero(self):
        proc, out = self._run([])
        self.assertEqual(proc.returncode, 0, msg=proc.stderr)
        with open(os.path.join(out, "profile.json"), encoding="utf-8") as f:
            profile = json.load(f)
        self.assertEqual(profile["dynamic"]["status"], "SKIPPED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
