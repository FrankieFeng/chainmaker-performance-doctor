#!/usr/bin/env python3
"""Lightweight adapter: existing Go lifecycle test -> cm_profiler JSON contract.

This does NOT reimplement ChainMaker execution. It reuses the read-only
diagnostic test `TestInstanceLifecycleMinimal` in the local
chainmaker-vm-wasmer v2.4.0 module, which drives the *production* pool
(`newVmPool` / `pool.NewInstance` -> `SimContext.CallMethod` -> `CloseInstance`)
against `testdata/compute-go.wasm` and method `bigNumCal`.

The test emits `LIFECYCLE {json}` lines when CM_INSTANCE_LIFECYCLE_TRACE=1.
This adapter groups them by instance_id and converts the T0..T8 markers into
stage wall-clock durations.

Contract consumed by `cm_profiler.py --harness-cmd`:
    stdin  : none
    env    : WASM (path the harness can open), METHOD, SAMPLES, WARMUP,
             CM_TRACE_MODE=audit|timing
    stdout : ONE JSON object on the last line:
             {"stages": {"<name>": [ms, ...]},
              "meta": {...}, "correctness": {...}, "sample_accounting": {...}}

Everything else (logs, go test output) goes to stderr.

Measurement semantics (IMPORTANT, never presented as an unperturbed baseline):
    `instance_lifecycle_trace.go` unconditionally computes SHA-256 over the
    *entire* linear memory on every marker (T0..T8, business_*) while holding a
    mutex, then prints a JSON line to stdout. The marker timestamp is taken
    before that hashing, so every measured interval contains at least one full
    memory SHA-256 (8 MiB observed) plus JSON/stdout work. All durations are
    therefore classified TRACE_INSTRUMENTED_NOT_BASELINE.

Warmup:
    Each `go test -count N` iteration is a fresh process, so warmup is applied
    per iteration: for every stage, the first WARMUP samples of each iteration
    are discarded (always keeping at least one sample per iteration). The
    number actually discarded is reported per stage.

Isolation: runs a single-process `go test` binary against local testdata.
It does not touch the four-node devnet, does not write into the module, and
does not rebuild Wasmer (it links the already-built libwasmer.so via rpath).

Exit codes:
    0  measurements produced (check `correctness.ok`; the caller decides)
    2  usage / environment problem OR unsupported method (JSON reason emitted)
    3  go test failed (build or test failure)
    4  measured WASM SHA does not match the requested WASM (refuse to mislabel)
    5  trace parsed but no usable stage pairs
"""

from __future__ import annotations

import calendar
import hashlib
import json
import os
import re
import subprocess
import sys

HARNESS_DIR = os.environ.get("CM_HARNESS_DIR", "")
LIBDIR = os.environ.get("CM_WASMER_LIBDIR", "")
TEST_NAME = "TestInstanceLifecycleMinimal"

# `TestInstanceLifecycleMinimal` is hardcoded to `bigNumCal`; a different
# method would need a different (or parameterised) Go test, which is out of
# scope for this read-only adapter. Report that honestly instead of pretending.
SUPPORTED_METHODS = ["bigNumCal"]

# Per `go test` iteration: 5 fresh instances execute CallMethod, and 5
# no-reuse instances execute InvokeTime(CallMethod). Hence 10 contract calls
# and 10 fresh instances (+ refills; counted from the trace, not assumed).
FRESH_INSTANCES_PER_RUN = 10
CALLS_PER_RUN = 10
FRESH_CALLS_PER_RUN = 5


def log(*a) -> None:
    print("[lifecycle_harness]", *a, file=sys.stderr)


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


_TS_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?(Z|[+-]\d{2}:\d{2})?$"
)


