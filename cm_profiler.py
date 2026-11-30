#!/usr/bin/env python3
"""
CM-WasmScope Profiler POC - Phase 1 (static WASM analysis).

Usage:
    python3 cm_profiler.py analyze --wasm path/to/compute.wasm --output ./report

Design:
    WASM file -> Tool Adapters (WABT; optional Twiggy) -> standardized JSON -> Markdown report.

This tool NEVER modifies the input WASM, the chain node, or the runtime. All
analysis is read-only. Static opcode counts are *static occurrence counts*, not
dynamic execution counts (clearly labeled in outputs).

Tool resolution:
    * Native if the tool is on PATH.
    * On Windows, auto-falls-back to invoking the tool inside WSL
      (default distro Ubuntu-24.04) with the input path translated to /mnt/...
"""

from __future__ import annotations

import argparse
import datetime
import hashlib
import json
import os
import platform
import re
import shlex
import shutil
import subprocess
import sys
import time
from collections import Counter
from typing import Dict, Iterable, List, Optional, Tuple

WSL_DISTRO_DEFAULT = "Ubuntu-24.04"
ON_WINDOWS = platform.system() == "Windows"

# ---------------------------------------------------------------------------
# Tool execution
# ---------------------------------------------------------------------------

def to_wsl_path(p: str) -> str:
    p = os.path.abspath(p)
    drive = p[0].lower()
    rest = p[2:].replace("\\", "/")
    return f"/mnt/{drive}{rest}"


def _find_exe(tool: str) -> Optional[str]:
    exe = shutil.which(tool)
    if exe:
        return exe
    if not ON_WINDOWS:
        candidate = os.path.join(os.path.expanduser("~"), ".cargo", "bin", tool)
        if os.path.isfile(candidate) and os.access(candidate, os.X_OK):
            return candidate
    return None


class ToolError(RuntimeError):
    """Raised when an external tool is missing, times out, or exits non-zero."""


def _build_cmd(tool: str, args: List[str], input_file: Optional[str]) -> List[str]:
    """Build the argv for a tool. Native if found, else WSL fallback on Windows."""
    exe = _find_exe(tool)
    if exe:
        cmd = [exe] + list(args)
        if input_file:
            cmd.append(input_file)
        return cmd
    if ON_WINDOWS:
        wsl_parts = [tool] + list(args)
        if input_file:
            wsl_parts.append(to_wsl_path(input_file))
        inner = " ".join(shlex.quote(p) for p in wsl_parts)
        return ["wsl.exe", "-d", WSL_DISTRO_DEFAULT, "--", "bash", "-lc", inner]
    raise ToolError(f"{tool}: not found on PATH")


def _run(tool: str, args: List[str], input_file: Optional[str] = None,
         timeout: int = 600) -> Tuple[int, str, str]:
    """Run a tool to completion with timeout enforcement.

    Raises ToolError on missing executable or timeout. Returns
    (returncode, stdout, stderr); the CALLER must check returncode.
    """
    cmd = _build_cmd(tool, args, input_file)
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ToolError(f"{tool}: timed out after {timeout}s") from exc
    except FileNotFoundError as exc:
        raise ToolError(f"{tool}: executable not found") from exc
    return proc.returncode, proc.stdout, proc.stderr


def _stream(tool: str, args: List[str], input_file: str, timeout: int = 900) -> Iterable[str]:
    """Yield decoded stdout lines for large outputs (e.g. wasm-objdump -d).

    Raises ToolError if the process exits non-zero (after stdout is drained) or
    exceeds the wall-clock timeout. Streaming keeps memory bounded.
    """
    cmd = _build_cmd(tool, args, input_file)
    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, bufsize=1 << 20)
    except FileNotFoundError as exc:
        raise ToolError(f"{tool}: executable not found") from exc
    assert proc.stdout is not None
    start = time.monotonic()
    completed = False
    try:
        for line in proc.stdout:
            if time.monotonic() - start > timeout:
                proc.kill()
                raise ToolError(f"{tool}: stream timed out after {timeout}s")
            yield line
        completed = True
    finally:
        rc = proc.wait()
        if completed and rc != 0:
            err = ""
            try:
                if proc.stderr is not None:
                    err = proc.stderr.read() or ""
            except Exception:
                pass
            raise ToolError(f"{tool}: exited with code {rc}: {err.strip()[:800]}")


def tool_version(tool: str) -> str:
    try:
        rc, out, _ = _run(tool, ["--version"], timeout=30)
    except ToolError:
        return "unavailable"
    if rc == 0 and out.strip():
        return out.strip().splitlines()[0]
    return "unavailable"


# ---------------------------------------------------------------------------
# Opcode categorization
# ---------------------------------------------------------------------------

CONTROL_OPS = {
    "block", "loop", "if", "else", "end", "br", "br_if", "br_table",
    "return", "unreachable", "nop", "return_call", "return_call_indirect",
}
CALL_OPS = {"call", "call_indirect", "ref.func", "return_call", "return_call_indirect"}
VARIABLE_OPS = {"local.get", "local.set", "local.tee", "global.get", "global.set"}
MEMORY_OTHER = {"memory.size", "memory.grow", "memory.copy", "memory.fill", "memory.init", "data.drop"}
LOAD_STORE_PREFIXES = ("i32.load", "i64.load", "f32.load", "f64.load",
                       "i32.store", "i64.store", "f32.store", "f64.store")
NUMERIC_PREFIXES = ("i32.", "i64.", "f32.", "f64.")
OTHER_SINGLE = {"select", "drop", "ref.null", "ref.is_null", "table.get", "table.set", "table.size", "table.grow"}


def categorize(op: str) -> str:
    if op in VARIABLE_OPS:
        return "variable"
    if op in MEMORY_OTHER or op.startswith(LOAD_STORE_PREFIXES):
        return "memory"
    if op in CALL_OPS:
        return "call"
    if op in CONTROL_OPS:
        return "control"
    if op.startswith(NUMERIC_PREFIXES):
        return "numeric"
    if op in OTHER_SINGLE:
        return "other"
    return "other"


# ---------------------------------------------------------------------------
# Step 1: validate
# ---------------------------------------------------------------------------

def validate(wasm: str) -> Dict:
    version = tool_version("wasm-validate")
    rc, out, err = _run("wasm-validate", [], input_file=wasm)
    return {
        "tool": "wasm-validate",
        "version": version,
        "valid": rc == 0,
        "stdout": out.strip(),
        "stderr": err.strip(),
    }


# ---------------------------------------------------------------------------
# Step 2: module-level opcode distribution (wasm-stats)
# ---------------------------------------------------------------------------

def opcode_distribution(wasm: str) -> Dict:
    version = tool_version("wasm-stats")
    rc, out, err = _run("wasm-stats", [], input_file=wasm)
    if rc != 0:
        raise ToolError(f"wasm-stats exited with code {rc}: {err.strip()[:800]}")

    # wasm-stats emits TWO count sections:
    #   "Opcode counts:"                    <- aggregate per opcode (what we want)
    #   "Opcode counts with immediates:"    <- per immediate (e.g. "local.get 1: N")
    # The second section repeats bare lines for no-immediate opcodes AND, for
    # `if`, prints two distinct bare lines (28143 / 28142); scanning the whole
    # output let the last one overwrite the correct aggregate -> off-by-one.
    # FIX: parse ONLY the "Opcode counts:" section, stop at "with immediates".
    total = 0
    by_opcode: Dict[str, int] = {}
    section = None
    for raw in out.splitlines():
        stripped = raw.strip()
        if stripped.startswith("Total opcodes:"):
            m = re.search(r"(\d+)", stripped)
            if m:
                total = int(m.group(1))
            continue
        if stripped == "Opcode counts:":
            section = "plain"
            continue
        if stripped == "Opcode counts with immediates:":
            section = "with_immediates"
            continue
        if not stripped:
            continue
        if section != "plain":
            continue
        m = re.match(r"^([a-z][a-z0-9_.]*):\s+(\d+)\s*$", stripped)
        if m:
            by_opcode[m.group(1)] = int(m.group(2))

    if total == 0 or not by_opcode:
        raise ToolError("wasm-stats produced no opcode counts (unexpected output format)")

    by_category: Dict[str, int] = {}
    for op, c in by_opcode.items():
        cat = categorize(op)
        by_category[cat] = by_category.get(cat, 0) + c
    parsed_total = sum(by_opcode.values())
    top = sorted(by_opcode.items(), key=lambda kv: kv[1], reverse=True)[:25]
    return {
        "tool": "wasm-stats",
        "version": version,
        "note": "Static occurrence counts in the module binary, NOT dynamic execution counts.",
        "total_opcodes_reported": total,
        "total_opcodes_parsed": parsed_total,
        "distinct_opcodes": len(by_opcode),
        "by_category": by_category,
        "by_category_pct": {k: round(100.0 * v / parsed_total, 3) for k, v in by_category.items()} if parsed_total else {},
        "top_opcodes": [{"opcode": k, "count": v, "category": categorize(k),
                         "pct": round(100.0 * v / parsed_total, 3)} for k, v in top],
        "by_opcode": by_opcode,
    }


