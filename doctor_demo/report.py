"""Project existing Doctor artifacts into the offline report."""
import csv
import json
import math
import re
from pathlib import Path

ASSETS = Path(__file__).with_name("assets")
KINDS = ("diagnosis", "analysis", "profile", "opcode_distribution",
         "function_inventory", "timeline", "transactions")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def load_dataset(root, follow_analysis=True):
    sources = {}
    data = {}
    for kind in KINDS:
        name = f"{kind}.json"
        for path in (root / name, root / "raw_analysis" / name):
            if path.is_file():
                data[kind] = read_json(path)
                if not isinstance(data[kind], dict):
                    raise ValueError(f"{path}: expected a JSON object")
                sources[kind] = path.relative_to(root).as_posix()
                break
    # The Phase 3.2 combined diagnosis references a sibling analysis directory.
    link = (data.get("diagnosis", {}).get("inputs") or {}).get("analysis")
    if follow_analysis and link and "analysis" not in data:
        parts = str(link).replace(chr(92), "/").split("/")
        if len(parts) >= 2 and parts[-1] == "analysis.json" and parts[-2] not in ("", ".", ".."):
            sibling = root.parent / parts[-2]
            if sibling != root and (sibling / "analysis.json").is_file():
                linked = load_dataset(sibling, follow_analysis=False)
                declared = ((data["diagnosis"].get("analysis") or {}).get("subject") or {}).get("sha256")
                declared_analysis = data["diagnosis"].get("analysis") or {}
                linked_analysis = linked["analysis"]
                if (declared and declared == (linked_analysis.get("subject") or {}).get("sha256")
                        and declared_analysis.get("dynamic_status") == (linked_analysis.get("dynamic") or {}).get("status")):
                    for kind in KINDS:
                        if kind not in data and kind in linked and kind not in ("diagnosis", "transactions"):
                            data[kind] = linked[kind]
                            sources[kind] = f"../{sibling.name}/{linked['sources'][kind]}"
    if not data:
        raise ValueError(f"No Doctor artifacts in {root}")
    return data | {"name": root.name, "sources": sources}


def add_cvw_transactions(data, run):
    """Read CVW node_series.py's per-target results and verification summary."""
    diagnosis = data.get("diagnosis", {})
    inputs = diagnosis.get("inputs", {}).get("logs") or []
    if len(inputs) != 4 or any(
        f"/{run.name}/network/node" not in str(path).replace("\\", "/")
        or (Path(path).is_absolute() and Path(path).exists() and run not in Path(path).parents)
        for path in inputs
    ):
        raise ValueError("--cvw-run must match the four-node diagnosis log source")
    summary = read_json(run / "verification.json")
    fixture = read_json(run / "fixture.json")
    ids = {row["tx_id"] for row in fixture["targets"]}
    hashes = (diagnosis.get("log_summary") or {}).get("block_hashes") or {}
    rows = []
    with (run / "gas-per-tx.csv").open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            height = row["block_height"]
            if set((hashes.get(height) or {}).values()) != {row["block_hash"]}:
                raise ValueError(f"CVW receipt block {height} disagrees with the diagnostic logs")
            ms = float(row["client_to_ledger_ms"]) if row["client_to_ledger_ms"] else None
            rows.append({
                "tx_id": row["tx_id"], "block_height": int(row["block_height"]),
                "status": ("success" if row["semantic_ok"] == "True" else "failed"),
                "e2e_ms": ms if ms is not None and math.isfinite(ms) and ms >= 0 else None,
            })
    receipt_ids = {row["tx_id"] for row in rows}
    if not receipt_ids <= ids or len(receipt_ids) != len(rows) or len(ids) != summary["planned"]:
        raise ValueError("CVW transaction evidence does not match the fixture")
    data["transactions"] = {
        "contract": fixture["contract"], "method": fixture["method"],
        "requested": summary["planned"], "submitted": summary["submitted"],
        "successes": summary["committed_success"], "rows": rows,
        "latency_scope": "CVW 客户端发送至最后一个节点落账日志（同机时钟）",
    }
    data["sources"]["transactions"] = "CVW · gas-per-tx.csv / verification.json / fixture.json"