def ts_ns(s: str) -> int:
    """RFC3339Nano -> integer nanoseconds since epoch (no float loss)."""
    m = _TS_RE.match(s)
    if not m:
        raise ValueError(f"bad timestamp: {s!r}")
    y, mo, d, h, mi, sec = (int(m.group(i)) for i in range(1, 7))
    frac = (m.group(7) or "")[:9].ljust(9, "0")
    offset_s = 0
    tz = m.group(8)
    if tz and tz != "Z":
        sign = 1 if tz[0] == "+" else -1
        offset_s = sign * (int(tz[1:3]) * 3600 + int(tz[4:6]) * 60)
    base = calendar.timegm((y, mo, d, h, mi, sec, 0, 0, 0))
    return (base - offset_s) * 1_000_000_000 + int(frac)


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def go_env() -> dict:
    env = dict(os.environ)
    env["PATH"] = "/usr/local/go/bin:" + env.get("PATH", "/usr/bin:/bin")
    env["CGO_LDFLAGS"] = f"-L{LIBDIR} -Wl,-rpath,{LIBDIR}"
    env["CM_INSTANCE_LIFECYCLE_TRACE"] = "1"
    return env


def go_version(env: dict) -> str:
    try:
        out = subprocess.run(["go", "version"], capture_output=True, text=True,
                             env=env, timeout=30)
        return out.stdout.strip() or "unknown"
    except Exception:
        return "unknown"


def run_test(count: int, timeout_s: int) -> str:
    if not os.path.isdir(HARNESS_DIR):
        log(f"harness dir not found: {HARNESS_DIR}")
        log("Dynamic mode needs an external ChainMaker vm-wasmer v2.4.0 checkout and a "
            "built libwasmer.so; this release does NOT bundle them.")
        log("Set CM_HARNESS_DIR and CM_WASMER_LIBDIR (see README: 动态 harness 配置).")
        sys.exit(2)
    if not LIBDIR or not os.path.isfile(os.path.join(LIBDIR, "libwasmer.so")):
        log("Set CM_WASMER_LIBDIR to the directory containing the matching libwasmer.so.")
        sys.exit(2)
    env = go_env()
    cmd = ["go", "test", "-run", f"{TEST_NAME}$", "-v", "-count", str(count),
           "-timeout", f"{max(120, timeout_s - 30)}s", "."]
    log("cwd:", HARNESS_DIR)
    log("cmd:", " ".join(cmd))
    raw_log = os.environ.get("CM_HARNESS_RAW_LOG")
    try:
        proc = subprocess.run(cmd, cwd=HARNESS_DIR, env=env, capture_output=True,
                              text=True, timeout=timeout_s)
    except subprocess.TimeoutExpired:
        log(f"go test timed out after {timeout_s}s")
        sys.exit(3)
    if raw_log:
        # Preserve the original tool output as evidence (success or failure).
        try:
            os.makedirs(os.path.dirname(raw_log), exist_ok=True)
            with open(raw_log, "w", encoding="utf-8") as f:
                f.write(proc.stdout or "")
        except OSError as exc:
            log(f"warn: could not write raw log {raw_log}: {exc}")
    if proc.returncode != 0:
        log(f"go test exit={proc.returncode}")
        tail = (proc.stdout or "")[-4000:] + (proc.stderr or "")[-2000:]
        log(tail)
        sys.exit(3)
    return proc.stdout


def parse_trace(out: str):
    """Parse raw `go test -v` output.

    Returns a dict with:
        setup_sha, records (each tagged with its `go test -count` run index),
        first_calls, no_reuse, fresh_summaries, deltas
    """
    records = []
    setup_sha = None
    first_calls = []
    no_reuse = []
    fresh_summaries = []
    deltas = []
    run_index = 0
    for raw in out.splitlines():
        if raw.startswith("=== RUN"):
            # Each `-count` iteration prints its own === RUN marker.
            run_index += 1
            continue
        if "SETUP wasm_sha256=" in raw:
            m = re.search(r"SETUP wasm_sha256=([0-9a-f]{64})", raw)
            if m:
                setup_sha = m.group(1)
        elif "FIRST_CALL " in raw:
            d = dict(re.findall(r"(\w+)=(\S+)", raw.split("FIRST_CALL ", 1)[1]))
            first_calls.append(d)
        elif "NO_REUSE " in raw:
            d = dict(re.findall(r"(\w+)=(\S+)", raw.split("NO_REUSE ", 1)[1]))
            no_reuse.append(d)
        elif "FRESH_SUMMARY " in raw:
            body = raw.split("FRESH_SUMMARY ", 1)[1]
            m = re.search(r"samples=(\d+) distinct_hashes=(\d+)", body)
            if m:
                fresh_summaries.append({"samples": int(m.group(1)),
                                        "distinct_hashes": int(m.group(2))})
        elif "LIFECYCLE_DELTA " in raw:
            try:
                d = json.loads(raw.split("LIFECYCLE_DELTA ", 1)[1])
                d["_run"] = max(run_index, 1)
                deltas.append(d)
            except json.JSONDecodeError:
                log("warn: unparsable LIFECYCLE_DELTA line skipped")
        elif raw.startswith("LIFECYCLE "):
            try:
                r = json.loads(raw[len("LIFECYCLE "):])
                r["_run"] = max(run_index, 1)
                records.append(r)
            except json.JSONDecodeError:
                log("warn: unparsable LIFECYCLE line skipped")
    return {
        "setup_sha": setup_sha,
        "records": records,
        "first_calls": first_calls,
        "no_reuse": no_reuse,
        "fresh_summaries": fresh_summaries,
        "deltas": deltas,
        "runs": max(run_index, 1),
    }