# ---------------------------------------------------------------------------
# Step 3: function inventory + section info (wasm-objdump -x)
# ---------------------------------------------------------------------------

RE_SECTION = re.compile(r"^(Type|Import|Function|Table|Memory|Global|Export|Elem|Code|Data|Custom)\[")
RE_IMPORT = re.compile(r"^ - func\[(\d+)\] sig=(\d+) <([^>]*)> <- (\S+)$")
RE_DEFINED = re.compile(r"^ - func\[(\d+)\] sig=(\d+) <([^>]*)>$")
RE_EXPORT_FUNC = re.compile(r'^ - func\[(\d+)\] <([^>]*)> -> "([^"]*)"$')
RE_EXPORT_MEM = re.compile(r'^ - memory\[(\d+)\] -> "([^"]*)"$')
RE_CODE_SIZE = re.compile(r"^ - func\[(\d+)\] size=(\d+) <([^>]*)>$")
# Init expressions (Global/Data/Elem offset) rendered as: "... - init i32=NNNN".
# Restrict to lines that begin with " - segment["/" - global[" so ASCII data
# dumps in the Data section cannot accidentally match.
RE_INIT_EXPR = re.compile(r"^\s*-\s+(?:segment|global)\[\d+\].*?-\s+init\s+(i32|i64|f32|f64)=")
# Element entries rendered as: " - elem[4096] = ref.func:19 <name>"
RE_ELEM_REFFUNC = re.compile(r"^\s*-\s+elem\[\d+\]\s*=\s*ref\.func:")
RE_SECTION_SIZE_LINE = re.compile(
    r"^\s*(Custom|Type|Import|Function|Table|Memory|Global|Export|Elem|Code|Data|Start|Tag)\s+"
    r"start=0x[0-9a-f]+ end=0x[0-9a-f]+ \(size=0x([0-9a-f]+)\)(?: count: (\d+))?(?: \"([^\"]*)\")?"
)


def parse_objdump_x(wasm: str) -> Dict:
    imports: List[Dict] = []
    defined: Dict[int, Dict] = {}
    exports: List[Dict] = []
    code_sizes: Dict[int, int] = {}
    sections: List[Dict] = []
    init_expr_types: Counter = Counter()
    elem_ref_funcs = 0

    section = None
    rc, out, err = _run("wasm-objdump", ["-x"], input_file=wasm, timeout=600)
    if rc != 0:
        raise ToolError(f"wasm-objdump -x exited with code {rc}: {err.strip()[:800]}")
    for line in out.splitlines():
        ms = RE_SECTION.match(line)
        if ms:
            section = ms.group(1)
            continue
        # Structural init-expression accounting (independent of wasm-stats).
        mi = RE_INIT_EXPR.match(line)
        if mi:
            init_expr_types[mi.group(1)] += 1
        if RE_ELEM_REFFUNC.match(line):
            elem_ref_funcs += 1
        if section == "Import":
            m = RE_IMPORT.match(line)
            if m:
                imports.append({"index": int(m.group(1)), "sig": int(m.group(2)),
                                "name": m.group(3), "module_field": m.group(4)})
                continue
        if section == "Function":
            m = RE_DEFINED.match(line)
            if m:
                idx = int(m.group(1))
                defined[idx] = {"index": idx, "sig": int(m.group(2)), "name": m.group(3)}
                continue
        if section == "Export":
            m = RE_EXPORT_FUNC.match(line)
            if m:
                exports.append({"kind": "func", "index": int(m.group(1)),
                                "internal_name": m.group(2), "export_name": m.group(3)})
                continue
            m = RE_EXPORT_MEM.match(line)
            if m:
                exports.append({"kind": "memory", "index": int(m.group(1)),
                                "export_name": m.group(2)})
                continue
        if section == "Code":
            m = RE_CODE_SIZE.match(line)
            if m:
                code_sizes[int(m.group(1))] = int(m.group(2))
                continue
    return {"imports": imports, "defined": defined, "exports": exports,
            "code_sizes": code_sizes, "sections": sections,
            "init_expr_types": dict(init_expr_types), "elem_ref_funcs": elem_ref_funcs}


def parse_sections_h(wasm: str) -> List[Dict]:
    rc, out, err = _run("wasm-objdump", ["-h"], input_file=wasm, timeout=120)
    if rc != 0:
        raise ToolError(f"wasm-objdump -h exited with code {rc}: {err.strip()[:800]}")
    sections: List[Dict] = []
    for line in out.splitlines():
        m = RE_SECTION_SIZE_LINE.match(line)
        if m:
            name = m.group(1)
            size = int(m.group(2), 16)
            count = int(m.group(3)) if m.group(3) else None
            custom = m.group(4)
            sections.append({"name": name, "size_bytes": size, "count": count,
                             "custom_name": custom})
    return sections


# ---------------------------------------------------------------------------
# Step 4: per-function opcode counts (stream wasm-objdump -d)
# ---------------------------------------------------------------------------

RE_FUNC_HEADER = re.compile(r"^[0-9a-f]+ func\[(\d+)\] <([^>]*)>:$")


def parse_per_function_opcodes(wasm: str) -> Tuple[Dict[int, Dict], int, int, Dict[str, int]]:
    """Return (func_index -> {...}, parsed_total, skipped_empty, global_opcode_counts)."""
    funcs: Dict[int, Dict] = {}
    cur: Optional[int] = None
    cur_counts: Dict[str, int] = {}
    parsed_total = 0
    skipped_empty = 0
    global_counts: Counter = Counter()

    def finalize():
        nonlocal cur, cur_counts
        if cur is not None:
            tot = sum(cur_counts.values())
            by_cat: Dict[str, int] = {}
            top_op, top_c = None, 0
            for op, c in cur_counts.items():
                by_cat[categorize(op)] = by_cat.get(categorize(op), 0) + c
                if c > top_c:
                    top_op, top_c = op, c
            funcs[cur] = {"total": tot, "by_category": by_cat,
                          "top_opcode": top_op, "top_opcode_count": top_c}
        cur = None
        cur_counts = {}

    for line in _stream("wasm-objdump", ["-d"], wasm):
        line = line.rstrip("\n")
        mh = RE_FUNC_HEADER.match(line.strip())
        if mh:
            finalize()
            cur = int(mh.group(1))
            continue
        if cur is None:
            continue
        if "|" not in line:
            continue
        left, _, right = line.partition("|")
        mnem = right.strip()
        if not mnem:
            # Lines with an empty mnemonic are not instructions: they are
            # continuation lines of multi-byte immediates (e.g. br_table
            # label tables) rendered as raw hex. Correctly skipped.
            skipped_empty += 1
            continue
        mnem = mnem.split()[0]
        if mnem.startswith("local["):  # local declarations, not instructions
            continue
        cur_counts[mnem] = cur_counts.get(mnem, 0) + 1
        global_counts[mnem] += 1
        parsed_total += 1
    finalize()
    return funcs, parsed_total, skipped_empty, dict(global_counts)


# ---------------------------------------------------------------------------
# Step 4b: INDEPENDENT reconciliation (three independent WABT-derived sources)
# ---------------------------------------------------------------------------

