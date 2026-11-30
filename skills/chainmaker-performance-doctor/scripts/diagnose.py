#!/usr/bin/env python3
"""ChainMaker Performance Doctor - rule engine & report writer (diagnose).

Consumes any subset of:
  * `analysis.json` produced by `analyze.py` (WASM static + VM dynamic evidence)
  * `profile.json` produced by `cm_profiler.py` (normalized via analyze.py helpers)
  * ChainMaker node logs (`system.log.N`)
  * `chainmaker.yml`

and evaluates `rules/bottlenecks.yaml` (five official bottleneck categories).

Outputs:
  * `diagnosis.json` - machine-readable facts, metrics, rule results
  * `report.md`      - fixed 8-section report for humans / an LLM to explain

Design constraints:
  * Metrics are either parsed from chain-emitted log fields, measured by the VM
    harness, or derived by explicit arithmetic -> never invented.
  * A rule whose `requires` are missing yields MISSING_EVIDENCE; it is never
    treated as "healthy".
  * Static opcode counts are never converted into dynamic CPU estimates.
  * `--simulated` marks every fact's evidence_class as SIMULATED and refuses to
    let the report claim real采集.

Usage (from the cm-profiler-poc root):

    python skills/chainmaker-performance-doctor/scripts/diagnose.py \
        --analysis reports/phase3/demo_a/analysis.json \
        --logs demos/scenario_b/logs --config demos/scenario_b/config/chainmaker.yml \
        --output reports/phase3/demo_b
"""

from __future__ import annotations

import argparse
import ast
import datetime
import json
import math
import os
import re
import statistics
import sys
from typing import Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_ROOT = os.path.dirname(HERE)
POC_ROOT = os.path.dirname(os.path.dirname(SKILL_ROOT))
DEFAULT_RULES = os.path.join(SKILL_ROOT, "rules", "bottlenecks.yaml")

SCHEMA = "cm-doctor/diagnosis-v1"
SEVERITY_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}
CATEGORY_ORDER = ["txpool_congestion", "execution_bottleneck", "consensus_delay",
                  "network_communication", "state_database"]


# ---------------------------------------------------------------------------
# Minimal YAML (subset) loader - fallback when PyYAML is unavailable
# ---------------------------------------------------------------------------

def _strip_comment(line: str) -> str:
    out, quote = [], None
    for ch in line:
        if quote:
            out.append(ch)
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
            out.append(ch)
        elif ch == "#":
            break
        else:
            out.append(ch)
    return "".join(out).rstrip()


def _scalar(text: str):
    t = text.strip()
    if not t:
        return None
    if t[0] in "\"'" and t[-1] == t[0] and len(t) >= 2:
        body = t[1:-1]
        if t[0] == '"':
            return body.encode("utf-8").decode("unicode_escape")
        return body
    low = t.lower()
    if low in ("true", "false"):
        return low == "true"
    if low in ("null", "~"):
        return None
    if t.startswith("[") and t.endswith("]"):
        inner = t[1:-1].strip()
        if not inner:
            return []
        return [_scalar(x) for x in inner.split(",")]
    try:
        return int(t)
    except ValueError:
        pass
    try:
        return float(t)
    except ValueError:
        pass
    return t


def _split_kv(text: str) -> Tuple[str, str]:
    quote = None
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
        elif ch in "\"'":
            quote = ch
        elif ch == ":":
            return text[:i].strip(), text[i + 1:].strip()
    raise ValueError(f"expected 'key: value', got {text!r}")


def parse_yaml_subset(text: str):
    """Parse the constrained YAML used by rules/bottlenecks.yaml.

    Supported: nested maps, lists of scalars/maps, quoted strings, inline
    `[a, b]` lists, comments, ints/floats/bools. NOT supported: anchors,
    multi-line block scalars, flow maps.
    """
    lines: List[Tuple[int, str]] = []
    for raw in text.splitlines():
        s = _strip_comment(raw)
        if not s.strip():
            continue
        lines.append((len(s) - len(s.lstrip(" ")), s.strip()))
    if not lines:
        return {}

    def parse_block(i: int, indent: int):
        if lines[i][1].startswith("- "):
            return parse_list(i, indent)
        return parse_map(i, indent)

    def parse_map(i: int, indent: int):
        result = {}
        while i < len(lines):
            ind, content = lines[i]
            if ind < indent or (ind == indent and content.startswith("- ")):
                break
            if ind > indent:
                raise ValueError(f"unexpected indent at line: {content!r}")
            key, rest = _split_kv(content)
            if rest:
                result[key] = _scalar(rest)
                i += 1
            else:
                i += 1
                if i < len(lines) and lines[i][0] > indent:
                    result[key], i = parse_block(i, lines[i][0])
                else:
                    result[key] = None
        return result, i

    def parse_list(i: int, indent: int):
        result = []
        while i < len(lines):
            ind, content = lines[i]
            if ind != indent or not content.startswith("- "):
                break
            body = content[2:].strip()
            item_indent = indent + 2
            if ":" in body and not body.startswith(("http", "\"")):
                # map item: re-inject as a virtual line at item_indent
                virtual = [(item_indent, body)]
                j = i + 1
                while j < len(lines) and lines[j][0] > indent:
                    virtual.append(lines[j])
                    j += 1
                saved = lines[:]
                try:
                    lines[:] = virtual + lines[j:]
                    val, consumed = parse_map(0, item_indent)
                finally:
                    lines[:] = saved
                result.append(val)
                i = j
            else:
                result.append(_scalar(body))
                i += 1
        return result, i

    value, _ = parse_block(0, lines[0][0])
    return value


def load_yaml(path: str):
    with open(path, encoding="utf-8") as f:
        text = f.read()
    if os.environ.get("CM_DOCTOR_NO_YAML") != "1":
        try:
            import yaml  # type: ignore
            return yaml.safe_load(text)
        except ImportError:
            pass
    return parse_yaml_subset(text)


# ---------------------------------------------------------------------------
# ChainMaker log parsing (verified semantics only)
# ---------------------------------------------------------------------------

TS_RE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2}):(\d{2})[.,](\d{1,9})")
NUM_RE_CACHE: Dict[str, re.Pattern] = {}

PAT_HEIGHT_ENTER = re.compile(r"attempt enter new height to \(?(\d+)\)?")
PAT_FETCH = re.compile(r"FetchTxs, height:(\d+)")
PAT_FETCH_BATCH = re.compile(r"FetchTxBatches, height:(\d+)")
PAT_PROPOSER = re.compile(r"proposer success \[(\d+)\]")
PAT_GEN_PROPOSAL = re.compile(r"\((\d+)/(\d+)/PROPOSE\) generated proposal")
PAT_VERIFY = re.compile(r"verify success \[(\d+),\s*([0-9a-fA-F]+)\]")
PAT_WAL = re.compile(r"\((\d+)/(\d+)/PRECOMMIT\) consensus save wal")
PAT_CONSENSUS_COST = re.compile(r"consensus cost:\s*(\{.*\})")
PAT_PUT_BLOCK = re.compile(
    r"put block\[(\d+)\] (quick|common)(?:\s*\(txs:(\d+),\s*bytes:\s*(\d+)\))?")
PAT_COMMIT = re.compile(r"commit block \[(\d+)")
PAT_PROPOSER_ROLE = re.compile(r"\((\d+)/(\d+)/PROPOSE\) sendProposeState isProposer: true")
# v2.4.0 `vm_factory.go` WASM invocation line: the chain measures the whole VM
# call (including any wait for a free instance) and prints Go-duration units.
PAT_TX_EXEC = re.compile(
    r"invoke vm, tx id:[0-9a-fA-F]+, contractName:([\w.\-]+), "
    r"contractMethod:([\w.\-]+), runtime type:(\w+),.*?executionTime:([\d.]+)\s*(ns|us|µs|ms|s)")

GO_DUR_RE = re.compile(r"(\d+(?:\.\d+)?)(ns|µs|us|ms|s|m|h)")
GO_UNIT_MS = {"ns": 1e-6, "µs": 1e-3, "us": 1e-3, "ms": 1.0, "s": 1000.0,
              "m": 60_000.0, "h": 3_600_000.0}


def parse_go_duration_ms(text: str) -> Optional[float]:
    """Parse Go `time.Duration.String()` output, e.g. '2m52.000516922s'."""
    if not isinstance(text, str):
        return None
    total, pos = 0.0, 0
    for m in GO_DUR_RE.finditer(text):
        total += float(m.group(1)) * GO_UNIT_MS[m.group(2)]
        pos = m.end()
    if pos == 0:
        try:
            return float(text)  # bare number: assume ms
        except ValueError:
            return None
    return total


def field_re(key: str) -> re.Pattern:
    if key not in NUM_RE_CACHE:
        NUM_RE_CACHE[key] = re.compile(
            rf"(?<![\w]){re.escape(key)}:\s*(\d+(?:\.\d+)?)\s*(ms|us|µs|ns|s)?")
    return NUM_RE_CACHE[key]


def timing_section(message: str) -> str:
    """Keep only the chain-emitted timing block of a log message.

    Real v2.4.0 lines carry duplicated keys, e.g.
    `FetchTxs, height:4, txs:[fetch:20,...], time[fetch:1,...]` and
    `put block[1] common (...), time used: marshal+writeFile: 46, ...`.
    Searching the whole message would pick `fetch:20` (a transaction count)
    or miss `total: 62` after a space. Scoping to the timing block fixes it.
    """
    for marker in ("time[", "time used"):
        i = message.rfind(marker)
        if i >= 0:
            rest = message[i + len(marker):]
            return rest[1:] if rest[:1] in ":( " else rest
    return message


def extract_fields(message: str, keys: List[str]) -> Dict[str, float]:
    out = {}
    for key in keys:
        m = field_re(key).search(message)
        if not m:
            continue
        val = float(m.group(1))
        unit = m.group(2) or "ms"
        out[key] = val * {"ms": 1.0, "s": 1000.0, "us": 1e-3, "µs": 1e-3,
                          "ns": 1e-6}[unit]
    return out