def group_by_instance(records):
    by = {}
    for r in records:
        by.setdefault(r.get("instance_id"), []).append(r)
    for k in by:
        by[k].sort(key=lambda r: (r.get("seq", 0), r.get("timestamp", "")))
    return by


def pair(events, start_event: str, end_event: str):
    """Pair start/end events within one instance, in seq order.

    Returns list of dicts: {duration_ns, end_error, run, seq}.
    """
    out = []
    pending = None
    for r in events:
        ev = r.get("event")
        if ev == start_event:
            pending = r
        elif ev == end_event and pending is not None:
            try:
                out.append({
                    "duration_ns": ts_ns(r["timestamp"]) - ts_ns(pending["timestamp"]),
                    "end_error": r.get("error", ""),
                    "run": r.get("_run", 1),
                    "seq": r.get("seq", 0),
                })
            except Exception as exc:
                log(f"warn: {exc}")
            pending = None
    return out


STAGE_PAIRS = {
    "new_instance_instantiate": ("create_begin", "instantiate_done"),
    "wasi_start": ("start_before", "start_return"),
    "new_instance_total": ("create_begin", "start_return"),
    "call_method": ("call_before", "call_return"),
    "guest_business_call": ("business_before", "business_return"),
    "close_deallocate": ("close_begin", "deallocate_done"),
    "close_total": ("close_begin", "close_done"),
}


def collect(by_instance):
    """Collect stage samples in global chronological order (run, seq)."""
    events_by_stage = {name: [] for name in STAGE_PAIRS}
    start_errors = []
    call_errors = []
    for _, evs in by_instance.items():
        for name, (start_ev, end_ev) in STAGE_PAIRS.items():
            for item in pair(evs, start_ev, end_ev):
                events_by_stage[name].append(item)
                if name == "wasi_start":
                    err = item["end_error"]
                    # The VM reports a *normal* _start exit as this string;
                    # anything else is a real error.
                    if err and "ExitCode::0" not in err:
                        start_errors.append(err)
                    elif not err:
                        start_errors.append("start_return_without_wasi_exit")
                elif name == "call_method" and item["end_error"]:
                    call_errors.append(item["end_error"])
    for name in events_by_stage:
        events_by_stage[name].sort(key=lambda d: (d["run"], d["seq"]))
    return events_by_stage, start_errors, call_errors


def apply_warmup(events_by_stage: dict, warmup: int) -> dict:
    """Drop the first `warmup` samples of every stage in every test iteration.

    Warmup is per-iteration because each `-count` iteration is a new process.
    At least one sample per stage/iteration is always kept so that a large
    `--warmup` cannot silently empty the dataset.
    """
    kept = {}
    dropped = {}
    for name, items in events_by_stage.items():
        per_run = {}
        for it in items:
            per_run.setdefault(it["run"], []).append(it)
        keep_items, dropped_n = [], 0
        for run in sorted(per_run):
            seq = per_run[run]
            drop_n = min(max(warmup, 0), max(len(seq) - 1, 0))
            dropped_n += drop_n
            keep_items.extend(seq[drop_n:])
        kept[name] = keep_items
        dropped[name] = dropped_n
    return kept, dropped