def reconcile(dist: Dict, code_total_stream: int, d_op: Dict[str, int],
              init_expr_types: Dict[str, int], elem_ref_funcs: int) -> Dict:
    """Cross-tool, per-opcode verification.

    Independent sources:
      - wasm-stats "Opcode counts:"  -> plain[op]  (all sections)
      - wasm-objdump -d             -> d_op[op]     (Code section only)
      - wasm-objdump -x structure   -> init expressions + elem ref.func entries

    Model verified empirically on the Go-WASM contract: each init expression is
    `<type>.const` + `end` (2 opcodes), and each elem entry is `ref.func` + `end`
    (2 opcodes). For EVERY opcode we require:

        d_op[op] + structural_noncode[op] == plain[op]

    This is NOT a difference-back-solve (the old code computed
    non_code = reported - code and then asserted it added back). All three
    operands come from distinct command outputs, so any parse error or tool
    disagreement makes the check FAIL.
    """
    plain = dist.get("by_opcode", {})
    structural: Counter = Counter()
    for t, n in init_expr_types.items():
        structural[f"{t}.const"] += n
        structural["end"] += n
    if elem_ref_funcs:
        structural["ref.func"] += elem_ref_funcs
        structural["end"] += elem_ref_funcs

    reported = dist.get("total_opcodes_reported", 0)
    sum_plain = sum(plain.values())
    sum_structural = sum(structural.values())

    mismatches = []
    for op in sorted(set(plain) | set(d_op) | set(structural)):
        lhs = d_op.get(op, 0) + structural.get(op, 0)
        rhs = plain.get(op, 0)
        if lhs != rhs:
            mismatches.append({
                "opcode": op,
                "code_from_disassembly": d_op.get(op, 0),
                "init_exprs_structural": structural.get(op, 0),
                "sum_code_plus_init": lhs,
                "wasm_stats_plain": rhs,
                "delta": lhs - rhs,
            })

    checks = {
        # wasm-stats internal consistency: our parse of its own section must
        # reproduce its stated total. (Caught the historical `if` off-by-one.)
        "wasm_stats_sum_equals_reported": sum_plain == reported,
        # our -d streaming total must equal the sum of the same opcodes.
        "disassembly_total_equals_streamed": code_total_stream == sum(d_op.values()),
        # cross-tool: code + structurally-derived init opcodes == wasm-stats.
        "per_opcode_code_plus_init_equals_wasm_stats": len(mismatches) == 0,
    }
    return {
        "method": "Per-opcode cross-tool check (wasm-stats vs wasm-objdump -d vs "
                  "wasm-objdump -x structure). Independent of any difference-back-solve.",
        "checks": checks,
        "reconciliation_ok": all(checks.values()),
        "totals": {
            "wasm_stats_reported": reported,
            "wasm_stats_plain_sum": sum_plain,
            "code_from_disassembly": sum(d_op.values()),
            "init_exprs_structural": sum_structural,
            "code_plus_init": sum(d_op.values()) + sum_structural,
        },
        "init_expr_types": init_expr_types,
        "elem_ref_funcs": elem_ref_funcs,
        "mismatch_count": len(mismatches),
        "mismatches": mismatches[:50],
    }


# ---------------------------------------------------------------------------
# Step 5: size analysis (sections + per-func sizes; optional twiggy)
# ---------------------------------------------------------------------------

RUNTIME_PREFIXES = ("runtime.", "internal/", "internal_", "syscall.", "sync.", "time.",
                    "math/bits", "math.", "reflect.", "sort.", "strconv.", "unicode.",
                    "encoding.", "crypto.", "fmt.", "os.", "errors.", "bytes.",
                    "strings.", "bufio.", "io.", "context.", "path.", "regexp.")
# Contract entry points (exported) are considered user/contract code.


def classify_go_code(name: str) -> str:
    if name.startswith(RUNTIME_PREFIXES):
        return "go_runtime_stdlib"
    if name.startswith("runtime."):
        return "go_runtime"
    return "contract_user"


def size_analysis(wasm: str, x: Dict, sections: List[Dict]) -> Dict:
    file_size = os.path.getsize(wasm)
    code_sizes = x["code_sizes"]
    defined = x["defined"]
    exports = x["exports"]
    exported_idx = {e["index"] for e in exports if e["kind"] == "func"}

    per_func = []
    runtime_bytes = 0
    contract_bytes = 0
    for idx, sz in code_sizes.items():
        info = defined.get(idx, {})
        name = info.get("name", f"func{idx}")
        kind = classify_go_code(name)
        if kind == "go_runtime_stdlib":
            runtime_bytes += sz
        else:
            contract_bytes += sz
        per_func.append({"index": idx, "name": name, "body_size_bytes": sz,
                         "kind": kind, "exported": idx in exported_idx})
    per_func_sorted = sorted(per_func, key=lambda f: f["body_size_bytes"], reverse=True)
    code_total = sum(code_sizes.values())

    result = {
        "file_size_bytes": file_size,
        "sections": sections,
        "code_section_total_bytes": code_total,
        "code_section_pct_of_file": round(100.0 * code_total / file_size, 3) if file_size else 0,
        "function_count": len(per_func),
        "go_runtime_stdlib_bytes": runtime_bytes,
        "go_runtime_stdlib_pct_of_code": round(100.0 * runtime_bytes / code_total, 3) if code_total else 0,
        "contract_user_bytes": contract_bytes,
        "contract_user_pct_of_code": round(100.0 * contract_bytes / code_total, 3) if code_total else 0,
        "classification_note": "Heuristic by function-name prefix; ESTIMATE, not a precise measurement.",
        "largest_functions": per_func_sorted[:30],
        "twiggy": None,
    }
    # optional twiggy
    tw = _twiggy_analyze(wasm)
    if tw is not None:
        result["twiggy"] = tw
    return result


def _twiggy_analyze(wasm: str) -> Optional[Dict]:
    # Do not gate on shutil.which: on Windows the tool may only exist inside
    # WSL, and _run() transparently routes there. Probe it the same way we run it.
    version = tool_version("twiggy")
    if version == "unavailable":
        return {"status": "UNSUPPORTED", "tool": "twiggy",
                "reason": "twiggy not available on PATH (native or WSL)"}
    out: Dict = {"tool": "twiggy", "version": version}
    subs = {"top": ["top", "-n", "30"], "monos": ["monos"],
            "dominators": ["dominators", "-r", "30"], "garbage": ["garbage"]}
    ok, failed = 0, 0
    for sub, args in subs.items():
        try:
            rc, o, e = _run("twiggy", args, input_file=wasm, timeout=600)
        except ToolError as exc:
            out[sub + "_error"] = {"status": "FAILED", "error": str(exc)}
            failed += 1
            continue
        if rc == 0:
            out[sub] = o
            ok += 1
        else:
            # Optional tool failed: mark FAILED, never emit fabricated output.
            out[sub + "_error"] = {"status": "FAILED", "exit": rc,
                                   "stderr": e.strip()[:800]}
            failed += 1
    out["status"] = "SUPPORTED" if failed == 0 else ("PARTIAL" if ok else "FAILED")
    out["subcommands_ok"] = ok
    out["subcommands_failed"] = failed
    return out


# ---------------------------------------------------------------------------
# Report assembly
# ---------------------------------------------------------------------------

def sha256_file(p: str) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_function_inventory(x: Dict, per_func: Dict[int, Dict]) -> Dict:
    imports = x["imports"]
    exports = x["exports"]
    defined = x["defined"]
    code_sizes = x["code_sizes"]
    exported_idx = {e["index"]: e["export_name"] for e in exports if e["kind"] == "func"}
    funcs = []
    for idx in sorted(defined.keys()):
        info = defined[idx]
        pf = per_func.get(idx, {"total": 0, "by_category": {}, "top_opcode": None, "top_opcode_count": 0})
        funcs.append({
            "index": idx,
            "name": info["name"],
            "sig": info["sig"],
            "kind": "defined",
            "exported_as": exported_idx.get(idx),
            "body_size_bytes": code_sizes.get(idx, 0),
            "static_instruction_count": pf["total"],
            "category_breakdown": pf["by_category"],
            "top_opcode": pf["top_opcode"],
            "top_opcode_count": pf["top_opcode_count"],
        })
    by_size = sorted(funcs, key=lambda f: f["body_size_bytes"], reverse=True)[:20]
    by_instr = sorted(funcs, key=lambda f: f["static_instruction_count"], reverse=True)[:20]
    return {
        "counts": {
            "imports": len(imports),
            "defined_functions": len(defined),
            "exports": len(exports),
            "exports_func": sum(1 for e in exports if e["kind"] == "func"),
        },
        "imports": imports,
        "exports": exports,
        "functions": funcs,
        "largest_by_body_size": by_size,
        "largest_by_static_instruction_count": by_instr,
    }