def rel_path(p: str) -> str:
    """Shorten paths under the POC root; keep everything else absolute."""
    try:
        rel = os.path.relpath(os.path.abspath(p), POC_ROOT)
        if not rel.startswith(".."):
            return rel.replace("\\", "/")
    except Exception:  # noqa: BLE001
        pass
    return os.path.abspath(p).replace("\\", "/")


class LogCollector:
    """Collect chain-emitted timings; keep per-height values and evidence."""

    def __init__(self) -> None:
        self.series: Dict[str, List[float]] = {}
        self.node_series: Dict[str, Dict[str, List[float]]] = {}
        self.values_by_height: Dict[str, Dict[int, float]] = {}
        self.evidence: Dict[str, Dict] = {}
        self.files: List[str] = []
        # set by parse_logs per file so every sample can be attributed to a node
        self.current_node: Optional[str] = None

    def add(self, metric: str, value: Optional[float], path: str, lineno: int,
            height: Optional[int] = None) -> None:
        if value is None:
            return
        self.series.setdefault(metric, []).append(value)
        node = self.current_node or node_id(path)
        self.node_series.setdefault(node, {}).setdefault(metric, []).append(value)
        if height is not None:
            self.values_by_height.setdefault(metric, {})[height] = value
        ev = self.evidence.setdefault(metric, {"samples": 0, "first": None})
        ev["samples"] += 1
        if ev["first"] is None:
            ev["first"] = f"{rel_path(path)}:{lineno}"

    def add_if(self, fields: Dict[str, float], path: str, lineno: int,
               height: Optional[int], mapping: Dict[str, str]) -> None:
        for src, dst in mapping.items():
            if src in fields:
                self.add(dst, fields[src], path, lineno, height)


def node_id(path: str) -> str:
    """Stable per-node identifier.

    Handles `system.log.1` (one file per node), `attempt1-node2-logs/system.log.<date>`
    and the CVW layout `<run>/network/node3/log/system.log.<date>`.
    """
    base = os.path.basename(path)
    # Only a short numeric suffix is a node index; `system.log.2026112416` is a date.
    m = re.search(r"system\.log(?:\.(\d{1,2}))?$", base)
    if m and m.group(1):
        return f"node{m.group(1)}"
    # walk up a few directories looking for nodeN
    d = os.path.dirname(os.path.abspath(path))
    for _ in range(4):
        name = os.path.basename(d)
        pm = re.search(r"node[_-]?(\d+)", name, re.I)
        if pm:
            return f"node{pm.group(1)}"
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    parent = os.path.basename(os.path.dirname(path))
    if parent and "system.log" not in parent:
        return parent
    return base


def parse_logs(paths: List[str]) -> Tuple[LogCollector, Dict]:
    files: List[str] = []
    for p in paths:
        if os.path.isdir(p):
            for name in sorted(os.listdir(p)):
                full = os.path.join(p, name)
                # real captures keep `system.log -> system.log.<date>` symlinks;
                # counting both would duplicate every sample.
                if "system.log" in name and not os.path.islink(full):
                    files.append(full)
        elif os.path.isfile(p):
            files.append(p)
    files = sorted(set(os.path.realpath(f) for f in files))
    if not files:
        raise FileNotFoundError("no system.log* files found in: " + ", ".join(paths))

    col = LogCollector()
    col.files = files
    commit_times: Dict[int, Dict[str, float]] = {}
    heights_seen = set()
    proposer_rounds = set()
    parse_errors = 0
    # cross-node consistency (same run, same chain, per height)
    block_hashes: Dict[int, Dict[str, str]] = {}
    put_block: Dict[int, Dict[str, Dict[str, float]]] = {}
    rounds_by_height: Dict[int, Dict[str, List[int]]] = {}
    proposers: Dict[int, str] = {}
    window: Dict[str, List[str]] = {}
    # log continuity: a gap means the process emitted nothing, so any chain-side
    # timer (vm / executionTime / interval) spanning it contains that gap.
    node_ts: Dict[str, List[Tuple[float, str]]] = {}
    all_ts: List[Tuple[float, str, str]] = []

    for path in files:
        node = node_id(path)
        col.current_node = node
        last_absolute_interval: Optional[float] = None

        with open(path, encoding="utf-8", errors="replace") as f:
            for lineno, raw in enumerate(f, 1):
                line = raw.rstrip("\n")
                if not line.strip():
                    continue
                ts = TS_RE.match(line)
                ts_ms = None
                if ts:
                    try:
                        y, mo, d, h, mi, s = (int(ts.group(i)) for i in range(1, 7))
                        ms = int(ts.group(7)[:3].ljust(3, "0"))
                        ts_ms = datetime.datetime(y, mo, d, h, mi, s, ms * 1000).timestamp() * 1000
                    except ValueError:
                        parse_errors += 1
                w = window.setdefault(node, [None, None])
                stamp = None
                if ts:
                    stamp = f"{ts.group(1)}-{ts.group(2)}-{ts.group(3)} " \
                            f"{ts.group(4)}:{ts.group(5)}:{ts.group(6)}.{ts.group(7)[:3]}"
                    if w[0] is None:
                        w[0] = stamp
                    w[1] = stamp
                if ts_ms is not None and stamp:
                    node_ts.setdefault(node, []).append((ts_ms, stamp))
                    all_ts.append((ts_ms, stamp, node))
                msg = line.split("\t", 5)[-1]

                mh = PAT_HEIGHT_ENTER.search(msg)
                if mh:
                    heights_seen.add(int(mh.group(1)))

                mf = PAT_FETCH.search(msg) or PAT_FETCH_BATCH.search(msg)
                if mf:
                    h = int(mf.group(1))
                    fields = extract_fields(timing_section(msg),
                                            ["fetch", "prune", "cache", "remove",
                                             "total"])
                    col.add_if(fields, path, lineno, h,
                               {"fetch": "txpool.fetch", "prune": "txpool.prune",
                                "cache": "txpool.cache", "total": "txpool.total"})

                mp = PAT_PROPOSER.search(msg)
                if mp:
                    h = int(mp.group(1))
                    proposers.setdefault(h, node)
                    fields = extract_fields(timing_section(msg),
                                            ["fetch", "filter", "begin DB transaction",
                                             "new snapshot", "vm", "finalize block",
                                             "total"])
                    col.add_if(fields, path, lineno, h,
                               {"fetch": "core.proposer_fetch", "filter": "core.proposer_filter",
                                "vm": "core.proposer_vm", "total": "core.proposer_total",
                                "new snapshot": "core.proposer_new_snapshot",
                                "begin DB transaction": "core.proposer_db_tx"})

                mg = PAT_GEN_PROPOSAL.search(msg)
                if mg:
                    h, rnd = int(mg.group(1)), int(mg.group(2))
                    proposer_rounds.add(rnd)
                    fields = extract_fields(msg, ["signBlock", "signProposal", "total"])
                    col.add_if(fields, path, lineno, h,
                               {"signBlock": "consensus.sign_block",
                                "signProposal": "consensus.sign_proposal",
                                "total": "consensus.propose_total"})

                mv = PAT_VERIFY.search(msg)
                if mv:
                    h = int(mv.group(1))
                    block_hashes.setdefault(h, {}).setdefault(node, mv.group(2).lower())
                    fields = extract_fields(timing_section(msg),
                                            ["blockSig", "vm", "txVerify", "txRoot",
                                             "pool", "consensusCheckUsed", "total"])
                    col.add_if(fields, path, lineno, h,
                               {"vm": "core.verify_vm", "txVerify": "core.verify_txverify",
                                "blockSig": "core.verify_blocksig",
                                "txRoot": "core.verify_txroot",
                                "pool": "core.verify_pool",
                                "total": "core.verify_total"})

                mx = PAT_TX_EXEC.search(msg)
                if mx:
                    contract, meth, runtime, val, unit = mx.groups()
                    if runtime.upper().startswith("WASM") and not contract.startswith("CHAIN_"):
                        ms = float(val) * {"ns": 1e-6, "us": 1e-3, "µs": 1e-3,
                                           "ms": 1.0, "s": 1000.0}[unit]
                        col.add("vm.tx_exec", ms, path, lineno, None)

                mw = PAT_WAL.search(msg)
                if mw:
                    h = int(mw.group(1))
                    fields = extract_fields(timing_section(msg),
                                            ["marshalData", "marshalEntry",
                                             "saveWal", "total"])
                    col.add_if(fields, path, lineno, h,
                               {"marshalData": "consensus.wal_marshal_data",
                                "marshalEntry": "consensus.wal_marshal_entry",
                                "saveWal": "consensus.wal_save",
                                "total": "consensus.wal_total"})

                mc = PAT_CONSENSUS_COST.search(msg)
                if mc:
                    body = mc.group(1)
                    try:
                        obj = json.loads(body)
                    except json.JSONDecodeError:
                        obj = {}
                    if not obj:
                        for k, v in re.findall(r'"(\w+)"\s*:\s*"([^"]+)"', body):
                            obj[k] = v
                        hm = re.search(r'"Height"\s*:\s*(\d+)', body)
                        if hm:
                            obj["Height"] = int(hm.group(1))
                    h = obj.get("Height")
                    h = int(h) if isinstance(h, (int, str)) and str(h).isdigit() else None
                    # v2.4.0 nests per-round durations: {"Rounds":{"0":{...},"1":{...}}}
                    rounds = obj.get("Rounds") if isinstance(obj, dict) else None
                    if isinstance(rounds, dict) and rounds:
                        for rk, rv in rounds.items():
                            if not isinstance(rv, dict):
                                continue
                            try:
                                rnd = int(rv.get("Round", rk))
                            except (TypeError, ValueError):
                                rnd = None
                            if rnd is not None:
                                proposer_rounds.add(rnd)
                                if h is not None:
                                    bucket = rounds_by_height.setdefault(h, {}).setdefault(node, [])
                                    if rnd not in bucket:
                                        bucket.append(rnd)
                            for key, dst in (("Proposal", "proposal"),
                                             ("Prevote", "prevote"),
                                             ("Precommit", "precommit")):
                                val = parse_go_duration_ms(rv.get(key)) if key in rv else None
                                col.add(f"consensus.{dst}", val, path, lineno, h)
                    else:
                        for key, dst in (("Proposal", "proposal"), ("Prevote", "prevote"),
                                         ("Precommit", "precommit")):
                            val = parse_go_duration_ms(obj.get(key)) if key in obj else None
                            col.add(f"consensus.{dst}", val, path, lineno, h)

                mb = PAT_PUT_BLOCK.search(msg)
                if mb:
                    h, mode = int(mb.group(1)), mb.group(2)
                    # v2.4.0 adds "(txs:N, bytes: B)"; older captures (v2.3.5
                    # demo logs) print the timings only. Both must parse.
                    txs = int(mb.group(3)) if mb.group(3) else None
                    nbytes = int(mb.group(4)) if mb.group(4) else None
                    if txs is not None and nbytes is not None:
                        put_block.setdefault(h, {})[node] = {"txs": txs, "bytes": nbytes}
                    keys = ["marshal+writeFile", "marshal", "writeFile", "writeCache",
                            "total"]
                    keys += ["writeBatchChan"] if mode == "quick" else ["writeKvDB"]
                    fields = extract_fields(timing_section(msg), keys)
                    col.add_if(fields, path, lineno, h,
                               {"marshal+writeFile": "storage.put_block_marshal",
                                "marshal": "storage.put_block_marshal",
                                "writeFile": "storage.put_block_write_file",
                                "writeCache": "storage.put_block_write_cache",
                                "total": "storage.put_block_total",
                                "writeBatchChan": "storage.put_block_writekvdb",
                                "writeKvDB": "storage.put_block_writekvdb"})
                    col.add("storage.put_block_mode_quick" if mode == "quick"
                            else "storage.put_block_mode_common", 1, path, lineno, h)

                mcm = PAT_COMMIT.search(msg)
                if mcm:
                    h = int(mcm.group(1))
                    fields = extract_fields(timing_section(msg),
                                            ["check", "db", "ss", "conf", "pool",
                                             "pubConEvent", "filter", "other",
                                             "total", "interval"])
                    interval = fields.get("interval")
                    if interval is not None:
                        # v2.4.0 emits an absolute epoch-ms value for the first
                        # commit (`interval:1785157497241`) and relative ms later.
                        if interval >= 1e11:
                            if last_absolute_interval is not None:
                                fields["interval"] = round(interval - last_absolute_interval, 3)
                            else:
                                fields.pop("interval")
                            last_absolute_interval = interval
                    col.add_if(fields, path, lineno, h,
                               {"db": "core.commit_db", "total": "core.commit_total",
                                "interval": "core.commit_interval",
                                "check": "core.commit_check",
                                "pubConEvent": "core.commit_pubcon_event"})
                    if ts_ms is not None:
                        commit_times.setdefault(h, {})[node] = ts_ms

                if PAT_PROPOSER_ROLE.search(msg):
                    proposer_rounds.add(int(PAT_PROPOSER_ROLE.search(msg).group(2)))

    rounds_by_height = {h: {n: sorted(v) for n, v in per.items()}
                        for h, per in rounds_by_height.items()}
    nodes = sorted({node_id(f) for f in files})
    # per-height node coverage (a height is "common" when every node saw it)
    height_nodes: Dict[int, List[str]] = {}
    for h, per in commit_times.items():
        height_nodes[h] = sorted(per)
    for h, per in block_hashes.items():
        height_nodes.setdefault(h, sorted(set(height_nodes.get(h, [])) | set(per)))
    hash_mismatch = []
    for h, per in sorted(block_hashes.items()):
        if len(set(per.values())) > 1:
            hash_mismatch.append(h)

    # ---- log continuity (gap = no line emitted by that process) ------------
    log_gaps: Dict[str, Dict] = {}
    for n, lst in node_ts.items():
        best = (0.0, None, None)
        for (ta, sa), (tb, sb) in zip(lst, lst[1:]):
            if tb - ta > best[0]:
                best = (tb - ta, sa, sb)
        log_gaps[n] = {"max_gap_ms": round(best[0], 3), "from": best[1], "to": best[2]}
    # A gap in the union of all nodes means EVERY node was silent in that window.
    all_node_silence = None
    if len(all_ts) > 1:
        ordered = sorted(all_ts, key=lambda x: x[0])
        best = (0.0, None, None, None, None)
        for (ta, sa, na), (tb, sb, nb) in zip(ordered, ordered[1:]):
            if tb - ta > best[0]:
                best = (tb - ta, sa, na, sb, nb)
        all_node_silence = {"ms": round(best[0], 3), "from": best[1],
                            "from_node": best[2], "to": best[3], "to_node": best[4]}

    meta = {
        "files": files,
        "nodes": nodes,
        "heights": sorted(heights_seen),
        "proposer_rounds": sorted(proposer_rounds),
        "parse_errors": parse_errors,
        "commit_times": commit_times,
        "block_hashes": {h: dict(sorted(per.items())) for h, per in sorted(block_hashes.items())},
        "hash_mismatch_heights": hash_mismatch,
        "put_block": {h: dict(sorted(per.items())) for h, per in sorted(put_block.items())},
        "rounds_by_height": {h: per for h, per in sorted(rounds_by_height.items())},
        "proposers": {h: n for h, n in sorted(proposers.items())},
        "time_window": {n: window.get(n, [None, None]) for n in nodes},
        "height_nodes": {h: v for h, v in sorted(height_nodes.items())},
        "log_gaps": log_gaps,
        "all_node_silence": all_node_silence,
    }
    return col, meta