def evaluate_correctness(parsed, stages, stages_ns, start_errors, call_errors):
    """Independent result-correctness checks (not just result_code/gas).

    Available evidence in this read-only harness:
      * FIRST_CALL/NO_REUSE lines: result_code, gas_used, parameter_bytes,
        ctx_ptr, instance_id
      * FRESH_SUMMARY: per-iteration fresh-instance memory digests
      * LIFECYCLE_DELTA: before/after memory sizes and changed bytes for
        SetGas / CallMethod / fresh_vs_first phases
    """
    gas_values, result_codes, param_bytes, ctx_ptrs = [], set(), set(), []
    for d in parsed["first_calls"]:
        try:
            gas_values.append(int(d.get("gas_used", "0")))
        except ValueError:
            pass
        result_codes.add(str(d.get("result_code")))
        if str(d.get("parameter_bytes", "")).isdigit():
            param_bytes.add(int(d["parameter_bytes"]))
        if str(d.get("ctx_ptr", "")).isdigit():
            ctx_ptrs.append(int(d["ctx_ptr"]))
    for d in parsed["no_reuse"]:
        try:
            gas_values.append(int(d.get("gas", "0")))
        except ValueError:
            pass

    call_deltas = [d for d in parsed["deltas"] if d.get("phase") == "CallMethod"]
    delta_sizes = {d.get("size_delta_bytes") for d in call_deltas}
    delta_changed = [d.get("changed_overlap_bytes", 0) for d in call_deltas]

    fresh = parsed["fresh_summaries"]
    fresh_ok = bool(fresh) and all(f["samples"] == FRESH_INSTANCES_PER_RUN for f in fresh)

    checks = {
        "result_code_all_zero": result_codes == {"0"},
        "gas_deterministic": len(set(gas_values)) == 1 and bool(gas_values),
        "parameter_bytes_consistent": len(param_bytes) <= 1,
        "no_call_errors": not call_errors,
        "wasi_start_normal": not start_errors,
        "memory_size_unchanged": bool(delta_sizes) and delta_sizes == {0},
        "callmethod_memory_delta_nonzero": bool(delta_changed) and min(delta_changed) > 0,
        "fresh_summary_present": fresh_ok,
        "all_stages_measured": all(len(stages.get(k, [])) > 0
                                   for k in ("new_instance_instantiate", "wasi_start",
                                             "new_instance_total", "call_method",
                                             "guest_business_call")),
        "ctx_ptr_unique_per_call": len(ctx_ptrs) == len(set(ctx_ptrs)),
    }
    # `ctx_ptr` uniqueness is informational only: it is allocation identity,
    # not a result-correctness requirement.
    critical = [k for k in checks if k != "ctx_ptr_unique_per_call"]
    ok = all(checks[k] for k in critical)

    return {
        "ok": bool(ok),
        "checks": checks,
        "critical_checks": critical,
        "result_codes": sorted(result_codes),
        "call_samples": len(parsed["first_calls"]) + len(parsed["no_reuse"]),
        "gas_used_values": sorted(set(gas_values)),
        "parameter_bytes_values": sorted(param_bytes),
        "ctx_ptr_samples": len(ctx_ptrs),
        "callmethod_deltas": len(call_deltas),
        "callmethod_changed_bytes_min": min(delta_changed) if delta_changed else None,
        "callmethod_changed_bytes_max": max(delta_changed) if delta_changed else None,
        "start_errors": start_errors[:5],
        "call_errors": call_errors[:5],
        "fresh_summary": fresh,
        "distinct_fresh_memory_hashes": [f["distinct_hashes"] for f in fresh],
        "fresh_memory_note": "Fresh instances do not share one memory image "
                             "(distinct_hashes > 1 is expected and is NOT a failure).",
        "check": "result_code==0 for every measured call; gas identical across all "
                 "calls; _start exited via WASI ExitCode::0; no CallMethod error; "
                 "guest memory size unchanged with non-zero dirty bytes per call; "
                 "FRESH_SUMMARY present with 10 fresh instances per iteration.",
    }