def compact_dataset(data):
    """Embed the fields the report needs. Keep the original artifacts on disk."""
    diag = data.get("diagnosis", {})
    analysis = data.get("analysis", {})
    profile = data.get("profile", {})
    inventory = data.get("function_inventory", {})
    timeline = data.get("timeline", {})
    dynamic = analysis.get("dynamic") or profile.get("dynamic") or {}
    diag_analysis = diag.get("analysis") or {}
    subject = analysis.get("subject") or profile.get("contract") or diag_analysis.get("subject") or {}
    tx = data.get("transactions", {})
    transactions = {key: tx[key] for key in ("chain_id", "contract", "method", "requested", "successes",
                    "latency_scope", "collection_status", "warnings") if key in tx}
    if "rows" in tx:
        transactions["rows"] = [{k: row.get(k) for k in ("tx_id", "status", "block_height", "e2e_ms")}
                                for row in tx["rows"]]
    function_fields = ("index", "name", "exported_as", "body_size_bytes", "static_instruction_count")
    return {
        "label": diag.get("label") or analysis.get("label") or data["name"],
        "simulated": diag.get("simulated", False),
        "subject": subject,
        "environment": analysis.get("environment") or diag_analysis.get("environment") or {},
        "profile_environment": {k: (profile.get("dynamic") or {}).get(k)
                                for k in ("meta", "trace_mode")},
        "method": dynamic.get("method") or subject.get("method") or profile.get("method"),
        "config": (diag.get("config") or {}).get("values") or {},
        "log": {k: (diag.get("log_summary") or {}).get(k) for k in
                ("nodes", "heights", "time_window", "hash_mismatch_heights")},
        "nodes": {node: info.get("metrics", {}) for node, info in diag.get("per_node", {}).items()},
        "metrics": {k: v for k, v in diag.get("metrics", {}).items()
                    if re.search(r"_(p50|p95|max)_ms$", k)},
        "dynamic": {k: dynamic.get(k) for k in ("status", "reason", "stages", "sample_accounting",
                                              "correctness", "perturbation", "instrumentation_reference_ms")},
        "timeline": {"note": timeline.get("note"),
                     "events": [{k: e.get(k) for k in ("instance_id", "t_ms", "event", "stage", "seq")}
                                for e in timeline.get("events", [])]},
        "opcodes": data.get("opcode_distribution", {}).get("top_opcodes", []),
        "functions": [{k: row.get(k) for k in function_fields}
                      for row in inventory.get("functions", inventory.get("largest_by_body_size", []))],
        "facts": diag.get("facts", []), "missing": diag.get("missing_evidence", []),
        "categories": diag.get("category_names", {}),
        "ruleCategories": {r["id"]: r["category"] for r in diag.get("rule_results", [])},
        "diagnosed": bool(diag), "sources": data["sources"],
        "transactions": transactions,
        "command": data.get("command"),
        "warnings": [*(diag.get("warnings") or []), *(analysis.get("warnings") or [])],
        "limitations": [*(diag.get("limitations") or []), *(analysis.get("unsupported") or [])],
    }


def render(report, datasets):
    payload = json.dumps([compact_dataset(d) for d in datasets], ensure_ascii=False, allow_nan=False)
    payload = payload.replace("<", "\\u003c").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")
    content = (ASSETS / "report.html").read_text(encoding="utf-8")
    assets = {
        "STYLE": (ASSETS / "report.css").read_text(encoding="utf-8"),
        "DATA": payload,
        "CHARTS": (ASSETS / "echarts.min.js").read_text(encoding="utf-8"),
        "APP": (ASSETS / "report.js").read_text(encoding="utf-8"),
        "NOTICE": "\n".join((ASSETS / name).read_text(encoding="utf-8")
                            for name in ("ECHARTS-NOTICE", "ECHARTS-LICENSE")),
    }
    report.write_text(re.sub(r"@@([A-Z]+)@@", lambda m: assets[m[1]], content), encoding="utf-8")