# ---------------------------------------------------------------------------
# Metric store
# ---------------------------------------------------------------------------

def p50(values: List[float]) -> Optional[float]:
    if not values:
        return None
    return round(statistics.median(values), 4)


def p95(values: List[float]) -> Optional[float]:
    if not values:
        return None
    vals = sorted(values)
    idx = min(int(round((len(vals) - 1) * 0.95)), len(vals) - 1)
    return round(vals[idx], 4)


class MetricStore:
    def __init__(self) -> None:
        self.data: Dict[str, Dict] = {}

    def put(self, name: str, value, unit: str, cls: str, source: str,
            evidence: Optional[str] = None, derivation: Optional[str] = None) -> None:
        if value is None:
            return
        self.data[name] = {"value": value, "unit": unit, "class": cls,
                           "source": source, "evidence": evidence,
                           "derivation": derivation}

    def values(self) -> Dict[str, float]:
        out = {}
        for k, v in self.data.items():
            if isinstance(v.get("value"), (int, float)):
                out[k] = float(v["value"])
        return out

    def finalize_log_series(self, col: LogCollector, cls: str) -> None:
        """All chain-emitted timing fields are milliseconds -> `<name>_p50_ms`."""
        for metric, vals in col.series.items():
            ev = col.evidence.get(metric) or {}
            self.put(metric + "_p50_ms", p50(vals), "ms", cls,
                     source=ev.get("first") or "system.log",
                     evidence=f"n={len(vals)}; first={ev.get('first')}")
            self.put(metric + "_p95_ms", p95(vals), "ms", cls,
                     source=ev.get("first") or "system.log",
                     evidence=f"n={len(vals)}")
            # max matters: a single pathological block/transaction is invisible in
            # the median and is often the real bottleneck.
            self.put(metric + "_max_ms", max(vals), "ms", cls,
                     source=ev.get("first") or "system.log",
                     evidence=f"n={len(vals)}")


# ---------------------------------------------------------------------------
# Rule evaluation (restricted expression)
# ---------------------------------------------------------------------------

ALLOWED_NODES = (ast.Expression, ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.Not,
                 ast.USub, ast.UAdd, ast.Compare, ast.Lt, ast.LtE, ast.Gt, ast.GtE,
                 ast.Eq, ast.NotEq, ast.BinOp, ast.Add, ast.Sub, ast.Mult, ast.Div,
                 ast.Mod, ast.Name, ast.Load, ast.Constant, ast.Call, ast.IfExp,
                 ast.Attribute, ast.Tuple)
ALLOWED_FUNCS = {"min": min, "max": max, "abs": abs, "round": round}
CMP_OPS = {ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
           ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
           ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b}
BIN_OPS = {ast.Add: lambda a, b: a + b, ast.Sub: lambda a, b: a - b,
           ast.Mult: lambda a, b: a * b,
           ast.Div: lambda a, b: a / b if b else 0.0,
           ast.Mod: lambda a, b: a % b if b else 0.0}


def _dotted(node) -> Optional[str]:
    """Resolve `a.b_c` (parsed as Attribute(Name(a), 'b_c')) to a metric name."""
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value)
        return f"{base}.{node.attr}" if base else None
    return None


def _eval_node(node, values: Dict[str, float]):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, (ast.Name, ast.Attribute)):
        name = _dotted(node)
        if name not in values:
            raise KeyError(f"metric not available: {name}")
        return values[name]
    if isinstance(node, ast.BoolOp):
        vals = [_eval_node(v, values) for v in node.values]
        return all(vals) if isinstance(node.op, ast.And) else any(vals)
    if isinstance(node, ast.UnaryOp):
        val = _eval_node(node.operand, values)
        if isinstance(node.op, ast.Not):
            return not val
        return -val if isinstance(node.op, ast.USub) else +val
    if isinstance(node, ast.Compare):
        left = _eval_node(node.left, values)
        for op, comp in zip(node.ops, node.comparators):
            right = _eval_node(comp, values)
            if not CMP_OPS[type(op)](left, right):
                return False
            left = right
        return True
    if isinstance(node, ast.BinOp):
        return BIN_OPS[type(node.op)](_eval_node(node.left, values),
                                      _eval_node(node.right, values))
    if isinstance(node, ast.IfExp):
        return (_eval_node(node.body, values) if _eval_node(node.test, values)
                else _eval_node(node.orelse, values))
    if isinstance(node, ast.Call):
        fn = node.func
        if not isinstance(fn, ast.Name) or fn.id not in ALLOWED_FUNCS:
            raise ValueError("only min/max/abs/round calls are allowed")
        return ALLOWED_FUNCS[fn.id](*[_eval_node(a, values) for a in node.args])
    if isinstance(node, ast.Tuple):
        return tuple(_eval_node(e, values) for e in node.elts)
    raise ValueError(f"disallowed expression node: {type(node).__name__}")