def main() -> int:
    wasm = os.environ.get("WASM", "")
    method = os.environ.get("METHOD", "") or "bigNumCal"
    trace_mode = os.environ.get("CM_TRACE_MODE", "audit")
    if trace_mode not in ("audit", "timing"):
        trace_mode = "audit"
    try:
        samples = int(os.environ.get("SAMPLES", "30"))
    except ValueError:
        samples = 30
    samples = max(1, min(samples, 200))
    try:
        warmup = int(os.environ.get("WARMUP", "3"))
    except ValueError:
        warmup = 3
    warmup = max(0, min(warmup, 50))
    count = max(1, -(-samples // FRESH_CALLS_PER_RUN))  # ceil

    if not wasm:
        log("WASM env var is required")
        emit({"status": "FAILED", "reason": "WASM env var is required"})
        return 2
    if method not in SUPPORTED_METHODS:
        # The existing test hardcodes bigNumCal; do not pretend otherwise.
        msg = (f"unsupported method {method!r}: the bundled read-only adapter "
               f"drives TestInstanceLifecycleMinimal, which only calls "
               f"{SUPPORTED_METHODS}. Supporting another method requires a "
               f"different Go test (out of scope for this adapter).")
        log(msg)
        emit({
            "status": "UNSUPPORTED",
            "reason": msg,
            "method": method,
            "supported_methods": SUPPORTED_METHODS,
            "harness": f"{TEST_NAME} (instance_lifecycle_test.go)",
        })
        return 2
    requested_sha = sha256_file(wasm)

    log(f"requested wasm: {wasm} sha256={requested_sha}")
    log(f"samples={samples} -> go test -count={count} "
        f"({FRESH_CALLS_PER_RUN} fresh calls + "
        f"{CALLS_PER_RUN - FRESH_CALLS_PER_RUN} reuse calls per run); warmup={warmup}")

    out = run_test(count, timeout_s=1800)
    parsed = parse_trace(out)
    records = parsed["records"]
    first_calls = parsed["first_calls"]
    no_reuse = parsed["no_reuse"]
    log(f"trace lines: {len(records)}; FIRST_CALL={len(first_calls)}; "
        f"NO_REUSE={len(no_reuse)}; runs={parsed['runs']}")

    if not records:
        log("no LIFECYCLE lines parsed")
        emit({"status": "FAILED", "reason": "no LIFECYCLE lines parsed"})
        return 5

    # Independent identity check: never label timings with the wrong wasm.
    setup_sha = parsed["setup_sha"]
    if setup_sha and setup_sha != requested_sha:
        log(f"SHA mismatch: measured testdata sha={setup_sha} requested={requested_sha}")
        emit({"status": "FAILED", "reason": "wasm sha256 mismatch",
              "measured_sha256": setup_sha, "requested_sha256": requested_sha})
        return 4
    if not setup_sha:
        log("SETUP wasm_sha256 line missing; refusing to certify provenance")
        emit({"status": "FAILED", "reason": "SETUP wasm_sha256 missing"})
        return 5

    by_instance = group_by_instance(records)
    raw_events, start_errors, call_errors = collect(by_instance)
    kept_events, dropped = apply_warmup(raw_events, warmup)

    stages_raw = {}
    stages = {}
    for name, items in kept_events.items():
        if items:
            stages_raw[name] = [round(it["duration_ns"] / 1_000_000.0, 4) for it in items]
            stages[name] = stages_raw[name]
    before_warmup = {name: len(items) for name, items in raw_events.items()}

    correctness = evaluate_correctness(parsed, stages, raw_events, start_errors, call_errors)

    contract_name = next((r.get("contract") for r in records if r.get("contract")), None)
    params_bytes = None
    if first_calls and str(first_calls[0].get("parameter_bytes", "")).isdigit():
        params_bytes = int(first_calls[0]["parameter_bytes"])

    calls_observed = len(first_calls) + len(no_reuse)
    instances_observed = len(by_instance)
    sample_accounting = {
        "requested_samples": samples,
        "warmup_requested": warmup,
        "warmup_scope": "first N samples per stage per `go test -count` iteration",
        "go_test_iterations": count,
        "calls_per_iteration": CALLS_PER_RUN,
        "fresh_calls_observed": len(first_calls),
        "reuse_calls_observed": len(no_reuse),
        "calls_observed": calls_observed,
        "instances_observed": instances_observed,
        "instances_per_iteration_observed": round(instances_observed / count, 3),
        "stage_samples_before_warmup": before_warmup,
        "warmup_dropped_per_stage": dropped,
        "stage_samples": {name: len(v) for name, v in stages.items()},
        "note": "requested_samples counts fresh CallMethod samples; every iteration "
                "also runs 5 reuse-path calls, so calls_observed is about twice "
                "requested_samples. Instance count is traced, not assumed.",
    }

    meta = {
        "harness": f"{TEST_NAME} (chainmaker-vm-wasmer v2.4.0 production pool + SimContext.CallMethod)",
        "harness_dir": HARNESS_DIR,
        "harness_source": "instance_lifecycle_test.go :: TestInstanceLifecycleMinimal",
        "vm_module": "chainmaker.org/chainmaker/vm-wasmer/v2 @ v2.4.0",
        "contract": contract_name,
        "input": {
            "method": method,
            "params_bytes": params_bytes,
            "source": "harness fillingBaseParams() (deterministic synthetic input)",
            "note": "input digest is size + deterministic fixture; no user data involved",
        },
        "libwasmer": {
            "path": LIBDIR + "/libwasmer.so",
            "size_bytes": os.path.getsize(LIBDIR + "/libwasmer.so")
            if os.path.exists(LIBDIR + "/libwasmer.so") else None,
            "sha256": sha256_file(LIBDIR + "/libwasmer.so")
            if os.path.exists(LIBDIR + "/libwasmer.so") else None,
        },
        "method": method,
        "mode": "fresh_then_no_reuse",
        "mode_note": "Each iteration runs 5 pool.NewInstance -> CallMethod -> "
                     "CloseInstance calls, then 5 reuse-path InvokeTime calls on "
                     "discarded+refilled instances. The pool *acquire* (T4/T5) "
                     "markers are not emitted, so acquire time is not measured.",
        "wasm_sha256_measured": setup_sha,
        "wasm_sha256_requested": requested_sha,
        "go_version": go_version(go_env()),
        "go_test_count": count,
        "trace_mode": trace_mode,
        "perturbation": {
            "classification": "TRACE_INSTRUMENTED_NOT_BASELINE",
            "enabled": True,
            "description": "instance_lifecycle_trace.go computes SHA-256 over the "
                           "entire linear memory on every marker and prints JSON to "
                           "stdout under a mutex. Timestamps are taken before that "
                           "work, so every measured interval includes at least one "
                           "full-memory SHA-256 plus JSON/stdout cost.",
            "memory_bytes_hashed_per_marker": next(
                (r.get("bytes") for r in records if r.get("bytes")), None),
            "unperturbed_baseline": "UNSUPPORTED: disabling the per-marker memory "
                                    "hash requires modifying the Go trace helper, "
                                    "which is outside the read-only adapter scope.",
        },
        "not_measured": [
            "Host API call counts (no per-import counters in this test build)",
            "Reuse-path acquire timings (T4/T5) for the same WASM",
            "Unperturbed (trace-free) stage timings",
        ],
        "isolation": "single-process go test binary; no devnet, no libwasmer.so changes",
        "raw_log": os.environ.get("CM_HARNESS_RAW_LOG"),
    }

    # Stage-level timeline (real trace order), relative to the first event.
    # Only emitted in audit mode: timing mode keeps the report/summary small.
    timeline = []
    if trace_mode == "audit":
        try:
            t0 = min(ts_ns(r["timestamp"]) for r in records)
            for r in sorted(records, key=lambda r: r.get("seq", 0)):
                timeline.append({
                    "instance_id": r.get("instance_id"),
                    "seq": r.get("seq"),
                    "stage": r.get("stage"),
                    "event": r.get("event"),
                    "t_ms": round((ts_ns(r["timestamp"]) - t0) / 1_000_000.0, 4),
                    "error": r.get("error", ""),
                    "memory_sha256": r.get("sha256"),
                    "pages": r.get("pages"),
                })
        except Exception as exc:
            log(f"warn: timeline build failed: {exc}")

    payload = {
        "stages": stages,
        "stage_samples_raw": stages_raw,
        "meta": meta,
        "correctness": correctness,
        "sample_accounting": sample_accounting,
        "timeline": timeline[:5000],
    }
    emit(payload)
    return 0


if __name__ == "__main__":
    sys.exit(main())