def write_summary(path: str, wasm: str, val: Dict, dist: Dict, inv: Dict, size: Dict,
                  rec: Dict, skipped_continuation: int) -> None:
    lines = []
    lines.append(f"# CM-WasmScope Static Analysis Report")
    lines.append("")
    lines.append(f"- Generated: {datetime.datetime.now().isoformat(timespec='seconds')}")
    lines.append(f"- Input: `{wasm}`")
    lines.append(f"- SHA256: `{sha256_file(wasm)}`")
    lines.append(f"- File size: {os.path.getsize(wasm):,} bytes")
    lines.append("")
    lines.append("## 1. Validation")
    lines.append(f"- wasm-validate {val['version']}: **{'PASS' if val['valid'] else 'FAIL'}**")
    if val.get("stderr"):
        lines.append(f"  - stderr: `{val['stderr']}`")
    lines.append("")
    lines.append("## 2. Opcode distribution (module-level, STATIC counts)")
    lines.append(f"- Total opcodes (wasm-stats, all sections): {dist.get('total_opcodes_reported'):,}")
    lines.append(f"- Distinct opcodes: {dist.get('distinct_opcodes')}")
    tot = rec.get("totals", {})
    lines.append("")
    lines.append("### Reconciliation (independent, per-opcode cross-tool check)")
    lines.append(f"- wasm-stats plain sum: {tot.get('wasm_stats_plain_sum'):,} "
                 f"(reported {tot.get('wasm_stats_reported'):,})")
    lines.append(f"- wasm-objdump -d code opcodes: {tot.get('code_from_disassembly'):,}")
    lines.append(f"- init-expression opcodes (structural, from -x): {tot.get('init_exprs_structural'):,}")
    lines.append(f"- code + init = {tot.get('code_plus_init'):,}")
    lines.append(f"- **reconciliation_ok = {rec.get('reconciliation_ok')}** "
                 f"(mismatched opcodes: {rec.get('mismatch_count')})")
    for name, res in rec.get("checks", {}).items():
        lines.append(f"  - `{name}`: {'PASS' if res else 'FAIL'}")
    if rec.get("mismatch_count"):
        lines.append("")
        lines.append("| Opcode | code(-d) | init(struct) | sum | wasm-stats | delta |")
        lines.append("|---|---:|---:|---:|---:|---:|")
        for mm in rec.get("mismatches", [])[:20]:
            lines.append(f"| {mm['opcode']} | {mm['code_from_disassembly']:,} | "
                         f"{mm['init_exprs_structural']:,} | {mm['sum_code_plus_init']:,} | "
                         f"{mm['wasm_stats_plain']:,} | {mm['delta']:+,} |")
    lines.append(f"- Note: {skipped_continuation:,} raw-hex continuation lines (e.g. br_table label tables) "
                 "in the disassembly are correctly excluded from instruction counts.")
    lines.append("")
    lines.append("> wasm-stats counts every opcode byte across **all** sections (Code + Data offset "
                 "expressions + Elem/Global init expressions). wasm-objdump -d only disassembles the "
                 "**Code section**. The per-function figures below are therefore Code-section-only.")
    lines.append("")
    lines.append("### By category")
    lines.append("| Category | Count | % |")
    lines.append("|---|---:|---:|")
    for cat, cnt in sorted(dist.get("by_category", {}).items(), key=lambda kv: kv[1], reverse=True):
        pct = dist.get("by_category_pct", {}).get(cat, 0)
        lines.append(f"| {cat} | {cnt:,} | {pct}% |")
    lines.append("")
    lines.append("### Top 15 opcodes")
    lines.append("| Opcode | Count | Category | % |")
    lines.append("|---|---:|---|---:|")
    for row in dist.get("top_opcodes", [])[:15]:
        lines.append(f"| {row['opcode']} | {row['count']:,} | {row['category']} | {row['pct']}% |")
    lines.append("")
    lines.append("> **Important**: these are *static* occurrence counts in the binary, "
                 "NOT dynamic execution counts. They do not reflect runtime hotness.")
    lines.append("")
    lines.append("## 3. Function inventory")
    c = inv["counts"]
    lines.append(f"- Imports: {c['imports']} | Defined functions: {c['defined_functions']} | "
                 f"Exports: {c['exports']} ({c['exports_func']} func)")
    lines.append("")
    lines.append("### Exports (contract entry points)")
    lines.append("| Export name | Kind | Internal func | Internal name |")
    lines.append("|---|---|---:|---|")
    for e in inv["exports"]:
        if e["kind"] == "func":
            lines.append(f"| {e['export_name']} | func | {e['index']} | {e['internal_name']} |")
        else:
            lines.append(f"| {e['export_name']} | {e['kind']} | {e.get('index','')} | - |")
    lines.append("")
    lines.append("### Top 10 functions by static instruction count")
    lines.append("| # | Index | Name | Instrs | Body bytes | Exported |")
    lines.append("|---:|---:|---|---:|---:|---|")
    for i, f in enumerate(inv["largest_by_static_instruction_count"][:10], 1):
        lines.append(f"| {i} | {f['index']} | `{f['name']}` | {f['static_instruction_count']:,} | "
                     f"{f['body_size_bytes']:,} | {f['exported_as'] or ''} |")
    lines.append("")
    lines.append("## 4. Code size analysis")
    lines.append(f"- Code section: {size['code_section_total_bytes']:,} bytes "
                 f"({size['code_section_pct_of_file']}% of file)")
    lines.append(f"- Go runtime/stdlib (by name prefix, ESTIMATE): {size['go_runtime_stdlib_bytes']:,} bytes "
                 f"({size['go_runtime_stdlib_pct_of_code']}% of code)")
    lines.append(f"- Contract/user code (ESTIMATE): {size['contract_user_bytes']:,} bytes "
                 f"({size['contract_user_pct_of_code']}% of code)")
    lines.append("")
    lines.append("### Section sizes")
    lines.append("| Section | Size (bytes) | Count | Custom name |")
    lines.append("|---|---:|---:|---|")
    for s in size["sections"]:
        lines.append(f"| {s['name']} | {s['size_bytes']:,} | {s.get('count') or ''} | {s.get('custom_name') or ''} |")
    lines.append("")
    lines.append("### Top 10 functions by body size")
    lines.append("| # | Index | Name | Body bytes | Kind | Exported |")
    lines.append("|---:|---:|---|---:|---|---|")
    for i, f in enumerate(size["largest_functions"][:10], 1):
        lines.append(f"| {i} | {f['index']} | `{f['name']}` | {f['body_size_bytes']:,} | "
                     f"{f['kind']} | {f['exported']} |")
    lines.append("")
    tw = size.get("twiggy") or {}
    status = tw.get("status", "UNKNOWN")
    lines.append(f"### Twiggy: {status}"
                 + (f" (version {tw.get('version')})" if tw.get("version") else ""))
    if status == "UNSUPPORTED":
        lines.append(f"- reason: {tw.get('reason')}")
    else:
        for k in ("top", "monos", "dominators", "garbage"):
            if k in tw:
                lines.append(f"#### twiggy {k}")
                lines.append("```text")
                lines.append(tw[k][:3000])
                lines.append("```")
            elif (k + "_error") in tw:
                err = tw[k + "_error"]
                lines.append(f"#### twiggy {k}: FAILED — {err.get('stderr') or err.get('error')}")
    lines.append("")
    lines.append("## 5. Provenance / reproducibility")
    lines.append("- Tool versions recorded in each JSON artifact.")
    lines.append("- All commands read-only; input WASM not modified.")
    lines.append("- Per-function opcode counts derived by parsing `wasm-objdump -d` "
                 "(WABT disassembly text), not by reimplementing a WASM parser.")
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def cmd_analyze(args: argparse.Namespace) -> int:
    wasm = os.path.abspath(args.wasm)
    if not os.path.isfile(wasm):
        print(f"ERROR: wasm file not found: {wasm}", file=sys.stderr)
        return 2
    outdir = os.path.abspath(args.output)
    os.makedirs(outdir, exist_ok=True)
    rawdir = os.path.join(outdir, "raw")
    os.makedirs(rawdir, exist_ok=True)

    print(f"[cm_profiler] input : {wasm}")
    print(f"[cm_profiler] output: {outdir}")
    print(f"[cm_profiler] mode  : {args.mode}"
          + (f" method={args.method}" if args.method else ""))

    # 1. validate (required). A missing tool or failure here is fatal.
    print("[cm_profiler] 1/5 validating ...")
    try:
        val = validate(wasm)
    except ToolError as exc:
        _write_failure(outdir, wasm, ["wasm-validate"], str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3
    print(f"    wasm-validate {val['version']} -> {'PASS' if val['valid'] else 'FAIL'}")
    if not val["valid"]:
        # Invalid WASM: MUST NOT continue into opcode/size analysis.
        _write_invalid_report(outdir, wasm, val)
        print("ERROR: WASM failed validation; aborting before further analysis.",
              file=sys.stderr)
        return 1

    # 2-5. static analysis. Any tool failure aborts with a real FAILED report.
    try:
        print("[cm_profiler] 2/5 opcode distribution (wasm-stats) ...")
        dist = opcode_distribution(wasm)
        print(f"    total opcodes: {dist.get('total_opcodes_reported'):,} "
              f"({dist.get('distinct_opcodes')} distinct)")

        print("[cm_profiler] 3/5 module structure (wasm-objdump -x/-h) ...")
        x = parse_objdump_x(wasm)
        sections = parse_sections_h(wasm)
        print(f"    imports={len(x['imports'])} defined={len(x['defined'])} "
              f"exports={len(x['exports'])} code_funcs={len(x['code_sizes'])}")

        print("[cm_profiler] 4/5 per-function opcode counts (wasm-objdump -d, streaming) ...")
        per_func, code_total, skipped_continuation, d_op = parse_per_function_opcodes(wasm)

        print("[cm_profiler] 5/5 size analysis ...")
        size = size_analysis(wasm, x, sections)
    except ToolError as exc:
        _write_failure(outdir, wasm, ["static-analysis"], str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        return 3

    # Independent reconciliation (per-opcode cross-tool).
    rec = reconcile(dist, code_total, d_op, x.get("init_expr_types", {}),
                    x.get("elem_ref_funcs", 0))
    print(f"    code-section opcodes: {code_total:,} across {len(per_func)} funcs; "
          f"init-expr(structural): {rec['totals']['init_exprs_structural']:,}; "
          f"reconciliation_ok={rec['reconciliation_ok']} "
          f"(mismatches={rec['mismatch_count']})")

    inv = build_function_inventory(x, per_func)

    meta = {
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "input_wasm": wasm,
        "input_sha256": sha256_file(wasm),
        "input_size_bytes": os.path.getsize(wasm),
        "tool_versions": {
            "wasm-validate": val["version"],
            "wasm-stats": dist.get("version"),
            "wasm-objdump": tool_version("wasm-objdump"),
            "twiggy": (size.get("twiggy") or {}).get("version"),
        },
        "platform": {"system": platform.system(), "python": sys.version.split()[0]},
        "note": "Static analysis only. Opcode counts are static occurrences, not dynamic execution counts.",
    }
    dist["code_section_opcodes"] = code_total
    dist["non_code_init_expression_opcodes"] = rec["totals"]["init_exprs_structural"]
    dist["reconciliation"] = rec
    dist["reconciliation_ok"] = rec["reconciliation_ok"]
    dist["_meta"] = meta
    inv["_meta"] = meta
    size["_meta"] = meta

    with open(os.path.join(outdir, "opcode_distribution.json"), "w", encoding="utf-8") as f:
        json.dump(dist, f, indent=2, ensure_ascii=False)
    with open(os.path.join(outdir, "function_inventory.json"), "w", encoding="utf-8") as f:
        json.dump(inv, f, indent=2, ensure_ascii=False)
    with open(os.path.join(outdir, "wasm_size_report.json"), "w", encoding="utf-8") as f:
        json.dump(size, f, indent=2, ensure_ascii=False)
    write_summary(os.path.join(outdir, "summary.md"), wasm, val, dist, inv, size,
                  rec, skipped_continuation)

    # raw evidence (best-effort; failures don't invalidate results)
    try:
        rc, out, _ = _run("wasm-stats", [], input_file=wasm)
        if rc == 0:
            with open(os.path.join(rawdir, "wasm-stats.txt"), "w", encoding="utf-8") as f:
                f.write(out)
        rc, out, _ = _run("wasm-objdump", ["-h"], input_file=wasm)
        if rc == 0:
            with open(os.path.join(rawdir, "wasm-objdump-h.txt"), "w", encoding="utf-8") as f:
                f.write(out)
    except ToolError:
        pass

    # Dynamic profile (Task 3/5): honest status; never fabricates timing.
    dyn = run_dynamic_profile(wasm, args.method, args.mode,
                              getattr(args, "harness_cmd", None),
                              getattr(args, "samples", 30),
                              getattr(args, "warmup", 3),
                              raw_log=os.path.join(rawdir, "lifecycle_go_test.log"),
                              trace_mode=getattr(args, "trace_mode", "audit"))
    bench = parse_go_bench(getattr(args, "native_bench_log", None))
    profile = build_profile(wasm, meta, rec, size, inv, dist, args.method, args.mode,
                            dyn, bench)
    with open(os.path.join(outdir, "profile.json"), "w", encoding="utf-8") as f:
        json.dump(profile, f, indent=2, ensure_ascii=False)
    timeline_written = False
    if (dyn.get("status") == "MEASURED" and dyn.get("timeline")
            and getattr(args, "trace_mode", "audit") == "audit"):
        timeline = {
            "schema": "cm-profiler/timeline-v1",
            "_source": "MEASURED",
            "_perturbation": "TRACE_INSTRUMENTED_NOT_BASELINE",
            "method": dyn.get("method"),
            "wasm_sha256": meta["input_sha256"],
            "note": "Stage-level events emitted by the lifecycle harness, ordered by trace seq; "
                    "t_ms is relative to the first event of this run. Every marker "
                    "also hashes the full linear memory, so these are instrumented, "
                    "not unperturbed, timestamps.",
            "events": dyn["timeline"],
        }
        with open(os.path.join(outdir, "timeline.json"), "w", encoding="utf-8") as f:
            json.dump(timeline, f, indent=2, ensure_ascii=False)
        timeline_written = True
    append_dynamic_summary(os.path.join(outdir, "summary.md"), dyn, bench)

    print("[cm_profiler] done. artifacts:")
    names = ["summary.md", "opcode_distribution.json", "function_inventory.json",
             "wasm_size_report.json", "profile.json"]
    if timeline_written:
        names.append("timeline.json")
    for n in names:
        print(f"    {os.path.join(outdir, n)}")
    dyn_status = dyn.get("status")
    if dyn_status == "MEASURED":
        acc = dyn.get("sample_accounting") or {}
        print(f"    [dynamic] {dyn.get('method')} measured: "
              f"requested={dyn.get('requested_samples')} "
              f"calls={acc.get('calls_observed')} "
              f"instances={acc.get('instances_observed')} "
              f"(trace_mode={dyn.get('trace_mode')})")
        return 0
    if dyn_status == "SKIPPED":
        print(f"    [dynamic] SKIPPED: {dyn.get('reason', '')}")
        return 0

    # Dynamic analysis was requested but did not produce valid measurements.
    # Reports are still complete on disk, but the CLI MUST fail.
    print(f"    [dynamic] {dyn_status}: {dyn.get('reason', '')}", file=sys.stderr)
    if dyn_status == "UNSUPPORTED":
        supported = dyn.get("supported_methods") or []
        if supported:
            print(f"    supported methods: {', '.join(supported)}", file=sys.stderr)
        return 6
    if dyn_status == "FAILED" and (dyn.get("correctness") or {}).get("ok") is False:
        print("    measured data retained in profile.json; correctness failed.",
              file=sys.stderr)
        return 7
    return 5


# ---------------------------------------------------------------------------
# Failure / invalid reports (never fabricate success)
# ---------------------------------------------------------------------------

def _write_failure(outdir: str, wasm: str, stage: List[str], error: str) -> None:
    payload = {
        "status": "FAILED",
        "stage": stage,
        "error": error,
        "input_wasm": wasm,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "note": "Analysis aborted; no fabricated results are produced on tool failure.",
    }
    with open(os.path.join(outdir, "profile.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    with open(os.path.join(outdir, "summary.md"), "w", encoding="utf-8") as f:
        f.write("# CM-WasmScope Analysis Report — FAILED\n\n")
        f.write(f"- Input: `{wasm}`\n- Stage: {stage}\n- Error: `{error}`\n\n")
        f.write("Analysis was aborted. No fabricated data is reported.\n")


def _write_invalid_report(outdir: str, wasm: str, val: Dict) -> None:
    payload = {
        "status": "INVALID_WASM",
        "input_wasm": wasm,
        "wasm_validate_version": val.get("version"),
        "stderr": val.get("stderr"),
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "note": "wasm-validate failed; no static analysis was performed.",
    }
    with open(os.path.join(outdir, "profile.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)
    with open(os.path.join(outdir, "summary.md"), "w", encoding="utf-8") as f:
        f.write("# CM-WasmScope Analysis Report — INVALID WASM\n\n")
        f.write(f"- Input: `{wasm}`\n")
        f.write(f"- wasm-validate {val.get('version')}: **FAIL**\n")
        if val.get("stderr"):
            f.write(f"- stderr: `{val['stderr']}`\n")
        f.write("\nAnalysis aborted after validation failure. No opcode/size results produced.\n")


# ---------------------------------------------------------------------------
# Dynamic profile adapter (Task 3/5) — lightweight, never fabricates
# ---------------------------------------------------------------------------

def _pct(sorted_vals: List[float], p: float) -> Optional[float]:
    if not sorted_vals:
        return None
    idx = int(round((len(sorted_vals) - 1) * p))
    return sorted_vals[min(max(idx, 0), len(sorted_vals) - 1)]


def sha256_reference_ms(size_bytes: int = 8 << 20, iters: int = 10) -> Optional[float]:
    """Measure this host's SHA-256 throughput for one 8 MiB buffer.

    The Go trace helper hashes the full linear memory on every marker; this
    gives an independently measured *order of magnitude* for that cost on the
    analysis host. It is a reference only: it is never subtracted from, or
    added to, any measured stage duration.
    """
    try:
        buf = b"\x00" * size_bytes
        hashlib.sha256(buf).hexdigest()
        start = time.perf_counter()
        for _ in range(iters):
            hashlib.sha256(buf).hexdigest()
        return round((time.perf_counter() - start) / iters * 1000.0, 3)
    except Exception:
        return None


def run_dynamic_profile(wasm: str, method: Optional[str], mode: str,
                        harness_cmd: Optional[str], samples: int,
                        warmup: int, raw_log: Optional[str] = None,
                        trace_mode: str = "audit") -> Dict:
    """Run an EXTERNAL harness and summarize stage timings.

    Contract for --harness-cmd (a shell command run via `bash -lc`):
        It receives env vars WASM, METHOD, SAMPLES, WARMUP, CM_TRACE_MODE and
        MUST print one JSON object to stdout of the shape:
            {"stages": {"<stage_name>": [ms, ...]},
             "meta": {...}, "correctness": {"ok": bool, ...},
             "sample_accounting": {...}, "timeline": [...]}
    It may also print the same object and exit non-zero for UNSUPPORTED/FAILED.
    We never synthesize numbers: a missing/unsupported harness yields
    UNSUPPORTED with a reason, never fabricated timings.
    """
    if mode != "runtime":
        return {"status": "SKIPPED", "reason": "--mode static (no dynamic run requested)"}
    if not method:
        return {"status": "SKIPPED", "reason": "--mode runtime requires --method"}
    if not harness_cmd:
        return {
            "status": "UNSUPPORTED",
            "reason": "no harness available. The bundled adapter "
                      "(harness/lifecycle_harness.py) was not found and no --harness-cmd "
                      "was supplied. Pass --harness-cmd to enable real measurements.",
            "method": method,
        }
    env = dict(os.environ)
    # The harness must see a path it can open. On Windows the harness itself
    # runs inside WSL, so translate the input path and route the command there.
    wasm_for_harness = to_wsl_path(wasm) if ON_WINDOWS else wasm
    env.update({"WASM": wasm_for_harness, "METHOD": method, "SAMPLES": str(samples),
                "WARMUP": str(warmup), "CM_TRACE_MODE": trace_mode})
    extra_env = {}
    if raw_log:
        extra_env["CM_HARNESS_RAW_LOG"] = to_wsl_path(raw_log) if ON_WINDOWS else raw_log
        env.update(extra_env)
    if ON_WINDOWS:
        # wsl.exe does NOT forward arbitrary Windows env vars into the distro
        # (only WSLENV-listed ones), so inject them into the inner shell command.
        pairs = [("WASM", wasm_for_harness), ("METHOD", method),
                 ("SAMPLES", str(samples)), ("WARMUP", str(warmup)),
                 ("CM_TRACE_MODE", trace_mode)] + list(extra_env.items())
        prefix = " ".join(f"{k}={shlex.quote(v)}" for k, v in pairs)
        inner = f"{prefix} bash -lc {shlex.quote(harness_cmd)}"
        argv = ["wsl.exe", "-d", WSL_DISTRO_DEFAULT, "--", "bash", "-lc", inner]
    else:
        argv = ["bash", "-lc", harness_cmd]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=1800, env=env)
    except subprocess.TimeoutExpired:
        return {"status": "FAILED", "reason": "harness timed out after 1800s", "method": method}

    # A harness may emit a structured status object and exit non-zero (e.g.
    # UNSUPPORTED method). Parse stdout first so the reason is never lost.
    data = None
    stdout_tail = (proc.stdout or "").strip().splitlines()
    if stdout_tail:
        try:
            data = json.loads(stdout_tail[-1])
        except Exception:
            data = None

    if proc.returncode != 0:
        stderr = (proc.stderr or "").strip()
        if data and data.get("status") == "UNSUPPORTED":
            return {
                "status": "UNSUPPORTED",
                "method": method,
                "reason": data.get("reason", "harness reported UNSUPPORTED"),
                "supported_methods": data.get("supported_methods", []),
                "harness": data.get("harness"),
                "exit": proc.returncode,
            }
        if data and data.get("status") == "FAILED":
            return {"status": "FAILED", "method": method,
                    "reason": data.get("reason", "harness reported FAILED"),
                    "exit": proc.returncode, "stderr": stderr[-1500:]}
        return {"status": "FAILED", "method": method, "exit": proc.returncode,
                "reason": f"harness exited with code {proc.returncode}",
                "stderr": stderr[-1500:]}
    if data is None:
        return {"status": "FAILED", "method": method,
                "reason": "harness output was not valid JSON",
                "stdout_head": (proc.stdout or "").strip()[:800]}

    stages_in = data.get("stages", {})
    if not isinstance(stages_in, dict) or not stages_in:
        return {"status": "FAILED", "method": method, "reason": "harness JSON had no 'stages'"}
    stages = {}
    for name, arr in stages_in.items():
        try:
            vals = sorted(float(x) for x in arr)
        except Exception:
            return {"status": "FAILED", "method": method,
                    "reason": f"stage '{name}' was not a numeric list"}
        stages[name] = {
            "unit": "ms",
            "samples": len(vals),
            "p50": round(_pct(vals, 0.50), 3) if vals else None,
            "p95": round(_pct(vals, 0.95), 3) if vals else None,
            "min": round(vals[0], 3) if vals else None,
            "max": round(vals[-1], 3) if vals else None,
            "_source": "MEASURED",
            "_perturbation": "TRACE_INSTRUMENTED_NOT_BASELINE",
        }
    correctness = data.get("correctness") or {}
    accounting = data.get("sample_accounting") or {}
    accounting.setdefault("requested_samples", samples)
    accounting.setdefault("warmup_requested", warmup)
    if not accounting.get("calls_observed"):
        accounting["calls_observed"] = max((s["samples"] for s in stages.values()), default=0)

    reasons = []
    status = "MEASURED"
    if correctness and correctness.get("ok") is not True:
        status = "FAILED"
        failed = [k for k, v in (correctness.get("checks") or {}).items() if not v]
        reasons.append("result-correctness checks failed: " + ", ".join(failed or ["unknown"]))

    out = {
        "status": status,
        "method": method,
        "samples": accounting.get("calls_observed"),
        "requested_samples": samples,
        "warmup": warmup,
        "trace_mode": trace_mode,
        "meta": data.get("meta", {}),
        "correctness": correctness,
        "sample_accounting": accounting,
        "stages": stages,
        "timeline": data.get("timeline") or [],
        "raw_stage_samples": data.get("stage_samples_raw") or stages_in,
        "internal_consistency": internal_consistency(stages),
        "instrumentation_overhead_reference_ms": sha256_reference_ms(),
        "instrumentation_note": (
            "All stage durations are TRACE_INSTRUMENTED_NOT_BASELINE: the read-only "
            "trace helper SHA-256 hashes the whole linear memory at every marker. "
            "measurement_reference_ms is this host's SHA-256 time for one 8 MiB "
            "buffer (Python hashlib, same order as Go crypto/sha256); it is a "
            "reference floor only and is NEVER subtracted from measured values."),
        "trace_mode_note": (
            "audit = keep timeline + raw samples (evidence); timing = omit the "
            "per-marker timeline to keep artifacts small. Both modes share the "
            "same instrumented measurement path."),
    }
    if reasons:
        out["reason"] = "; ".join(reasons)
    return out


def internal_consistency(stages: Dict) -> Dict:
    """Cross-check that stage durations are mutually consistent.

    `new_instance_total` should not be shorter than its own components, and
    `call_method` should not be shorter than `guest_business_call`.
    """
    def p50(name):
        s = stages.get(name) or {}
        return s.get("p50")

    checks = {}
    nit, ni, ws = p50("new_instance_total"), p50("new_instance_instantiate"), p50("wasi_start")
    if None not in (nit, ni, ws):
        checks["new_instance_total_covers_components"] = nit >= max(ni, ws)
    cm, gb = p50("call_method"), p50("guest_business_call")
    if None not in (cm, gb):
        checks["call_method_covers_guest_business"] = cm >= gb
    ctot, cdel = p50("close_total"), p50("close_deallocate")
    if None not in (ctot, cdel):
        checks["close_total_covers_deallocate"] = ctot >= cdel
    return {
        "checks": checks,
        "ok": all(checks.values()) if checks else None,
        "note": "P50-level structural sanity checks; not an accuracy proof.",
    }


RE_GO_BENCH = re.compile(
    r"^(Benchmark\S+)\s+(\d+)\s+([\d.]+) ns/op(?:\s+(\d+) B/op)?(?:\s+(\d+) allocs/op)?")


def parse_go_bench(path: Optional[str]) -> Dict:
    """Parse `go test -bench` output produced by poc-go-bench (Phase 1).

    These numbers are NATIVE Go algorithm-cost proxies: the same algorithm run
    as plain Go, with no WASM, no Wasmer and no host bridge. They are NOT
    in-WASM runtime performance and must not be presented as such.
    """
    if not path or not os.path.isfile(path):
        return {"status": "UNSUPPORTED", "reason": f"benchmark log not found: {path}"}
    benches = {}
    for line in open(path, encoding="utf-8", errors="replace"):
        m = RE_GO_BENCH.match(line.strip())
        if not m:
            continue
        benches[m.group(1)] = {
            "iterations": int(m.group(2)),
            "ns_per_op": float(m.group(3)),
            "bytes_per_op": int(m.group(4)) if m.group(4) else None,
            "allocs_per_op": int(m.group(5)) if m.group(5) else None,
        }
    if not benches:
        return {"status": "FAILED", "reason": f"no benchmark lines parsed from {path}"}
    return {
        "status": "NATIVE_PROXY",
        "_source": "NATIVE_PROXY",
        "log": path,
        "benchmarks": benches,
        "note": "Plain-Go algorithm cost (no WASM/WASMER). A proxy for algorithmic "
                "difficulty only; NOT measured WASM execution time.",
    }


def build_profile(wasm: str, meta: Dict, rec: Dict, size: Dict, inv: Dict,
                  dist: Dict, method: Optional[str], mode: str, dyn: Dict,
                  bench: Optional[Dict] = None) -> Dict:
    bench = bench or {"status": "UNSUPPORTED", "reason": "no native benchmark log"}
    dyn_status = dyn.get("status")
    measured_stages = {
        "status": dyn_status,
        "method": dyn.get("method"),
        "samples": dyn.get("samples"),
        "requested_samples": dyn.get("requested_samples"),
        "sample_accounting": dyn.get("sample_accounting"),
        "trace_mode": dyn.get("trace_mode"),
        "perturbation": (dyn.get("meta") or {}).get("perturbation"),
        "stages": dyn.get("stages", {}) if dyn_status in ("MEASURED", "FAILED") else {},
        "note": (dyn.get("reason") or "")
        if dyn_status not in ("MEASURED", "FAILED")
        else "Wall-clock stage timings (ms) measured by the harness. "
             "Class: TRACE_INSTRUMENTED_NOT_BASELINE (see perturbation).",
    }
    return {
        "schema": "cm-profiler/profile-v1",
        "generated_at": meta["generated_at"],
        "contract": {
            "wasm": wasm,
            "sha256": meta["input_sha256"],
            "size_bytes": meta["input_size_bytes"],
        },
        "method": method,
        "mode": mode,
        # Explicit evidence separation (Task 4): each block states its source class.
        "evidence_classes": {
            "static_opcodes": {
                "_source": "STATIC",
                "total_static_opcodes": rec["totals"]["wasm_stats_reported"],
                "distinct_opcodes": dist.get("distinct_opcodes"),
                "reconciliation_ok": rec["reconciliation_ok"],
                "meaning": "Static occurrence counts in the binary; NOT execution counts.",
            },
            "static_function_size": {
                "_source": "STATIC",
                "defined_functions": len(inv.get("functions", [])),
                "code_section_bytes": size.get("code_section_total_bytes"),
                "go_runtime_stdlib_bytes_estimate": size.get("go_runtime_stdlib_bytes"),
                "contract_user_bytes_estimate": size.get("contract_user_bytes"),
                "meaning": "Byte sizes of code/functions; NOT time.",
            },
            "measured_vm_stages": measured_stages,
            "native_go_proxy": bench,
            "function_level_dynamic_hotspots": {
                "_source": "UNSUPPORTED",
                "status": "UNSUPPORTED",
                "reason": "No perf/Wasmer jitdump or per-function counters in this build; "
                          "function-level dynamic CPU attribution cannot be produced "
                          "without instrumenting or recompiling the VM.",
            },
        },
        "static": {
            "_source": "STATIC",
            "total_static_opcodes": rec["totals"]["wasm_stats_reported"],
            "distinct_opcodes": dist.get("distinct_opcodes"),
            "defined_functions": len(inv.get("functions", [])),
            "code_section_bytes": size.get("code_section_total_bytes"),
            "go_runtime_stdlib_bytes_estimate": size.get("go_runtime_stdlib_bytes"),
            "contract_user_bytes_estimate": size.get("contract_user_bytes"),
            "reconciliation_ok": rec["reconciliation_ok"],
            "note": "Static occurrence counts & byte sizes. NOT runtime timings.",
        },
        "dynamic": dyn,
        "sample_accounting": dyn.get("sample_accounting"),
        "measurement_perturbation": (dyn.get("meta") or {}).get("perturbation"),
        "instrumentation_overhead_reference_ms": dyn.get("instrumentation_overhead_reference_ms"),
        "native_proxy_note": "Native Go benchmarks (poc-go-bench) are algorithm-cost proxies, "
                            "NOT in-WASM runtime performance.",
        "unsupported": [
            "Per-function dynamic CPU hotspots (no perf / Wasmer jitdump in this build).",
            "Host->Guest function-level call stacks.",
            "Unperturbed (trace-free) stage baseline: the read-only trace helper hashes "
            "the full linear memory at every marker and cannot be switched off without "
            "modifying the Go diagnostic code.",
        ],
        "tool_versions": meta["tool_versions"],
    }


def append_dynamic_summary(path: str, dyn: Dict, bench: Optional[Dict] = None) -> None:
    lines = ["", "## 6. Dynamic profile (Task 3/5)", ""]
    st = dyn.get("status")
    if st in ("MEASURED", "FAILED") and dyn.get("stages"):
        m = dyn.get("meta", {}) or {}
        label = "MEASURED" if st == "MEASURED" else "MEASURED BUT INCORRECT (FAILED)"
        lines.append(f"- Status: **{label}** (method `{dyn.get('method')}`, "
                     f"{dyn.get('samples')} observed calls)")
        if st != "MEASURED":
            lines.append(f"- Failure reason: {dyn.get('reason')}")
        for k in ("vm_module", "contract", "mode", "mode_note", "harness",
                  "harness_source", "instances_observed", "go_version", "raw_log",
                  "trace_mode"):
            if m.get(k):
                lines.append(f"- {k}: {m[k]}")
        if m.get("input"):
            lines.append(f"- input: `{json.dumps(m['input'], ensure_ascii=False)}`")
        if m.get("wasm_sha256_measured"):
            lines.append(f"- measured wasm sha256: `{m['wasm_sha256_measured']}`")
        lib = m.get("libwasmer") or {}
        if lib.get("sha256"):
            lines.append(f"- libwasmer sha256: `{lib['sha256']}` ({lib.get('size_bytes')} bytes)")

        acc = dyn.get("sample_accounting") or {}
        if acc:
            lines.append("")
            lines.append("### 6.1 Sample accounting (requested vs observed)")
            lines.append("")
            lines.append(f"- requested samples: {acc.get('requested_samples')}")
            lines.append(f"- go test iterations: {acc.get('go_test_iterations')} "
                         f"x {acc.get('calls_per_iteration')} calls each")
            lines.append(f"- contract calls observed: **{acc.get('calls_observed')}** "
                         f"(fresh={acc.get('fresh_calls_observed')}, "
                         f"reuse={acc.get('reuse_calls_observed')})")
            lines.append(f"- VM instances observed: **{acc.get('instances_observed')}**")
            lines.append(f"- warmup: requested={acc.get('warmup_requested')}, "
                         f"scope=`{acc.get('warmup_scope')}`")
            dropped = acc.get("warmup_dropped_per_stage") or {}
            if dropped:
                lines.append("- warmup dropped per stage: "
                             + ", ".join(f"{k}={v}" for k, v in dropped.items()))
            lines.append(f"- note: {acc.get('note', '')}")

        corr = dyn.get("correctness") or {}
        if corr:
            lines.append("")
            lines.append("### 6.2 Result correctness (independent checks)")
            lines.append("")
            lines.append(f"- **ok = {corr.get('ok')}**")
            for k, v in (corr.get("checks") or {}).items():
                crit = "" if k in (corr.get("critical_checks") or [k]) else " (informational)"
                lines.append(f"  - `{k}`: {'PASS' if v else 'FAIL'}{crit}")
            lines.append(f"- gas values: {corr.get('gas_used_values')}; "
                         f"parameter bytes: {corr.get('parameter_bytes_values')}; "
                         f"result codes: {corr.get('result_codes')}")
            fm = corr.get("distinct_fresh_memory_hashes")
            if fm:
                lines.append(f"- fresh-instance memory digests per iteration: {fm} "
                             f"({corr.get('fresh_memory_note')})")

        pert = m.get("perturbation") or {}
        ref = dyn.get("instrumentation_overhead_reference_ms")
        lines.append("")
        lines.append("### 6.3 Measurement perturbation (mandatory disclosure)")
        lines.append("")
        lines.append(f"- classification: **{pert.get('classification', 'TRACE_INSTRUMENTED_NOT_BASELINE')}**")
        if pert.get("description"):
            lines.append(f"- {pert['description']}")
        if pert.get("memory_bytes_hashed_per_marker"):
            lines.append(f"- memory hashed per marker: "
                         f"{pert['memory_bytes_hashed_per_marker']:,} bytes")
        if ref is not None:
            lines.append(f"- host SHA-256 reference for one 8 MiB buffer: **{ref} ms** "
                         f"(measured independently with Python hashlib; Go crypto/sha256 "
                         f"is the same order of magnitude). It is a reference floor, "
                         f"never subtracted from the numbers below.")
        if pert.get("unperturbed_baseline"):
            lines.append(f"- unperturbed baseline: {pert['unperturbed_baseline']}")

        ic = dyn.get("internal_consistency") or {}
        if ic.get("checks"):
            lines.append("")
            lines.append("### 6.4 Internal consistency")
            lines.append("")
            for k, v in ic["checks"].items():
                lines.append(f"- `{k}`: {'PASS' if v else 'FAIL'}")
            lines.append(f"- {ic.get('note', '')}")

        lines.append("")
        lines.append("| Stage (MEASURED, wall clock, instrumented) | samples | P50 (ms) | P95 (ms) | min | max |")
        lines.append("|---|---:|---:|---:|---:|---:|")
        for name, s in dyn.get("stages", {}).items():
            lines.append(f"| {name} | {s['samples']} | {s['p50']} | {s['p95']} | "
                         f"{s['min']} | {s['max']} |")
        lines.append("")
        lines.append("> These are **measured** wall-clock stage timings from the external "
                     "harness. They are dynamic evidence, distinct from static opcode counts "
                     "and must not be interpreted as per-instruction CPU cost. They are "
                     "**trace-instrumented**, not an unperturbed baseline.")
    elif st == "UNSUPPORTED":
        lines.append(f"- Status: **UNSUPPORTED** — {dyn.get('reason')}")
        sup = dyn.get("supported_methods") or []
        if sup:
            lines.append(f"- supported methods: {', '.join(sup)}")
    elif st == "FAILED":
        lines.append(f"- Status: **FAILED** — {dyn.get('reason') or dyn.get('stderr')}")
    else:
        lines.append(f"- Status: **{st}** — {dyn.get('reason', '')}")
    lines.append("")

    lines.append("## 7. Native Go benchmark proxy (NOT in-WASM)")
    lines.append("")
    bench = bench or {}
    if bench.get("status") == "NATIVE_PROXY":
        lines.append(f"- Source: `{bench.get('log')}`")
        lines.append("")
        lines.append("| Benchmark | iterations | ns/op | B/op | allocs/op | class |")
        lines.append("|---|---:|---:|---:|---:|---|")
        for name, b in bench.get("benchmarks", {}).items():
            lines.append(f"| {name} | {b['iterations']} | {b['ns_per_op']:.0f} | "
                         f"{b['bytes_per_op']} | {b['allocs_per_op']} | NATIVE_PROXY |")
        lines.append("")
        lines.append("> Plain-Go runs of the same algorithm. Useful only as an algorithmic "
                     "cost proxy; they are **not** WASM execution time and are not subtracted "
                     "from, or added to, the measured stage timings above.")
    else:
        lines.append(f"- Status: **{bench.get('status', 'UNSUPPORTED')}** — {bench.get('reason', '')}")
    lines.append("")

    lines.append("## 8. Not supported (explicit)")
    lines.append("")
    lines.append("- Function-level dynamic CPU hotspots: needs perf + Wasmer jitdump/perfmap "
                 "(see docs/WASMER_PROFILING_FEASIBILITY.md). Marked UNSUPPORTED, not estimated.")
    lines.append("- Host API call counts and reuse-path acquire timings (T4/T5): not emitted by "
                 "the current read-only harness.")
    lines.append("")
    with open(path, "a", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def main() -> int:
    global WSL_DISTRO_DEFAULT
    ap = argparse.ArgumentParser(
        prog="cm_profiler",
        description="CM-WasmScope profiler POC (static WASM analysis + optional dynamic adapter)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_an = sub.add_parser("analyze", help="Analyze a WASM contract (static; optional dynamic)")
    p_an.add_argument("--wasm", required=True, help="path to .wasm file")
    p_an.add_argument("--output", required=True, help="output directory")
    p_an.add_argument("--method", default=None,
                      help="contract method to profile dynamically. The bundled read-only "
                           "adapter supports: bigNumCal only (TestInstanceLifecycleMinimal "
                           "hardcodes it); any other method is reported UNSUPPORTED, never "
                           "guessed.")
    p_an.add_argument("--mode", choices=["static", "runtime"], default="static",
                      help="static = static analysis only; runtime = also run dynamic harness")
    p_an.add_argument("--trace-mode", choices=["audit", "timing"], default="audit",
                      help="audit = keep timeline.json + raw samples (evidence); "
                           "timing = omit the per-marker timeline for small artifacts. "
                           "Both share the same trace-instrumented measurement path.")
    p_an.add_argument("--harness", choices=["lifecycle", "none"], default="lifecycle",
                      help="bundled dynamic harness adapter to use when --harness-cmd is "
                           "not given (default: lifecycle)")
    p_an.add_argument("--harness-cmd", default=None,
                      help="override: shell command that emits the documented JSON "
                           "(see run_dynamic_profile)")
    p_an.add_argument("--samples", type=int, default=30,
                      help="requested fresh CallMethod samples (default 30). Each go test "
                           "iteration yields 5 fresh + 5 reuse calls, so observed calls "
                           "are about twice this number (see sample_accounting).")
    p_an.add_argument("--warmup", type=int, default=3,
                      help="samples dropped per stage per go test iteration before "
                           "aggregation (default 3; capped so data is never emptied)")
    p_an.add_argument("--native-bench-log", default=None,
                      help="optional `go test -bench` log from poc-go-bench; recorded as "
                           "NATIVE_PROXY data (never mixed with WASM timings)")
    p_an.add_argument("--wsl-distro", default=WSL_DISTRO_DEFAULT,
                      help="WSL distro for tool fallback (Windows)")
    args = ap.parse_args()
    WSL_DISTRO_DEFAULT = args.wsl_distro
    if args.cmd == "analyze":
        if args.mode == "runtime" and not args.method:
            print("ERROR: --mode runtime requires --method (supported: bigNumCal)",
                  file=sys.stderr)
            return 2
        if not args.harness_cmd and args.harness == "lifecycle" and args.mode == "runtime":
            cand = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "harness", "lifecycle_harness.py")
            if os.path.isfile(cand):
                target = to_wsl_path(cand) if ON_WINDOWS else cand
                args.harness_cmd = "python3 " + shlex.quote(target)
        return cmd_analyze(args)
    return 1


if __name__ == "__main__":
    sys.exit(main())