def eval_condition(expr: str, values: Dict[str, float]):
    tree = ast.parse(expr, mode="eval")
    for node in ast.walk(tree):
        if not isinstance(node, ALLOWED_NODES):
            raise ValueError(f"disallowed expression node: {type(node).__name__}")
    return _eval_node(tree.body, values)


# ---------------------------------------------------------------------------
# Config parsing (background context only, never a measurement)
# ---------------------------------------------------------------------------

def walk_find(obj, names: List[str], path: str = "") -> Dict[str, object]:
    found = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            here = f"{path}.{k}" if path else str(k)
            if k in names and isinstance(v, (int, float, str, bool)):
                found[here] = v
            found.update(walk_find(v, names, here))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found.update(walk_find(v, names, f"{path}[{i}]"))
    return found


def _leaf(data, *path):
    cur = data
    for key in path:
        if not isinstance(cur, dict) or key not in cur:
            return None
        cur = cur[key]
    return cur


def parse_config(path: Optional[str], chain_path: Optional[str] = None) -> Dict:
    """Read node config (`chainmaker.yml`) + optional chain config (`bc1.yml`).

    Values are CONFIG facts (deployment intent), never measurements. Rules may
    compare them with measured values, but a config value alone proves nothing.
    """
    out: Dict = {"path": None, "chain_path": None, "values": {}, "raw_keys": {},
                 "errors": []}
    if not path and not chain_path:
        return {}

    node_cfg = {}
    if path:
        if not os.path.isfile(path):
            out["errors"].append(f"config not found: {path}")
        else:
            try:
                node_cfg = load_yaml(path) or {}
                out["path"] = os.path.abspath(path)
            except Exception as exc:  # noqa: BLE001
                out["errors"].append(f"config parse failed: {exc}")

    chain_cfg = {}
    if chain_path:
        if not os.path.isfile(chain_path):
            out["errors"].append(f"chain config not found: {chain_path}")
        else:
            try:
                chain_cfg = load_yaml(chain_path) or {}
                out["chain_path"] = os.path.abspath(chain_path)
            except Exception as exc:  # noqa: BLE001
                out["errors"].append(f"chain config parse failed: {exc}")

    if not out["path"] and not out["chain_path"]:
        return {"_error": "; ".join(out["errors"]) or "config unreadable"}

    values: Dict[str, object] = {}
    if chain_cfg:
        if chain_cfg.get("chain_id") is not None:
            values["config.chain_id"] = str(chain_cfg["chain_id"])
        block = chain_cfg.get("block") or {}
        if isinstance(block, dict):
            if block.get("block_interval") is not None:
                values["config.block_interval_ms"] = block["block_interval"]
            if block.get("block_tx_capacity") is not None:
                values["config.block_tx_capacity"] = block["block_tx_capacity"]
        cons = chain_cfg.get("consensus") or {}
        if isinstance(cons, dict) and cons.get("type") is not None:
            values["config.consensus_type_id"] = cons["type"]
    if node_cfg:
        txpool = node_cfg.get("txpool") or {}
        if isinstance(txpool, dict):
            if txpool.get("pool_type") is not None:
                values["config.txpool_pool_type"] = str(txpool["pool_type"])
            if txpool.get("max_txpool_size") is not None:
                values["config.txpool_max_size"] = txpool["max_txpool_size"]
            if txpool.get("batch_max_size") is not None:
                values["config.txpool_batch_max_size"] = txpool["batch_max_size"]
        storage = node_cfg.get("storage") or {}
        providers = {str(v) for k, v in walk_find(storage, ["provider"]).items()}
        # storage also nests cache providers (slru/bigcache) and commented sql
        # examples; the DB engine is what matters here.
        for preferred in ("leveldb", "rocksdb", "badgerdb", "tikvdb", "sql"):
            if preferred in providers:
                values["config.storage_provider"] = preferred
                break
        else:
            if providers:
                values["config.storage_provider"] = "/".join(sorted(providers))
        cons = node_cfg.get("consensus") or {}
        if isinstance(cons, dict) and "type" in cons:
            values.setdefault("config.consensus_type_id", cons["type"])

    out["values"] = values
    out["raw_keys"] = walk_find(node_cfg or chain_cfg,
                                ["pool_size", "batch_max_size", "max_tx_count",
                                 "consensus_type", "type", "store_path", "db_prefix",
                                 "provider", "runtime_type", "timeout", "block_interval",
                                 "tx_capacity"])
    return out


# ---------------------------------------------------------------------------
# Diagnosis
# ---------------------------------------------------------------------------

def load_analysis(args) -> Tuple[Optional[Dict], List[str]]:
    warnings: List[str] = []
    if args.analysis:
        with open(args.analysis, encoding="utf-8") as f:
            return json.load(f), warnings
    if args.profile:
        sys.path.insert(0, HERE)
        import analyze as analyze_mod  # noqa: PLC0415
        artifacts = analyze_mod.collect_artifacts(
            os.path.dirname(os.path.abspath(args.profile)))
        if "profile" not in artifacts:
            raise FileNotFoundError(f"profile.json not found: {args.profile}")
        artifacts.setdefault("paths", {})["profile"] = os.path.abspath(args.profile)
        label = args.label or "profile"
        return analyze_mod.build_analysis(artifacts["profile"], artifacts, label), warnings
    if args.wasm:
        warnings.append("analyze.py was invoked because --wasm was given without "
                        "--analysis/--profile.")
        cmd = [sys.executable, os.path.join(HERE, "analyze.py"),
               "--wasm", args.wasm, "--mode", args.mode,
               "--samples", str(args.samples), "--warmup", str(args.warmup),
               "--trace-mode", args.trace_mode,
               "--output", os.path.join(os.path.abspath(args.output), "analysis")]
        if args.method:
            cmd += ["--method", args.method]
        import subprocess  # noqa: PLC0415
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=3600)
        sys.stderr.write(proc.stdout + proc.stderr)
        p = os.path.join(os.path.abspath(args.output), "analysis", "analysis.json")
        if os.path.isfile(p):
            with open(p, encoding="utf-8") as f:
                return json.load(f), warnings
        raise FileNotFoundError("analyze.py produced no analysis.json")
    return None, warnings


