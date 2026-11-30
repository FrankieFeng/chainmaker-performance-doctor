#!/usr/bin/env python3
"""ChainMaker Performance Doctor - evidence adapter (analyze).

Wraps the existing `cm_profiler.py` (WABT/Twiggy static analysis + VM lifecycle
dynamic adapter) and normalizes its artifacts into ONE `analysis.json` that the
rule engine (`diagnose.py`) consumes.

This script never invents numbers:

* If a dynamic measurement was not run (or was UNSUPPORTED / FAILED), the
  corresponding metrics are simply absent and `dynamic.status` says why.
* Static opcode counts and byte sizes are labeled STATIC and are never turned
  into CPU-time estimates.

Usage (from the cm-profiler-poc root):

    python skills/chainmaker-performance-doctor/scripts/analyze.py \
        --wasm data/compute-go-cvw.wasm --method bigNumCal --mode runtime \
        --samples 30 --output reports/phase3/demo_a

Or reuse an existing profile.json without re-running the VM:

    python .../analyze.py --profile reports/runtime_demo/profile.json --output out
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import platform
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
POC_ROOT = os.path.dirname(os.path.dirname(SKILL_ROOT))
PROFILER = os.path.join(POC_ROOT, "cm_profiler.py")

SCHEMA = "cm-doctor/analysis-v1"


def load_json(path: str):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def write_json(path: str, payload) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


def metric(value, unit: str, evidence_class: str, evidence: str, derivation: str = ""):
    if value is None:
        return None
    return {"value": value, "unit": unit, "class": evidence_class,
            "evidence": evidence, "derivation": derivation or None}


def run_profiler(args) -> tuple[int, str]:
    cmd = [sys.executable, PROFILER, "analyze",
           "--wasm", os.path.abspath(args.wasm),
           "--output", os.path.join(os.path.abspath(args.output), "raw_analysis"),
           "--mode", args.mode,
           "--samples", str(args.samples),
           "--warmup", str(args.warmup),
           "--trace-mode", args.trace_mode]
    if args.method:
        cmd += ["--method", args.method]
    if args.native_bench_log:
        cmd += ["--native-bench-log", args.native_bench_log]
    if args.wsl_distro:
        cmd += ["--wsl-distro", args.wsl_distro]
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def build_analysis(profile: dict, artifacts: dict, label: str) -> dict:
    contract = profile.get("contract", {}) or {}
    dyn = profile.get("dynamic", {}) or {}
    static = profile.get("static", {}) or {}
    evidence = {}
    metrics = {}
    warnings = []

    def ev(eid: str, cls: str, desc: str, value, source: str):
        evidence[eid] = {"class": cls, "description": desc, "value": value,
                         "source": source}

    ev("EV-WASM-IDENTITY", "STATIC",
       "Input WASM identity (sha256/size) - the only identity this report is valid for",
       {"sha256": contract.get("sha256"), "size_bytes": contract.get("size_bytes")},
       "profile.json:contract")
    ev("EV-TOOL-VERSIONS", "STATIC", "Tool and VM versions used for this evidence",
       profile.get("tool_versions") or {}, "profile.json:tool_versions")
    if dyn.get("meta"):
        m = dyn["meta"]
        ev("EV-VM-ENVIRONMENT", "MEASURED",
           "VM module, harness and libwasmer provenance",
           {"vm_module": m.get("vm_module"), "harness": m.get("harness"),
            "libwasmer": m.get("libwasmer"), "go_version": m.get("go_version")},
           "profile.json:dynamic.meta")

    static_block = {
        "class": "STATIC",
        "total_static_opcodes": static.get("total_static_opcodes"),
        "defined_functions": static.get("defined_functions"),
        "code_section_bytes": static.get("code_section_bytes"),
        "go_runtime_stdlib_bytes_estimate": static.get("go_runtime_stdlib_bytes_estimate"),
        "contract_user_bytes_estimate": static.get("contract_user_bytes_estimate"),
        "reconciliation_ok": static.get("reconciliation_ok"),
        "note": "Static occurrence counts / byte sizes. NOT execution counts and NOT time.",
    }
    if static.get("total_static_opcodes") is not None:
        ev("EV-STATIC-OPCODES", "STATIC",
           "Module-wide static opcode occurrences (wasm-stats; not dynamic)",
           static.get("total_static_opcodes"), "profile.json:static")
        metrics["static.total_opcodes"] = metric(
            static.get("total_static_opcodes"), "count", "STATIC", "EV-STATIC-OPCODES")
        metrics["static.code_section_bytes"] = metric(
            static.get("code_section_bytes"), "bytes", "STATIC", "EV-STATIC-OPCODES")
        metrics["static.user_code_bytes_estimate"] = metric(
            static.get("contract_user_bytes_estimate"), "bytes", "STATIC", "EV-STATIC-OPCODES",
            "name-prefix heuristic (Go runtime/stdlib vs contract user code)")

    method = profile.get("method")
    method_block = None
    inventory = artifacts.get("function_inventory")
    if inventory and method:
        entry = next((f for f in inventory.get("functions", [])
                      if f.get("exported_as") == method or f.get("name") == method), None)
        if entry:
            method_block = {
                "name": method,
                "body_size_bytes": entry.get("body_size_bytes"),
                "static_instruction_count": entry.get("static_instruction_count"),
                "top_opcode": entry.get("top_opcode"),
                "category_breakdown": entry.get("category_breakdown"),
                "note": "Body of the exported wrapper only. Callees (e.g. math/big) "
                        "carry the algorithm; this size says nothing about CPU time.",
            }
            ev("EV-METHOD-STATIC", "STATIC",
               f"Static size of exported method `{method}` body (wrapper only)",
               method_block, "function_inventory.json")
            metrics["static.method_body_bytes"] = metric(
                entry.get("body_size_bytes"), "bytes", "STATIC", "EV-METHOD-STATIC")
            metrics["static.method_instr_count"] = metric(
                entry.get("static_instruction_count"), "count", "STATIC", "EV-METHOD-STATIC")

    dynamic_block = {
        "status": dyn.get("status"),
        "reason": dyn.get("reason"),
        "method": dyn.get("method"),
        "trace_mode": dyn.get("trace_mode"),
        "sample_accounting": dyn.get("sample_accounting"),
        "correctness": dyn.get("correctness"),
        "stages": dyn.get("stages") or {},
        "perturbation": (dyn.get("meta") or {}).get("perturbation"),
        "instrumentation_reference_ms": dyn.get("instrumentation_overhead_reference_ms"),
        "internal_consistency": dyn.get("internal_consistency"),
        "supported_methods": dyn.get("supported_methods"),
        "timeline_available": bool(dyn.get("timeline")),
    }

    stages = dynamic_block["stages"] or {}

    def stage(name, field):
        s = stages.get(name) or {}
        return s.get(field)

    def add_vm_metric(key, value, unit, eid, desc, derivation=""):
        if value is None:
            return
        ev(eid, "MEASURED_INSTRUMENTED", desc, value, "profile.json:dynamic.stages")
        metrics[key] = metric(value, unit, "MEASURED_INSTRUMENTED", eid, derivation)

    add_vm_metric("vm.call_method_p50_ms", stage("call_method", "p50"), "ms",
                  "EV-VM-CALL-P50", "P50 of SimContext.CallMethod (T6->T7), trace-instrumented")
    add_vm_metric("vm.call_method_p95_ms", stage("call_method", "p95"), "ms",
                  "EV-VM-CALL-P95", "P95 of SimContext.CallMethod, trace-instrumented")
    add_vm_metric("vm.guest_business_p50_ms", stage("guest_business_call", "p50"), "ms",
                  "EV-VM-GUEST-P50", "P50 of guest business body only (business_before->return)")
    add_vm_metric("vm.new_instance_total_p50_ms", stage("new_instance_total", "p50"), "ms",
                  "EV-VM-INSTANCE-TOTAL", "P50 of T0->T3 (Store+WASI+Instance+_start)")
    add_vm_metric("vm.new_instance_instantiate_p50_ms",
                  stage("new_instance_instantiate", "p50"), "ms",
                  "EV-VM-INSTANTIATE", "P50 of T0->T1 (Store/WASI/NewInstance)")
    add_vm_metric("vm.wasi_start_p50_ms", stage("wasi_start", "p50"), "ms",
                  "EV-VM-WASI-START", "P50 of guest _start (T2->T3)")
    add_vm_metric("vm.close_total_p50_ms", stage("close_total", "p50"), "ms",
                  "EV-VM-CLOSE", "P50 of T8 close_begin->close_done")

    call_p50 = stage("call_method", "p50")
    guest_p50 = stage("guest_business_call", "p50")
    inst_p50 = stage("new_instance_total", "p50")
    call_p95 = stage("call_method", "p95")
    ref_ms = dynamic_block["instrumentation_reference_ms"]

    if call_p50 and guest_p50 is not None:
        share = round(guest_p50 / call_p50, 4)
        ev("EV-VM-GUEST-SHARE", "MEASURED_INSTRUMENTED",
           "Guest business P50 / CallMethod P50 (both instrumented)",
           share, "derived from profile.json:dynamic.stages")
        metrics["vm.guest_business_share"] = metric(
            share, "ratio", "MEASURED_INSTRUMENTED", "EV-VM-GUEST-SHARE",
            "guest_business_p50 / call_method_p50")
    if call_p50 and inst_p50 is not None:
        ratio = round(inst_p50 / call_p50, 4)
        stages = dyn.get("stages") or {}
        inst_n = (stages.get("new_instance_total") or {}).get("samples")
        call_n = (stages.get("call_method") or {}).get("samples")
        ev("EV-VM-INSTANCE-TO-CALL-RATIO", "MEASURED_INSTRUMENTED",
           "Instance-creation P50 / CallMethod P50 (ratio of two stage P50s, "
           "both instrumented; NOT a share of end-to-end transaction time; "
           f"n_inst={inst_n} covers every traced instance creation incl. pool "
           f"refill, n_call={call_n} mixes fresh and reuse calls)",
           ratio, "derived from profile.json:dynamic.stages")
        metrics["vm.instance_to_call_p50_ratio"] = metric(
            ratio, "ratio", "MEASURED_INSTRUMENTED", "EV-VM-INSTANCE-TO-CALL-RATIO",
            "new_instance_total_p50 / call_method_p50; a stage-P50 ratio, not a "
            "transaction-total share and not an unperturbed baseline; sample "
            f"composition differs (instances={inst_n}, calls={call_n}), so treat "
            "it as an order-of-magnitude comparison only")
    if call_p50 and call_p95:
        tail = round(call_p95 / call_p50, 4)
        ev("EV-VM-CALL-TAIL", "MEASURED_INSTRUMENTED",
           "CallMethod P95/P50 tail ratio", tail, "derived")
        metrics["vm.call_tail_ratio"] = metric(
            tail, "ratio", "MEASURED_INSTRUMENTED", "EV-VM-CALL-TAIL",
            "call_method_p95 / call_method_p50")
    if call_p50 and ref_ms:
        floor_ratio = round(ref_ms / call_p50, 4)
        ev("EV-VM-TRACE-OVERHEAD", "MEASURED_INSTRUMENTED",
           "Independent 8 MiB SHA-256 reference / CallMethod P50 (instrumentation floor share)",
           floor_ratio, "host measurement + derived")
        metrics["vm.trace_overhead_floor_ratio"] = metric(
            floor_ratio, "ratio", "MEASURED_INSTRUMENTED", "EV-VM-TRACE-OVERHEAD",
            "instrumentation_reference_ms / call_method_p50 (reference floor, not subtracted)")
        metrics["vm.instrumentation_reference_ms"] = metric(
            ref_ms, "ms", "MEASURED", "EV-VM-TRACE-OVERHEAD",
            "Python hashlib SHA-256 over one 8 MiB buffer on the analysis host")

    acc = dynamic_block.get("sample_accounting") or {}
    if acc:
        metrics["vm.calls_observed"] = metric(
            acc.get("calls_observed"), "count", "MEASURED", "EV-VM-ENVIRONMENT",
            "observed contract calls (fresh + reuse), not requested samples")
        metrics["vm.instances_observed"] = metric(
            acc.get("instances_observed"), "count", "MEASURED", "EV-VM-ENVIRONMENT")

    if dynamic_block["status"] == "UNSUPPORTED":
        warnings.append("dynamic analysis UNSUPPORTED: " + str(dyn.get("reason")))
    elif dynamic_block["status"] == "FAILED":
        warnings.append("dynamic analysis FAILED: " + str(dyn.get("reason")))
    elif dynamic_block["status"] == "MEASURED":
        corr = dynamic_block.get("correctness") or {}
        if corr.get("ok") is not True:
            warnings.append("dynamic measurement correctness checks FAILED; "
                            "timings are retained as evidence but not as a valid baseline.")
        warnings.append("All VM stage timings are TRACE_INSTRUMENTED_NOT_BASELINE "
                        "(the trace helper SHA-256 hashes the whole linear memory at "
                        "every marker).")

    analysis = {
        "schema": SCHEMA,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "label": label,
        "simulated": False,
        "subject": {
            "wasm": contract.get("wasm"),
            "sha256": contract.get("sha256"),
            "size_bytes": contract.get("size_bytes"),
            "method": method,
            "mode": profile.get("mode"),
            "contract_name": (dyn.get("meta") or {}).get("contract"),
        },
        "environment": {
            "analysis_host": {"platform": platform.platform(),
                              "python": sys.version.split()[0]},
            "tool_versions": profile.get("tool_versions") or {},
            "vm_module": (dyn.get("meta") or {}).get("vm_module"),
            "libwasmer": (dyn.get("meta") or {}).get("libwasmer"),
            "go_version": (dyn.get("meta") or {}).get("go_version"),
            "trace_mode": dyn.get("trace_mode"),
            "trace_perturbation": dynamic_block["perturbation"],
            "instrumentation_reference_ms": ref_ms,
        },
        "evidence": evidence,
        "static": static_block,
        "method_static": method_block,
        "dynamic": dynamic_block,
        "metrics": metrics,
        "unsupported": profile.get("unsupported") or [],
        "warnings": warnings,
        "source_artifacts": artifacts.get("paths", {}),
        "notes": [
            "Static opcode counts are NOT dynamic execution counts and are never "
            "converted into CPU time.",
            "`vm.instance_to_call_p50_ratio` divides two stage P50s. It is not a "
            "share of end-to-end transaction time.",
            "All VM stage timings are TRACE_INSTRUMENTED_NOT_BASELINE: they support "
            "stage-cost observation only, not an unperturbed bottleneck verdict.",
            "Natural-language explanations must cite evidence IDs; numbers must come "
            "from `metrics`/`evidence` only.",
        ],
    }
    if profile.get("native_proxy_note"):
        analysis["native_proxy_note"] = profile["native_proxy_note"]
    return analysis


def collect_artifacts(outdir: str) -> dict:
    paths = {}
    for name, fn in (("profile", "profile.json"),
                     ("opcode_distribution", "opcode_distribution.json"),
                     ("function_inventory", "function_inventory.json"),
                     ("wasm_size_report", "wasm_size_report.json"),
                     ("timeline", "timeline.json"),
                     ("summary", "summary.md")):
        p = os.path.join(outdir, fn)
        if os.path.isfile(p):
            paths[name] = os.path.abspath(p)
    data = {}
    if "profile" in paths:
        data["profile"] = load_json(paths["profile"])
    if "function_inventory" in paths:
        data["function_inventory"] = load_json(paths["function_inventory"])
    data["paths"] = paths
    return data


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="doctor-analyze",
        description="Normalize cm_profiler artifacts (static WASM + VM lifecycle) "
                    "into analysis.json for the performance doctor rule engine.")
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--wasm", help="WASM contract to analyze")
    src.add_argument("--profile", help="existing cm_profiler profile.json (skip re-running)")
    src.add_argument("--analysis", help="existing analysis.json (copy through)")
    ap.add_argument("--method", default=None,
                    help="contract method; dynamic adapter currently supports bigNumCal only")
    ap.add_argument("--mode", choices=["static", "runtime"], default="static")
    ap.add_argument("--samples", type=int, default=30)
    ap.add_argument("--warmup", type=int, default=3)
    ap.add_argument("--trace-mode", choices=["audit", "timing"], default="audit")
    ap.add_argument("--native-bench-log", default=None)
    ap.add_argument("--wsl-distro", default=None)
    ap.add_argument("--label", default=None, help="short label shown in the report")
    ap.add_argument("--output", required=True, help="output directory")
    args = ap.parse_args()

    outdir = os.path.abspath(args.output)
    os.makedirs(outdir, exist_ok=True)

    if args.analysis:
        payload = load_json(args.analysis)
        write_json(os.path.join(outdir, "analysis.json"), payload)
        print(f"[doctor-analyze] reused existing analysis: {args.analysis}")
        return 0

    exit_code = 0
    if args.profile:
        artifacts = collect_artifacts(os.path.dirname(os.path.abspath(args.profile)))
        if "profile" not in artifacts:
            print(f"ERROR: profile.json not found: {args.profile}", file=sys.stderr)
            return 2
        # allow the sibling artifacts to be absent
        artifacts.setdefault("paths", {})["profile"] = os.path.abspath(args.profile)
    else:
        if not os.path.isfile(PROFILER):
            print(f"ERROR: cm_profiler.py not found at {PROFILER}", file=sys.stderr)
            return 2
        if args.mode == "runtime" and not args.method:
            print("ERROR: --mode runtime requires --method", file=sys.stderr)
            return 2
        exit_code, log = run_profiler(args)
        sys.stderr.write(log)
        artifacts = collect_artifacts(os.path.join(outdir, "raw_analysis"))
        if "profile" not in artifacts:
            print("ERROR: cm_profiler produced no profile.json", file=sys.stderr)
            return exit_code or 3

    profile = artifacts["profile"]
    label = args.label or os.path.basename(profile.get("contract", {}).get("wasm") or "wasm")
    analysis = build_analysis(profile, artifacts, label)
    path = os.path.join(outdir, "analysis.json")
    write_json(path, analysis)

    dyn_status = (analysis.get("dynamic") or {}).get("status")
    print(f"[doctor-analyze] wrote {path}")
    print(f"    subject : {analysis['subject'].get('wasm')}")
    print(f"    dynamic : {dyn_status}"
          + (f" ({analysis['dynamic'].get('reason')})" if dyn_status != "MEASURED" else ""))
    print(f"    metrics : {len(analysis['metrics'])}")
    for w in analysis.get("warnings", []):
        print(f"    warn    : {w}")

    if exit_code:
        return exit_code
    if dyn_status == "UNSUPPORTED":
        return 6
    if dyn_status == "FAILED":
        corr = (analysis.get("dynamic") or {}).get("correctness") or {}
        return 7 if corr.get("ok") is False else 5
    return 0


if __name__ == "__main__":
    sys.exit(main())
