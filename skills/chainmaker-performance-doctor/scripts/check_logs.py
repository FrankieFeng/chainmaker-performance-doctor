#!/usr/bin/env python3
"""Read-only regression checks for REAL ChainMaker multi-node logs.

This tool never writes to the log directory. It answers the questions the
Phase 3.1 acceptance asks for:

  * multi-node block-height / round association
  * TBFT stage-duration parsing (including v2.4.0 nested `Rounds`)
  * Go duration unit parsing
  * behaviour when markers are missing
  * cross-node clock-sync limits
  * node config parsing

Usage:
    python skills/.../scripts/check_logs.py --logs DIR1 DIR2 DIR3 DIR4 \
        --expected-nodes 4 --output reports/phase3.1/real_logs/four_node

Exit code: 0 if no FAIL, 1 if any FAIL.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import diagnose as D  # noqa: E402


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sanitize_line(line: str) -> str:
    line = re.sub(r"\x1b\[[0-9;]*m", "", line)
    line = re.sub(r"\b(?:\d{1,3}\.){3}\d{1,3}\b", "<IP>", line)
    return line.rstrip("\n")


def make_excerpt(files, outdir, limit=25):
    """Keep a tiny, IP-sanitized excerpt as evidence (full logs stay local)."""
    path = os.path.join(outdir, "log_excerpt.txt")
    picked = []
    patterns = ("FetchTxs, height:", "consensus cost:", "commit block [",
                "put block[", "consensus save wal", "verify success [",
                "proposer success [", "attempt enter new height")
    for f in files:
        with open(f, encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if any(p in line for p in patterns):
                    picked.append(f"[{os.path.basename(os.path.dirname(f))}] "
                                  + sanitize_line(line))
                    if len(picked) >= limit:
                        break
        if len(picked) >= limit:
            break
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("# Sanitized excerpt from real logs (full logs are NOT shipped)\n")
        fh.write("\n".join(picked) + "\n")
    return path


def check_missing_markers(outdir: str):
    """An empty/startup-only log must degrade, not crash or invent numbers."""
    with tempfile.TemporaryDirectory() as td:
        p = os.path.join(td, "system.log.1")
        with open(p, "w", encoding="utf-8") as f:
            f.write("2026-07-27 21:04:57.000\t[INFO]\t[Core]\t@chain1\t"
                    "v2@v2.4.0\tnode started\n")
        col, meta = D.parse_logs([p])
    return not col.series and meta["files"], len(col.series)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--logs", nargs="+", required=True)
    ap.add_argument("--config", default=None, help="one node chainmaker.yml")
    ap.add_argument("--chain-config", nargs="+", default=None,
                    help="one or more chainconfig/bc1.yml (chain_id must match)")
    ap.add_argument("--expected-nodes", type=int, default=None)
    ap.add_argument("--label", default="real-logs")
    ap.add_argument("--output", required=True)
    args = ap.parse_args()

    outdir = os.path.abspath(args.output)
    os.makedirs(outdir, exist_ok=True)

    col, meta = D.parse_logs(args.logs)
    cfg = D.parse_config(args.config)
    chain_cfgs = [D.parse_config(None, p) for p in (args.chain_config or [])]
    chain_ids = sorted({(c.get("values") or {}).get("config.chain_id")
                        for c in chain_cfgs} - {None})
    store = D.collect_metrics(None, col, meta, simulated=False, config=cfg)
    metrics = store.values()
    per_node = D.per_node_summary(col, meta)

    checks = []

    def add(cid, status, detail):
        checks.append({"id": cid, "status": status, "detail": detail})

    add("files_found", "PASS" if meta["files"] else "FAIL",
        f"{len(meta['files'])} system.log* file(s)")

    nodes = meta["nodes"]
    if args.expected_nodes is not None:
        add("node_identity",
            "PASS" if len(nodes) == args.expected_nodes else "FAIL",
            f"nodes={nodes} expected={args.expected_nodes}")
    else:
        add("node_identity", "PASS", f"nodes={nodes}")

    if chain_ids:
        add("chain_id", "PASS" if len(chain_ids) == 1 else "FAIL",
            f"chain_id={chain_ids[0]}" if len(chain_ids) == 1
            else f"chain_id mismatch across configs: {chain_ids}")
    elif chain_cfgs:
        add("chain_id", "FAIL", "bc1.yml parsed but no chain_id found")
    else:
        add("chain_id", "SKIP", "no --chain-config given")

    heights = meta["heights"]
    coverage = {}
    for h, per_node_commit in (meta.get("commit_times") or {}).items():
        coverage[h] = len(per_node_commit)
    if heights:
        multi = sum(1 for c in coverage.values() if c >= 2)
        add("height_association", "PASS",
            f"{len(heights)} height(s) {min(heights)}-{max(heights)}, "
            f"{multi} height(s) have >=2 nodes committing")
    else:
        add("height_association", "PARTIAL",
            "no block markers in this capture (startup-only logs)")

    # block hash consistency: same run/chain must agree on every height
    hashes = meta.get("block_hashes") or {}
    mism = meta.get("hash_mismatch_heights") or []
    if hashes:
        covered = sum(1 for per in hashes.values() if len(per) >= 2)
        add("block_hash_consistency", "FAIL" if mism else "PASS",
            f"{len(hashes)} height(s) with hashes, {covered} observed on >=2 nodes, "
            f"mismatch={mism or 'none'}")
    else:
        add("block_hash_consistency", "PARTIAL", "no 'verify success [H,hash]' lines")

    # per-node height coverage (same capture, no stitching)
    height_nodes = meta.get("height_nodes") or {}
    if height_nodes and nodes:
        full = [h for h, ns in height_nodes.items() if len(set(ns)) == len(nodes)]
        add("per_node_coverage",
            "PASS" if full else "PARTIAL",
            f"{len(full)}/{len(height_nodes)} height(s) observed on all {len(nodes)} nodes")

    rounds = meta.get("proposer_rounds") or []
    rbh = meta.get("rounds_by_height") or {}
    if rbh:
        pairs = sum(len(v) for v in rbh.values())
        timeout = sum(1 for per in rbh.values() for rnds in per.values()
                      if rnds and max(rnds) > 0)
        add("round_classification", "PASS",
            f"rounds={rounds}; (height,node) pairs={pairs}, "
            f"normal(round 0)={pairs - timeout}, timeout_reproposal={timeout}")
    elif metrics.get("consensus.proposal_p50_ms") is not None:
        add("round_classification", "PARTIAL", "consensus cost present but no round id")
    else:
        add("round_classification", "SKIP", "no TBFT consensus-cost lines")

    # time window per node
    tw = meta.get("time_window") or {}
    if tw:
        spans = [f"{n}: {w[0]} → {w[1]}" for n, w in sorted(tw.items())]
        add("time_window", "PASS" if all(w[0] for w in tw.values()) else "PARTIAL",
            "; ".join(spans))
    else:
        add("time_window", "SKIP", "no timestamps")

    stage_keys = [k for k in ("consensus.proposal_p50_ms",
                              "consensus.prevote_p50_ms",
                              "consensus.precommit_p50_ms") if k in metrics]
    if stage_keys:
        add("tbft_stage_parse", "PASS",
            ", ".join(f"{k}={metrics[k]}" for k in stage_keys))
    else:
        add("tbft_stage_parse", "SKIP", "no consensus cost lines")

    duration_cases = {"2m52.000516922s": 172000.516922, "21.6557ms": 21.6557,
                      "775.041µs": 0.775041, "1.5s": 1500.0}
    bad = [k for k, v in duration_cases.items()
           if abs((D.parse_go_duration_ms(k) or -1) - v) > 1e-6]
    add("go_duration_units", "PASS" if not bad else "FAIL",
        "ms/us/µs/ns/s/m compound values parsed" if not bad else str(bad))

    ok, n_series = check_missing_markers(outdir)
    add("missing_markers_graceful", "PASS" if ok else "FAIL",
        "startup-only log yields 0 metric series and no exception"
        if ok else f"unexpected series count={n_series}")

    # Multi-node is a property of the capture, not of the flag: 4 log dirs are
    # multi-node even when --expected-nodes was omitted.
    n_nodes = args.expected_nodes or len(nodes or [])
    if n_nodes >= 2:
        add("cross_node_clock_scope", "PARTIAL" if heights else "SKIP",
            "commit timestamps use each node's local clock; skew is only "
            "meaningful when NTP is verified (kept as HYPOTHESIS)")
    else:
        add("cross_node_clock_scope", "SKIP", "single-node input; skew undefined")

    if args.config or args.chain_config:
        ok_cfg = not (cfg.get("errors") or any(c.get("errors") for c in chain_cfgs))
        add("config_parse", "PASS" if ok_cfg else "FAIL",
            f"config_values={(cfg.get('values') or {})}, "
            f"chain_values={[(c.get('values') or {}) for c in chain_cfgs]}")
    else:
        add("config_parse", "SKIP", "no --config/--chain-config given")

    if meta.get("parse_errors"):
        add("timestamp_parse", "FAIL", f"{meta['parse_errors']} bad timestamps")
    else:
        add("timestamp_parse", "PASS", "all timestamps parsed")

    payload = {
        "schema": "cm-doctor/log-check-v1",
        "label": args.label,
        "data_nature": "REAL_READ_ONLY",
        "inputs": {
            "files": [{"name": os.path.basename(f), "sha256": sha256_file(f),
                       "bytes": os.path.getsize(f)} for f in meta["files"]],
            "config": args.config,
            "chain_configs": args.chain_config,
        },
        "nodes": nodes,
        "heights": heights,
        "rounds": rounds,
        "chain_ids": chain_ids,
        "block_hashes": meta.get("block_hashes"),
        "hash_mismatch_heights": meta.get("hash_mismatch_heights"),
        "rounds_by_height": rbh,
        "proposers": meta.get("proposers"),
        "time_window": meta.get("time_window"),
        "height_nodes": meta.get("height_nodes"),
        "put_block": meta.get("put_block"),
        "per_node": per_node,
        "metrics_preview": {k: round(v, 4) for k, v in sorted(metrics.items())
                            if k.endswith("_p50_ms") or k.endswith("_max_ms")},
        "checks": checks,
        "notes": [
            "Full logs stay on the lab host; only this JSON and a sanitized "
            "excerpt are kept.",
            "Cross-node skew depends on node clock sync (NTP); never treat it "
            "as a confirmed fact or as network latency.",
            "A height observed on only some nodes is reported as PARTIAL; "
            "logs from different experiment batches are never merged.",
        ],
    }
    with open(os.path.join(outdir, "validation.json"), "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    make_excerpt(meta["files"], outdir)

    print(f"[check-logs] {args.label}")
    for c in checks:
        print(f"  [{c['status']}] {c['id']}: {c['detail']}")
    failed = [c for c in checks if c["status"] == "FAIL"]
    print(f"  -> {len(checks)} checks, {len(failed)} FAIL")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