def collect_metrics(analysis: Optional[Dict], logs: Optional[LogCollector],
                    log_meta: Optional[Dict], simulated: bool,
                    config: Optional[Dict] = None) -> MetricStore:
    store = MetricStore()
    log_cls = "SIMULATED" if simulated else "LOG_PARSED"

    if analysis:
        for name, m in (analysis.get("metrics") or {}).items():
            if isinstance(m, dict) and isinstance(m.get("value"), (int, float)):
                store.put(name, m["value"], m.get("unit", ""), m.get("class", "MEASURED"),
                          source=m.get("evidence") or "analysis.json",
                          evidence=m.get("evidence"), derivation=m.get("derivation"))

    if config and config.get("values"):
        src = config.get("path") or config.get("chain_path") or "config"
        for name, value in config["values"].items():
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                continue
            store.put(name, float(value), "ms" if name.endswith("_ms") else "",
                      "CONFIG", source=rel_path(src),
                      evidence="配置值（部署意图），不是测量值")

    if logs:
        store.finalize_log_series(logs, log_cls)
        # derived log ratios
        def v(name):
            return (store.data.get(name) or {}).get("value")

        tf, tt = v("txpool.fetch_p50_ms"), v("txpool.total_p50_ms")
        if tf is not None and tt:
            store.put("txpool.fetch_share", round(tf / tt, 4), "ratio", log_cls,
                      "derived: txpool.fetch_p50_ms / txpool.total_p50_ms",
                      evidence=(store.data.get("txpool.fetch_p50_ms") or {}).get("evidence"))
        kv, pt = v("storage.put_block_writekvdb_p50_ms"), v("storage.put_block_total_p50_ms")
        if kv is not None and pt:
            store.put("storage.put_block_writekvdb_share", round(kv / pt, 4), "ratio",
                      log_cls, "derived: writeKvDB / put block total",
                      evidence=(store.data.get("storage.put_block_writekvdb_p50_ms")
                                or {}).get("evidence"))
        wl, ptotal = v("consensus.wal_save_p50_ms"), v("consensus.wal_total_p50_ms")
        if wl is not None and ptotal:
            store.put("consensus.wal_save_share", round(wl / ptotal, 4), "ratio", log_cls,
                      "derived: saveWal / WAL total")

        intervals = logs.series.get("core.commit_interval") or []
        if intervals:
            mean = statistics.mean(intervals)
            cv = (statistics.pstdev(intervals) / mean) if mean else None
            store.put("network.block_interval_samples", len(intervals), "count", log_cls,
                      "count of parsed 'commit block [H' interval values")
            store.put("network.block_interval_cv", round(cv, 4) if cv is not None else None,
                      "ratio", log_cls, "derived: stdev(commit interval) / mean",
                      evidence=(store.data.get("core.commit_interval_p50_ms")
                                or {}).get("evidence"))

        commit_times = (log_meta or {}).get("commit_times") or {}
        skews = []
        for h, per_node in commit_times.items():
            if len(per_node) >= 2:
                ts = list(per_node.values())
                skews.append(max(ts) - min(ts))
        if skews:
            ev_txt = f"per-height commit-time span across {len(commit_times)} heights"
            store.put("network.commit_skew_p50_ms", p50(skews), "ms", log_cls,
                      "derived: per-height max-min commit timestamp across nodes",
                      evidence=ev_txt)
            store.put("network.commit_skew_p95_ms", p95(skews), "ms", log_cls,
                      "derived: per-height max-min commit timestamp across nodes",
                      evidence=ev_txt)
        nodes = (log_meta or {}).get("nodes") or []
        if nodes:
            store.put("network.nodes_observed", len(nodes), "count", log_cls,
                      f"files: {', '.join(nodes)}")
            store.put("log.heights_observed", len((log_meta or {}).get("heights") or []),
                      "count", log_cls, "distinct heights with 'attempt enter new height'")
            store.put("log.nonzero_rounds", len([r for r in
                                                 (log_meta or {}).get("proposer_rounds") or []
                                                 if r > 0]), "count", log_cls,
                      "distinct non-zero TBFT rounds seen")

        # --- log continuity: silent windows that chain-side timers span ------
        gaps = (log_meta or {}).get("log_gaps") or {}
        if gaps:
            worst_node, worst = max(gaps.items(), key=lambda kv: kv[1]["max_gap_ms"])
            store.put("log.node_max_gap_ms", worst["max_gap_ms"], "ms", log_cls,
                      "max gap between consecutive timestamped lines of a single node",
                      evidence=f"{worst_node}: {worst['from']} -> {worst['to']}")
        sil = (log_meta or {}).get("all_node_silence")
        if sil and sil.get("from"):
            store.put("log.all_node_silence_ms", sil["ms"], "ms", log_cls,
                      "longest window with no log line from ANY node "
                      "(gap in the union of all timestamps)",
                      evidence=f"{sil['from']} ({sil['from_node']}) -> "
                               f"{sil['to']} ({sil['to_node']})")

        # --- round classification: normal (round 0) vs timeout re-proposal ----
        rounds_by_height = (log_meta or {}).get("rounds_by_height") or {}
        round_pairs = 0
        timeout_pairs = 0
        for h, per_node in rounds_by_height.items():
            for node, rnds in per_node.items():
                round_pairs += 1
                if any(r > 0 for r in rnds):
                    timeout_pairs += 1
        if round_pairs:
            store.put("consensus.round_pairs", round_pairs, "count", log_cls,
                      "distinct (height,node) consensus-cost entries with a round id")
            store.put("consensus.timeout_round_pairs", timeout_pairs, "count", log_cls,
                      "same entries whose max round > 0 (re-proposal after timeout)")
            store.put("consensus.timeout_round_ratio",
                      round(timeout_pairs / round_pairs, 4), "ratio", log_cls,
                      "derived: timeout_round_pairs / round_pairs")

        # --- per-invocation execution tail: blocked vs compute -----------------
        tx_vals = logs.series.get("vm.tx_exec") or []
        if tx_vals:
            over = [v for v in tx_vals if v >= 60_000]
            store.put("vm.tx_exec_over_60s", len(over), "count", log_cls,
                      "WASMER invocations whose executionTime >= 60 s")
            store.put("vm.tx_exec_over_60s_ratio",
                      round(len(over) / len(tx_vals), 4), "ratio", log_cls,
                      "derived: invocations >=60 s / all WASMER invocations")

        # --- block level facts (txs / bytes per height, identical across nodes)
        put_block = (log_meta or {}).get("put_block") or {}
        tx_counts = []
        byte_counts = []
        for h, per_node in put_block.items():
            vals = list(per_node.values())
            if vals:
                tx_counts.append(max(v["txs"] for v in vals))
                byte_counts.append(max(v["bytes"] for v in vals))
        if tx_counts:
            store.put("block.txs_max", max(tx_counts), "count", log_cls,
                      "max txs in one block from 'put block[H] ... (txs:N, bytes:B)'")
            store.put("block.txs_p50", p50(tx_counts), "count", log_cls,
                      "P50 of per-height max txs per block")
            store.put("block.txs_total", sum(tx_counts), "count", log_cls,
                      "sum of per-height max txs per block")
            store.put("block.bytes_max", max(byte_counts), "bytes", log_cls,
                      "max block size from 'put block[H] ... (txs:N, bytes:B)'")
            store.put("log.blocks_observed", len(tx_counts), "count", log_cls,
                      "distinct heights with a 'put block' line")

        # heights seen by every node (same run / same chain only)
        height_nodes = (log_meta or {}).get("height_nodes") or {}
        if height_nodes and nodes:
            common = [h for h, ns in height_nodes.items() if len(set(ns)) == len(nodes)]
            store.put("log.common_heights", len(common), "count", log_cls,
                      f"heights observed on all {len(nodes)} nodes")

        def vv(name):
            return (store.data.get(name) or {}).get("value")

        # proposer VM stage vs the block interval it should explain
        pvm = vv("core.proposer_vm_max_ms")
        civ = vv("core.commit_interval_max_ms")
        if pvm is not None and civ:
            store.put("core.proposer_vm_to_interval_ratio", round(pvm / civ, 4), "ratio",
                      log_cls, "derived: max(proposer vm) / max(commit interval)",
                      evidence="worst block in the capture")
        vvm = vv("core.verify_vm_max_ms")
        if vvm is not None and pvm:
            store.put("core.proposer_to_verify_vm_ratio", round(pvm / vvm, 4), "ratio",
                      log_cls, "derived: proposer vm max / follower verify vm max")
        sil_ms = vv("log.all_node_silence_ms")
        if sil_ms and civ:
            store.put("log.silence_to_interval_ratio", round(sil_ms / civ, 4), "ratio",
                      log_cls,
                      "derived: all-node log silence / max commit interval "
                      "(1.0 means the silence covers the whole slowest interval)")

        # config-aware ratios (CONFIG values are intent, ratios only compare intent
        # with what the chain actually reported)
        cfg_bic = vv("config.block_interval_ms")
        if civ and cfg_bic:
            store.put("core.commit_interval_to_config_ratio", round(civ / cfg_bic, 4),
                      "ratio", log_cls,
                      "derived: max(commit interval) / config.block_interval_ms")
        cfg_cap = vv("config.block_tx_capacity")
        if tx_counts and cfg_cap:
            store.put("block.txs_to_capacity_ratio",
                      round(max(tx_counts) / cfg_cap, 4), "ratio", log_cls,
                      "derived: block.txs_max / config.block_tx_capacity")
    return store


# Metrics worth a per-node column in the report (chain-emitted timings only).
PER_NODE_METRICS = [
    ("consensus.proposal", "ms"), ("consensus.prevote", "ms"),
    ("consensus.precommit", "ms"), ("core.proposer_vm", "ms"),
    ("core.proposer_total", "ms"), ("core.verify_vm", "ms"),
    ("core.verify_total", "ms"), ("storage.put_block_total", "ms"),
    ("core.commit_db", "ms"), ("core.commit_total", "ms"),
    ("core.commit_interval", "ms"), ("txpool.total", "ms"),
    ("vm.tx_exec", "ms"),
]


def per_node_summary(logs: LogCollector, meta: Dict) -> Dict:
    """Per-node view of the SAME capture (never merged across experiments)."""
    out: Dict[str, Dict] = {}
    for node in meta.get("nodes") or []:
        series = logs.node_series.get(node) or {}
        row: Dict = {"metrics": {}, "commit_times": {}, "block_hashes": {},
                     "rounds": {}}
        for key, unit in PER_NODE_METRICS:
            vals = series.get(key) or []
            if not vals:
                continue
            row["metrics"][key] = {"n": len(vals), "p50": p50(vals),
                                   "p95": p95(vals), "max": max(vals), "unit": unit}
            if key == "vm.tx_exec":
                row["metrics"][key]["over_60s"] = sum(1 for v in vals if v >= 60_000)
        for h, per in (meta.get("commit_times") or {}).items():
            if node in per:
                row["commit_times"][str(h)] = per[node]
        for h, per in (meta.get("block_hashes") or {}).items():
            if node in per:
                row["block_hashes"][str(h)] = per[node]
        for h, per in (meta.get("rounds_by_height") or {}).items():
            if node in per:
                row["rounds"][str(h)] = per[node]
        out[node] = row
    return out


def evaluate_rules(rules: Dict, store: MetricStore) -> List[Dict]:
    values = store.values()
    results = []
    for rule in rules.get("rules", []):
        requires = rule.get("requires") or []
        missing = [m for m in requires if m not in values]
        base = {
            "id": rule.get("id"),
            "title": rule.get("title"),
            "category": rule.get("category"),
            "severity": rule.get("severity", "medium"),
            "priority": rule.get("priority", 5),
            "fact_class": rule.get("fact_class", "CONFIRMED_FACT"),
            "requires": requires,
            "condition": rule.get("condition"),
            "bottleneck_type": rule.get("bottleneck_type"),
            "evidence_source": rule.get("evidence_source"),
            "on_missing": rule.get("on_missing"),
            "fact_scope": rule.get("fact_scope"),
            "root_cause_hypotheses": rule.get("root_cause_hypotheses") or [],
            "probable_causes": rule.get("probable_causes") or [],
            "recommendations": rule.get("recommendations") or [],
            "verification_steps": rule.get("verification_steps") or [],
        }
        if missing:
            base.update({"status": "MISSING_EVIDENCE", "missing": missing,
                         "metrics": {}})
            results.append(base)
            continue
        used = {m: values[m] for m in requires}
        try:
            passed = bool(eval_condition(rule["condition"], used))
        except Exception as exc:  # noqa: BLE001
            base.update({"status": "ERROR", "error": f"{type(exc).__name__}: {exc}",
                         "metrics": used})
            results.append(base)
            continue
        base.update({"status": "TRIGGERED" if passed else "NOT_TRIGGERED",
                     "metrics": used, "missing": []})
        results.append(base)
    return results


def facts_from_rules(results: List[Dict], store: MetricStore) -> List[Dict]:
    facts = []
    for r in results:
        if r["status"] != "TRIGGERED":
            continue
        facts.append({
            "rule_id": r["id"],
            "classification": r["fact_class"],
            "severity": r["severity"],
            "priority": r["priority"],
            "category": r["category"],
            "title": r["title"],
            "bottleneck_type": r["bottleneck_type"],
            "evidence_class": store.data.get(r["requires"][0], {}).get("class", "UNKNOWN")
            if r["requires"] else "UNKNOWN",
            "fact_scope": r.get("fact_scope"),
            "root_cause_hypotheses": r.get("root_cause_hypotheses") or [],
            "metrics_used": {k: {"value": v,
                                 "unit": store.data[k].get("unit"),
                                 "class": store.data[k].get("class"),
                                 "evidence": store.data[k].get("evidence")}
                             for k, v in r["metrics"].items()},
            "evidence_source": r["evidence_source"],
            "probable_causes": r["probable_causes"],
            "recommendations": r["recommendations"],
            "verification_steps": r["verification_steps"],
        })
    facts.sort(key=lambda f: (SEVERITY_RANK.get(f["severity"], 9),
                              f["priority"], f["rule_id"]))
    for i, f in enumerate(facts, 1):
        f["id"] = f"FACT-{i:02d}"
    return facts


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def fmt(value, unit=""):
    if value is None:
        return "—"
    if isinstance(value, float):
        if abs(value) >= 1000:
            return f"{value:,.0f}{unit}"
        if abs(value) >= 1:
            return f"{value:,.2f}{unit}"
        return f"{value:g}{unit}"
    if isinstance(value, int) and abs(value) >= 10000:
        return f"{value:,}{unit}"
    return f"{value}{unit}"


def write_report(path: str, diag: Dict) -> None:
    a = diag.get("analysis") or {}
    subject = (a.get("subject") or {})
    env = (a.get("environment") or {})
    logs = diag.get("log_summary") or {}
    cfg = diag.get("config") or {}
    facts = diag.get("facts") or []
    results = diag.get("rule_results") or []
    metrics = diag.get("metrics") or {}
    simulated = diag.get("simulated")
    L: List[str] = []

    L.append(f"# ChainMaker 性能诊断报告 — {diag.get('label')}")
    L.append("")
    if simulated:
        L.append("> **模拟数据声明（SIMULATED）**：本报告中的日志为人工构造的演示数据，"
                 "用于验证规则与流程，**不是**真实网络采集结果。所有事实的 "
                 "`evidence_class` 均为 `SIMULATED`。")
        L.append("")
    L.append("> 本报告由规则引擎生成（`rules/bottlenecks.yaml`）。所有数值均来自 "
             "`diagnosis.json` 的 `metrics`/`facts`；LLM 只能解释与组织文字，"
             "**不得改写数值、不得宣称优化已生效**。")
    L.append("")

    # 1
    L.append("## 1. 分析对象与环境")
    L.append("")
    L.append("| 项目 | 值 |")
    L.append("|---|---|")
    if subject:
        L.append(f"| 合约 | `{subject.get('wasm') or '—'}` |")
        L.append(f"| WASM SHA256 | `{subject.get('sha256') or '—'}` |")
        L.append(f"| 方法 / 模式 | {subject.get('method') or '—'} / {subject.get('mode') or '—'} |")
        L.append(f"| 动态状态 | {(a.get('dynamic_status') or '—')} |")
        L.append(f"| VM 模块 | {env.get('vm_module') or '—'} |")
        L.append(f"| libwasmer | {((env.get('libwasmer') or {}).get('sha256') or '—')} |")
        L.append(f"| trace 模式 | {env.get('trace_mode') or '—'} |")
    if logs:
        L.append(f"| 日志文件 | {len(logs.get('files') or [])} 个 |")
        L.append(f"| 节点数 | {len(logs.get('nodes') or [])} |")
        hs = logs.get("heights") or []
        L.append(f"| 进入高度范围 | {min(hs) if hs else '—'} – {max(hs) if hs else '—'} |")
        put = logs.get("put_block") or {}
        if put:
            L.append(f"| 已提交区块 | {len(put)} 个（高度 "
                     f"{min(int(h) for h in put)}–{max(int(h) for h in put)}） |")
        tw = logs.get("time_window") or {}
        starts = [w[0] for w in tw.values() if w and w[0]]
        ends = [w[1] for w in tw.values() if w and w[1]]
        if starts and ends:
            L.append(f"| 时间窗口 | {min(starts)} → {max(ends)}（各节点本地时钟） |")
        if logs.get("hash_mismatch_heights"):
            L.append(f"| 哈希冲突高度 | {logs['hash_mismatch_heights']} |")
        L.append(f"| TBFT 轮次（非 0） | {diag.get('summary', {}).get('nonzero_rounds', 0)} |")
    if cfg:
        L.append(f"| 配置文件 | `{cfg.get('path') or cfg.get('_error') or '—'}` |")
        if cfg.get("chain_path"):
            L.append(f"| 链配置（bc1.yml） | `{cfg['chain_path']}` |")
        vals = cfg.get("values") or {}
        if vals.get("config.chain_id"):
            L.append(f"| chain_id | `{vals['config.chain_id']}` |")
    L.append(f"| 数据性质 | {'SIMULATED（模拟）' if simulated else '真实采集/解析'} |")
    L.append("")

    # 1.1 per-node view of the SAME capture
    per_node = diag.get("per_node") or {}
    if per_node:
        L.append("### 1.1 每节点指标（同一次运行，链自身计时）")
        L.append("")
        L.append("| 节点 | Proposal P50 | Prevote P50 | Precommit P50 | proposer vm max | "
                 "verify vm P50 | put block P50 | commit db P50 | 单笔执行 P50 / max (n, ≥60s) |")
        L.append("|---|---:|---:|---:|---:|---:|---:|---:|---|")
        def pm(row, key, field="p50"):
            m = (row.get("metrics") or {}).get(key)
            return m.get(field) if m else None
        for node in sorted(per_node):
            row = per_node[node]
            tx = (row.get("metrics") or {}).get("vm.tx_exec") or {}
            L.append(
                f"| {node} | {fmt(pm(row, 'consensus.proposal'))} | "
                f"{fmt(pm(row, 'consensus.prevote'))} | "
                f"{fmt(pm(row, 'consensus.precommit'))} | "
                f"{fmt(pm(row, 'core.proposer_vm', 'max'))} | "
                f"{fmt(pm(row, 'core.verify_vm'))} | "
                f"{fmt(pm(row, 'storage.put_block_total'))} | "
                f"{fmt(pm(row, 'core.commit_db'))} | "
                f"{fmt(tx.get('p50'))} / {fmt(tx.get('max'))} "
                f"({tx.get('n', 0)}, {tx.get('over_60s', 0)}) |")
        L.append("")
        L.append("单位：ms。`proposer vm max` 只出现在当轮 proposer 节点；"
                 "`verify vm` 是从节点校验区块时的 VM 阶段。")
        L.append("")

        # block hash consistency (same run, same chain)
        hashes = logs.get("block_hashes") or {}
        if hashes:
            L.append("### 1.2 区块哈希与高度关联")
            L.append("")
            L.append("| 高度 | 哈希 | 覆盖节点数 | 一致 |")
            L.append("|---:|---|---:|---|")
            mism = set(logs.get("hash_mismatch_heights") or [])
            for h in sorted(hashes, key=lambda x: int(x)):
                per = hashes[h] or {}
                uniq = sorted(set(per.values()))
                L.append(f"| {h} | `{(uniq[0] if uniq else '—')[:24]}…` | {len(per)} | "
                         f"{'否' if int(h) in mism else '是'} |")
            L.append("")
            L.append("注：proposer 不校验自己出的块，因此每个高度的哈希覆盖节点数为 N-1 属正常；"
                     "覆盖数为 N-2 或哈希不一致才是数据缺口/分叉信号。")
            L.append("")

        # round classification
        rbh = logs.get("rounds_by_height") or {}
        if rbh:
            L.append("### 1.3 共识轮次分类（正常轮 vs 超时重提轮）")
            L.append("")
            L.append("| 高度 | proposer | 各节点最大轮次 | 分类 |")
            L.append("|---:|---|---|---|")
            proposers = logs.get("proposers") or {}
            for h in sorted(rbh, key=lambda x: int(x)):
                per = rbh[h] or {}
                detail = ", ".join(f"{n}={max(v) if v else '—'}" for n, v in sorted(per.items()))
                timeout = any(v and max(v) > 0 for v in per.values())
                L.append(f"| {h} | {proposers.get(h, '—')} | {detail} | "
                         f"{'超时重提' if timeout else '正常轮（round 0）'} |")
            L.append("")
            tpairs = (metrics.get("consensus.timeout_round_pairs") or {}).get("value", 0)
            pairs = (metrics.get("consensus.round_pairs") or {}).get("value", 0)
            L.append(f"超时重提 (height,node) 对数：{int(tpairs)} / {int(pairs)}。"
                     "超过 0 时 consensus 阶段 P50 会混合两类轮次，不能当作单轮延迟基线。")
            if any(len(per) < len(per_node) for per in rbh.values()):
                L.append("")
                L.append("注：表中缺少的节点表示该高度没有 `consensus cost` 行（降级为未观测，"
                         "不推断其轮次耗时）。")
            L.append("")

        # config vs observed
        vals = cfg.get("values") or {}
        if vals or logs.get("put_block"):
            L.append("### 1.4 配置值与实测对照（配置本身不是测量）")
            L.append("")
            L.append("| 项目 | 配置值 | 实测值 | 说明 |")
            L.append("|---|---:|---:|---|")
            def mv(name):
                return (metrics.get(name) or {}).get("value")
            if vals.get("config.block_interval_ms") is not None:
                L.append(f"| 出块间隔 | {fmt(vals['config.block_interval_ms'])} ms | "
                         f"{fmt(mv('core.commit_interval_max_ms'))} ms（最大） | "
                         f"比值 {fmt(mv('core.commit_interval_to_config_ratio'))} |")
            if vals.get("config.block_tx_capacity") is not None:
                L.append(f"| 单块交易上限 | {fmt(vals['config.block_tx_capacity'])} | "
                         f"{fmt(mv('block.txs_max'))}（单块最大） | "
                         f"占用 {fmt(mv('block.txs_to_capacity_ratio'))} |")
            if vals.get("config.txpool_pool_type"):
                L.append(f"| 交易池类型 / 上限 | {vals['config.txpool_pool_type']} / "
                         f"{fmt(vals.get('config.txpool_max_size'))} | "
                         f"取交易 P50 {fmt(mv('txpool.total_p50_ms'))} ms | "
                         "取交易耗时不等于池内排队深度 |")
            if vals.get("config.storage_provider"):
                L.append(f"| 状态库 | {vals['config.storage_provider']} | "
                         f"put block P50 {fmt(mv('storage.put_block_total_p50_ms'))} ms | "
                         "落盘耗时占比见 ST-* 规则 |")
            if vals.get("config.consensus_type_id") is not None:
                L.append(f"| 共识类型 id | {vals['config.consensus_type_id']} | "
                         f"轮次结构 TBFT（consensus cost） | 类型 id 与日志语义需人工核对 |")
            L.append("")
        # log continuity / silent windows (affects every chain-side timer)
        gaps = logs.get("log_gaps") or {}
        sil = logs.get("all_node_silence") or {}
        if gaps:
            L.append("### 1.5 日志连续性与全节点静默")
            L.append("")
            L.append("| 节点 | 最长无日志间隔 | 起 | 止 |")
            L.append("|---|---:|---|---|")
            for n in sorted(gaps):
                g = gaps[n] or {}
                L.append(f"| {n} | {fmt(g.get('max_gap_ms'))} ms | "
                         f"{g.get('from') or '—'} | {g.get('to') or '—'} |")
            L.append("")
            if sil.get("from"):
                L.append(f"全节点同时静默的最长窗口：**{fmt(sil.get('ms'))} ms**"
                         f"（{sil['from']} @{sil['from_node']} → "
                         f"{sil['to']} @{sil['to_node']}）。")
                ratio = (metrics.get("log.silence_to_interval_ratio") or {}).get("value")
                if ratio is not None:
                    L.append(f"静默窗口 / 最大出块间隔 = {fmt(ratio)}。")
                L.append("")
                L.append("说明：静默窗口只说明这段时间没有任何节点写日志——既可能是进程/主机卡住，"
                         "也可能是四个节点都在等同一个提案者（此时只有提案者无输出）。"
                         "**但任何跨越该窗口的链侧计时（vm / executionTime / interval）都包含这段等待**，"
                         "不能用于估算合约 CPU 成本；是否为主机级停顿需主机监控或外部心跳确认。")
                L.append("")
    if any(f["evidence_class"] == "MEASURED_INSTRUMENTED" for f in facts):
        L.append("**测量口径**：本报告中的动态阶段耗时来自 `MEASURED_INSTRUMENTED`"
                 "（trace 插桩）证据。此类数据只能支持阶段开销观察，"
                 "**不能**据此确定无扰动（trace-free）性能瓶颈；"
                 "阶段 P50 之间的比值也不是交易端到端耗时的占比。")
        L.append("")
    if env.get("trace_perturbation"):
        p = env["trace_perturbation"]
        L.append(f"**测量扰动披露**：{p.get('description', '')}")
        if env.get("instrumentation_reference_ms") is not None:
            L.append(f"同机 8 MiB SHA-256 参考耗时：**{env['instrumentation_reference_ms']} ms**"
                     "（独立实测，仅作参考下限，未从任何测量值中扣除）。")
        L.append("")

    # 2
    L.append("## 2. 性能瓶颈及优先级")
    L.append("")
    if not facts:
        L.append("_没有规则被触发。注意：这不等于「性能正常」，请结合第 8 节的缺失证据判断。_")
    else:
        L.append("| 优先级 | 事实 | 规则 | 类别 | 严重度 | 事实等级 | 关键指标 |")
        L.append("|---:|---|---|---|---|---|---|")
        for i, f in enumerate(facts, 1):
            key = ", ".join(f"{k}={fmt(v['value'])}" for k, v in f["metrics_used"].items())
            cat_name = (diag.get("category_names") or {}).get(f["category"], f["category"])
            L.append(f"| {i} | {f['id']} | {f['rule_id']} | {cat_name} | "
                     f"{f['severity']} | {f['classification']} | {key} |")
    L.append("")

    # 3
    L.append("## 3. 对应证据、指标、日志或函数")
    L.append("")
    for f in facts:
        L.append(f"### {f['id']} · {f['title']} ({f['rule_id']})")
        L.append("")
        L.append(f"- 证据类别：`{f['evidence_class']}`")
        L.append(f"- 规则条件：`{next((r['condition'] for r in results if r['id'] == f['rule_id']), '')}`")
        L.append(f"- 证据来源：{f['evidence_source']}")
        if f.get("fact_scope"):
            L.append(f"- 口径与边界：{f['fact_scope']}")
        L.append("")
        L.append("| 指标 | 值 | 单位 | 证据等级 | 证据位置 |")
        L.append("|---|---:|---|---|---|")
        for k, v in f["metrics_used"].items():
            L.append(f"| `{k}` | {fmt(v['value'])} | {v.get('unit') or ''} | "
                     f"{v.get('class')} | {v.get('evidence') or '—'} |")
        L.append("")
    if not facts:
        L.append("_无触发事实，无证据条目。_")
        L.append("")

    # 4
    L.append("## 4. 已确认事实与根因假设")
    L.append("")
    confirmed = [f for f in facts if f["classification"] == "CONFIRMED_FACT"]
    hypo = [f for f in facts if f["classification"] != "CONFIRMED_FACT"]
    L.append("### 4.1 已确认事实（CONFIRMED_FACT）")
    L.append("")
    if confirmed:
        for f in confirmed:
            caveat = ""
            if f["evidence_class"] == "MEASURED_INSTRUMENTED":
                caveat = ("　该证据为插桩测量，只能支持阶段开销观察，"
                          "不能据此确定无扰动性能瓶颈。")
            L.append(f"- **{f['id']} {f['title']}**：条件成立，指标来自"
                     f"`{f['evidence_class']}` 证据（见第 3 节）。{caveat}")
            if f.get("fact_scope"):
                L.append(f"  - 口径说明：{f['fact_scope']}")
    else:
        L.append("_无。_")
    L.append("")
    L.append("### 4.2 根因假设（HYPOTHESIS）")
    L.append("")
    root_causes = [(f, c) for f in facts
                   for c in (f.get("root_cause_hypotheses") or [])]
    if hypo:
        for f in hypo:
            L.append(f"- **{f['id']} {f['title']}**：指标已成立，但归因依赖未验证前提"
                     "（如跨节点时钟同步），需要第 7 节的实验确认。")
            for c in f["probable_causes"]:
                L.append(f"  - 可能原因：{c}")
    if root_causes:
        L.append("")
        L.append("以下根因候选**尚未经实验验证**，不得当作已确认结论：")
        L.append("")
        for f, c in root_causes:
            L.append(f"- `{f['id']}`（{f['rule_id']}）：{c}")
    if not hypo and not root_causes:
        L.append("_无。_")
    L.append("")
    L.append("### 4.3 未触发的可测规则")
    L.append("")
    not_triggered = [r for r in results if r["status"] == "NOT_TRIGGERED"]
    if not_triggered:
        L.append("以下规则指标齐全且条件不成立（属于「已测且未超标」，不是缺失证据）：")
        L.append("")
        for r in not_triggered:
            L.append(f"- `{r['id']}` {r['title']}：`{r['condition']}` → 未触发")
    else:
        L.append("_无（或缺少指标，见第 8 节）。_")
    L.append("")

    # 5
    L.append("## 5. 具体优化措施")
    L.append("")
    if facts:
        for f in facts:
            L.append(f"### {f['id']} · {f['bottleneck_type']}")
            L.append("")
            for i, rec in enumerate(f["recommendations"], 1):
                L.append(f"{i}. {rec}")
            L.append("")
    else:
        L.append("_无触发事实，无措施建议。_")
        L.append("")
    if cfg.get("raw_keys"):
        L.append("**配置背景（仅作上下文，不构成测量）**：" +
                 ", ".join(f"`{k}={v}`" for k, v in list(cfg["raw_keys"].items())[:12]))
        L.append("")

    # 6
    L.append("## 6. 优化风险")
    L.append("")
    risks = diag.get("risks") or []
    if risks:
        L.append("| 事实 | 风险 | 回滚/缓解 |")
        L.append("|---|---|---|")
        for r in risks:
            L.append(f"| {r['fact']} | {r['risk']} | {r['mitigation']} |")
    else:
        L.append("_无触发事实，无优化风险条目。_")
    L.append("")

    # 7
    L.append("## 7. 验证实验方案")
    L.append("")
    if facts:
        for f in facts:
            L.append(f"### {f['id']} · {f['rule_id']}")
            L.append("")
            for i, step in enumerate(f["verification_steps"], 1):
                L.append(f"{i}. {step}")
            L.append("")
    else:
        L.append("_无触发事实。_")
        L.append("")
    L.append("### 复现命令")
    L.append("")
    L.append("```bash")
    for cmd in diag.get("reproduce_commands") or []:
        L.append(cmd)
    L.append("```")
    L.append("")

    # 8
    L.append("## 8. 尚需补充的数据")
    L.append("")
    missing = diag.get("missing_evidence") or []
    if missing:
        L.append("| 规则 | 缺失指标 | 缺失处理 | 采集方式 |")
        L.append("|---|---|---|---|")
        for m in missing:
            L.append(f"| {m['rule_id']} | {', '.join(m['missing'])} | {m['on_missing']} | "
                     f"{m['how_to_collect']} |")
    else:
        L.append("_规则所需指标均已具备。_")
    L.append("")
    unsupported = (a.get("unsupported") or [])
    if unsupported:
        L.append("### 明确不支持的能力")
        L.append("")
        for u in unsupported:
            L.append(f"- {u}")
        L.append("")
    if (a.get("warnings") or []):
        L.append("### 分析告警")
        L.append("")
        for w in a["warnings"]:
            L.append(f"- {w}")
        L.append("")
    if (diag.get("warnings") or []):
        L.append("### 诊断告警")
        L.append("")
        for w in diag["warnings"]:
            L.append(f"- {w}")
        L.append("")

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(L) + "\n")


def build_risks(facts: List[Dict], rules: Dict) -> List[Dict]:
    cat_risks = {}
    for c in rules.get("categories", []):
        cat_risks[c.get("id")] = c.get("default_risks") or []
    out = []
    for f in facts:
        for item in cat_risks.get(f["category"], []):
            if isinstance(item, dict):
                out.append({"fact": f["id"], "risk": item.get("risk", ""),
                            "mitigation": item.get("mitigation", "")})
    if not out:
        for f in facts:
            out.append({"fact": f["id"],
                        "risk": "任何参数/算法变更都可能影响结果一致性或吞吐。",
                        "mitigation": "一次只改一个变量，保留原始 profile/日志，按第 7 节复测后再决定是否保留。"})
    return out


def main() -> int:
    ap = argparse.ArgumentParser(
        prog="doctor-diagnose",
        description="Evaluate ChainMaker bottleneck rules over logs/config/WASM "
                    "analysis and write diagnosis.json + report.md.")
    ap.add_argument("--analysis", help="analysis.json from analyze.py")
    ap.add_argument("--profile", help="cm_profiler profile.json (normalized on the fly)")
    ap.add_argument("--logs", nargs="+", default=None,
                    help="directories or files containing system.log* (read-only)")
    ap.add_argument("--config", default=None, help="chainmaker.yml (background context)")
    ap.add_argument("--chain-config", default=None,
                    help="chainconfig/bc1.yml (chain_id, block interval/capacity, consensus type)")
    ap.add_argument("--wasm", default=None, help="run analyze.py first for this WASM")
    ap.add_argument("--method", default=None)
    ap.add_argument("--mode", choices=["static", "runtime"], default="static")
    ap.add_argument("--samples", type=int, default=30)
    ap.add_argument("--warmup", type=int, default=3)
    ap.add_argument("--trace-mode", choices=["audit", "timing"], default="audit")
    ap.add_argument("--rules", default=DEFAULT_RULES)
    ap.add_argument("--simulated", action="store_true",
                    help="mark all log evidence as SIMULATED (demo fixtures)")
    ap.add_argument("--label", default=None)
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    outdir = os.path.abspath(args.output)
    os.makedirs(outdir, exist_ok=True)

    if not any([args.analysis, args.profile, args.wasm, args.logs]):
        print("ERROR: at least one evidence source is required "
              "(--analysis/--profile/--wasm/--logs)", file=sys.stderr)
        return 2

    try:
        rules = load_yaml(args.rules)
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: cannot load rules: {exc}", file=sys.stderr)
        return 1
    if not isinstance(rules, dict) or not rules.get("rules"):
        print("ERROR: rules file has no `rules` list", file=sys.stderr)
        return 1

    try:
        analysis, warns = load_analysis(args)
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    log_meta = None
    logs = None
    if args.logs:
        try:
            logs, log_meta = parse_logs(args.logs)
        except FileNotFoundError as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2

    config = parse_config(args.config, args.chain_config)
    store = collect_metrics(analysis, logs, log_meta, args.simulated, config)
    results = evaluate_rules(rules, store)
    facts = facts_from_rules(results, store)
    per_node = per_node_summary(logs, log_meta) if logs else {}

    missing = []
    for r in results:
        if r["status"] == "MISSING_EVIDENCE":
            missing.append({
                "rule_id": r["id"],
                "title": r["title"],
                "missing": r["missing"],
                "on_missing": r["on_missing"],
                "how_to_collect": ("采集 system.log（INFO 级 txpool/core/consensus/storage）"
                                   if r["category"] != "execution_bottleneck"
                                   else "运行 analyze.py --mode runtime（当前动态测量仅支持 bigNumCal；"
                                        "其它合约方法返回 UNSUPPORTED，不得用静态指令数代替）"),
            })
    errors = [r for r in results if r["status"] == "ERROR"]

    triggered = [r for r in results if r["status"] == "TRIGGERED"]
    by_cat = {}
    for cid in CATEGORY_ORDER:
        by_cat[cid] = {
            "triggered": sum(1 for f in facts if f["category"] == cid),
            "missing_evidence": sum(1 for m in missing
                                    if next((r for r in results
                                             if r["id"] == m["rule_id"]), {}).get("category") == cid),
        }

    label = args.label or ("simulated-multinode" if args.simulated else "chainmaker-diagnosis")
    if not args.label and analysis and (analysis.get("subject") or {}).get("wasm"):
        subj = analysis["subject"]
        label = (f"{os.path.basename(subj['wasm'])} · {subj.get('method') or 'static'}"
                 + ("（SIMULATED）" if args.simulated else ""))
    argv = [a for a in sys.argv[1:]]
    reproduce = ["python skills/chainmaker-performance-doctor/scripts/diagnose.py "
                 + " ".join(rel_path(a) if os.path.exists(a) else a for a in argv)]

    diag_warnings = []
    rounds = (log_meta or {}).get("proposer_rounds") or []
    if len(rounds) > 1:
        timeout_pairs = (store.data.get("consensus.timeout_round_pairs") or {}).get("value", 0)
        diag_warnings.append(
            f"检测到 TBFT 多轮次 {rounds}（超时重提 (height,node) 对={timeout_pairs}）："
            "consensus 阶段 P50 混合了正常轮与超时重提轮，不能当作单轮延迟基线。")
    if log_meta and len(log_meta["nodes"]) == 1:
        diag_warnings.append(
            "仅单节点日志：无法计算跨节点提交偏差，NW-001/NW-003 保持 MISSING_EVIDENCE。")
    if log_meta and log_meta.get("hash_mismatch_heights"):
        diag_warnings.append(
            "同一高度在不同节点出现不同区块哈希："
            f"{log_meta['hash_mismatch_heights']}，该日志集合不能当作同一条链的同一次运行。")

    diag = {
        "schema": SCHEMA,
        "generated_at": datetime.datetime.now().isoformat(timespec="seconds"),
        "label": label,
        "simulated": bool(args.simulated),
        "rules_file": os.path.abspath(args.rules),
        "category_names": {c.get("id"): c.get("name") for c in rules.get("categories", [])},
        "inputs": {
            "analysis": os.path.abspath(args.analysis) if args.analysis else None,
            "profile": os.path.abspath(args.profile) if args.profile else None,
            "logs": [os.path.abspath(p) for p in (args.logs or [])],
            "config": os.path.abspath(args.config) if args.config else None,
            "chain_config": os.path.abspath(args.chain_config) if args.chain_config else None,
        },
        "analysis": {
            "subject": (analysis or {}).get("subject"),
            "environment": (analysis or {}).get("environment"),
            "dynamic_status": ((analysis or {}).get("dynamic") or {}).get("status"),
            "unsupported": (analysis or {}).get("unsupported"),
            "warnings": (analysis or {}).get("warnings"),
        } if analysis else None,
        "log_summary": {
            "files": log_meta["files"],
            "nodes": log_meta["nodes"],
            "heights": log_meta["heights"],
            "proposer_rounds": log_meta["proposer_rounds"],
            "parse_errors": log_meta["parse_errors"],
            "block_hashes": log_meta.get("block_hashes"),
            "hash_mismatch_heights": log_meta.get("hash_mismatch_heights"),
            "rounds_by_height": log_meta.get("rounds_by_height"),
            "proposers": log_meta.get("proposers"),
            "time_window": log_meta.get("time_window"),
            "height_nodes": log_meta.get("height_nodes"),
            "put_block": log_meta.get("put_block"),
            "log_gaps": log_meta.get("log_gaps"),
            "all_node_silence": log_meta.get("all_node_silence"),
        } if log_meta else None,
        "per_node": per_node,
        "summary": {
            "nonzero_rounds": len([r for r in (log_meta or {}).get("proposer_rounds") or []
                                   if r > 0]),
            "rules_total": len(results),
            "triggered": len(triggered),
            "missing_evidence_rules": len(missing),
            "errors": len(errors),
            "by_category": by_cat,
        },
        "metrics": store.data,
        "rule_results": results,
        "facts": facts,
        "risks": build_risks(facts, rules),
        "missing_evidence": missing,
        "warnings": diag_warnings,
        "limitations": [
            "静态指令数不得换算为动态 CPU 耗时。",
            "动态 VM 阶段耗时（若提供 analysis.json）为 TRACE_INSTRUMENTED_NOT_BASELINE，不是无扰动基线。",
            "链内 'vm' / 'executionTime' 字段包含等待 VM 实例或排队的时间，不等于 guest 合约 CPU 时间。",
            "跨节点提交时间差不是网络传输延迟；未验证 NTP 时只能作为假设。",
            "日志静默窗口只说明该时段没有任何节点写日志，既可能是进程卡住，也可能是等提案者；"
            "跨越静默窗口的链侧计时（vm/executionTime/interval）不能用于估算合约 CPU 成本。",
            "样本数（n）已在指标中给出；n<5 时 P50/P95 只能描述这几个样本，不能当作典型值，"
            "由两个簇插值出的 P50 尤其不能代表常态。",
            "日志字段为链自身计时，单位按 Go Duration 或 ms 解析，未做二次时间戳推算。",
        ] + (["本报告使用模拟数据（SIMULATED），不得作为真实网络结论。"] if args.simulated else []),
        "reproduce_commands": reproduce,
        "config": config,
    }

    write_json(os.path.join(outdir, "diagnosis.json"), diag)
    write_report(os.path.join(outdir, "report.md"), diag)

    print(f"[doctor-diagnose] wrote {os.path.join(outdir, 'diagnosis.json')}")
    print(f"[doctor-diagnose] wrote {os.path.join(outdir, 'report.md')}")
    print(f"    rules={len(results)} triggered={len(triggered)} "
          f"missing_evidence={len(missing)} errors={len(errors)}")
    for f in facts:
        print(f"    [{f['severity'].upper()}] {f['rule_id']} {f['title']}")

    if errors:
        return 1
    if not analysis and not log_meta:
        return 8
    return 0


def write_json(path: str, payload) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2, ensure_ascii=False)


if __name__ == "__main__":
    sys.exit(main())
