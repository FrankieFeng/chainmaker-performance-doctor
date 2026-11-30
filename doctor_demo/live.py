"""Bounded live demonstration through ChainMaker's cmc (SDK v2)."""
import base64
import concurrent.futures
import datetime
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import time
import traceback
import uuid
from pathlib import Path

from doctor_demo.capture import Capture, correlate
from doctor_demo.report import load_dataset, read_json, render

SCRIPTS = Path(__file__).resolve().parents[1] / "skills/chainmaker-performance-doctor/scripts"
NODES = tuple(f"node{i}" for i in range(1, 5))


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")


def timestamp():
    return datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="milliseconds")


class Commands:
    def __init__(self, output):
        self.output = output
        self.folder = output / "commands"
        self.folder.mkdir()
        self.sequence = itertools.count(1)

    def __call__(self, name, argv, timeout):
        prefix = self.folder / f"{next(self.sequence):05d}-{name}"
        meta = prefix.with_suffix(".json")
        record = {"argv": [str(arg) for arg in argv], "cwd": str(self.output), "started_at": timestamp()}
        write_json(meta, record)
        started = time.monotonic()
        try:
            with prefix.with_suffix(".stdout").open("wb") as stdout, prefix.with_suffix(".stderr").open("wb") as stderr:
                response = subprocess.run(record["argv"], cwd=self.output, stdout=stdout, stderr=stderr,
                                          timeout=max(.1, timeout), check=False)
            record["returncode"] = response.returncode
        except (OSError, subprocess.TimeoutExpired) as exc:
            record["error"] = str(exc)
        finally:
            record["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
            record["finished_at"] = timestamp()
            write_json(meta, record)
        return prefix, record.get("returncode")


def cmc_object(prefix, code):
    if code != 0:
        raise RuntimeError(f"Command failed: {prefix.name} (rc={code})")
    body = prefix.with_suffix(".stdout").read_text(encoding="utf-8", errors="replace").strip()
    start = re.search(r"(?m)^\s*\{", body)
    try:
        result = json.loads(body[start.start():]) if start else None
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid cmc JSON: {prefix.name}") from exc
    if not isinstance(result, dict):
        raise RuntimeError(f"No cmc JSON object: {prefix.name}")
    return result


def hash_hex(value):
    if isinstance(value, str):
        if re.fullmatch(r"[0-9a-fA-F]{64}", value):
            return value.lower()
        try:
            raw = base64.b64decode(value, validate=True)
        except ValueError:
            raw = b""
        if len(raw) == 32:
            return raw.hex()
    raise ValueError("Missing or invalid block hash")


def configure(args, output):
    import yaml

    source = args.network.resolve()
    manifest = read_json(source)
    if not isinstance(manifest, dict):
        raise ValueError("Network manifest must be a JSON object")
    if (manifest.get("dedicated_test_network") is not True or not args.confirm_network.strip()
            or manifest.get("name") != args.confirm_network):
        raise ValueError("Dedicated network declaration and --confirm-network must match")
    chain_id = manifest.get("chain_id")
    if not isinstance(chain_id, str) or not re.fullmatch(r"[\w.-]+", chain_id):
        raise ValueError("Manifest requires a valid chain_id")
    if not all(re.fullmatch(r"[\w.-]+", value) for value in (args.contract, args.method)):
        raise ValueError("Contract and method must use letters, digits, dots, hyphens or underscores")
    genesis_hash = hash_hex(manifest.get("genesis_hash"))
    nodes = manifest.get("nodes")
    if not isinstance(nodes, dict) or set(nodes) != set(NODES):
        raise ValueError("Manifest must name node1 through node4")
    shutil.copyfile(source, output / "network.json")
    configs, logs, endpoints = {}, {}, set()
    for node, entry in sorted(nodes.items()):
        if not isinstance(entry, dict):
            raise ValueError(f"{node}: manifest entry must be a JSON object")
        path = (source.parent / entry["sdk_config"]).resolve()
        try:
            config = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
        except yaml.YAMLError as exc:
            raise ValueError(f"{node}: invalid SDK YAML") from exc
        client = config.get("chain_client") if isinstance(config, dict) else None
        configured_nodes = client.get("nodes") if isinstance(client, dict) else None
        if (not isinstance(configured_nodes, list) or len(configured_nodes) != 1
                or not isinstance(configured_nodes[0], dict) or client.get("chain_id") != chain_id):
            raise ValueError(f"{node}: SDK config must use chain {chain_id} and one RPC endpoint")
        rpc = configured_nodes[0]
        address = rpc.get("node_addr")
        if not isinstance(address, str) or not address or address != entry.get("rpc") or address in endpoints:
            raise ValueError(f"{node}: RPC must match the manifest and be unique")
        endpoints.add(address)
        for key in ("user_crt_file_path", "user_key_file_path", "user_sign_crt_file_path",
                    "user_sign_key_file_path", "user_enc_key_file_path", "user_enc_crt_file_path"):
            if client.get(key):
                client[key] = str((path.parent / client[key]).resolve(strict=True))
        rpc["trust_root_paths"] = [str((path.parent / item).resolve(strict=True))
                                   for item in rpc.get("trust_root_paths") or []]
        # Query the live node itself when proving inclusion.
        client.pop("archive", None)
        client.pop("archive_center_config", None)
        client.pop("archive_center_query_first", None)
        configs[node] = output / f"{node}.sdk.yml"
        fd = os.open(configs[node], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            yaml.safe_dump({"chain_client": client}, handle, sort_keys=False)
        logs[node] = (source.parent / entry["log_dir"]).resolve(strict=True)
        if not logs[node].is_dir():
            raise ValueError(f"{node}: log_dir must be a directory")
    if len(set(logs.values())) != len(NODES):
        raise ValueError("Each node must have its own log directory")
    cmc = (source.parent / manifest["cmc"]).resolve(strict=True)
    return cmc, chain_id, genesis_hash, configs, logs


class Network:
    def __init__(self, commands, cmc, chain_id, configs):
        self.commands = commands
        self.cmc = cmc
        self.chain_id = chain_id
        self.configs = configs

    def call(self, node, name, *args, timeout=10):
        prefix, code = self.commands(f"{node}-{name}", [
            self.cmc, *args, "--sdk-conf-path", self.configs[node],
        ], timeout)
        return cmc_object(prefix, code)

    def block(self, node, height=None, timeout=10):
        position = [] if height is None else [str(height)]
        data = self.call(node, "block", "query", "block-by-height", *position, "--with-rw-set=false", timeout=timeout)
        block = data.get("block") or {}
        header = block.get("header") or {}
        if header.get("chain_id") != self.chain_id:
            raise ValueError(f"{node}: queried block belongs to another chain")
        actual = header.get("block_height", 0)
        if not isinstance(actual, int) or (height is not None and actual != height):
            raise ValueError(f"{node}: unexpected block height {actual}")
        return actual, hash_hex(header.get("block_hash")), block.get("txs") or []

    def head(self, node):
        height, block_hash, _ = self.block(node)
        return {"height": height, "hash": block_hash, "observed_at": timestamp()}

    def preflight(self, node, genesis, contract):
        if self.block(node, 0)[1] != genesis:
            raise ValueError(f"{node}: genesis hash differs from the dedicated manifest")
        info = self.call(node, "contract-info", "query", "contract", "info", contract)
        if info.get("name") != contract or info.get("status", 0) != 0:
            raise RuntimeError(f"{node}: deployed contract {contract} is unavailable")
        return self.head(node) | {"contract_version": info.get("version"), "runtime": info.get("runtime_type")}

    def receipt(self, node, tx_id, contract, method, baseline, deadline, started):
        error = "deadline elapsed"
        while (remaining := deadline - time.monotonic()) > .1:
            try:
                result = self.call(node, "receipt", "query", "tx", tx_id,
                                   "--with-rw-set=false", "--truncate-value=false", timeout=min(remaining, 4))
                observed = time.monotonic()
                tx = result.get("transaction") or {}
                payload = tx.get("payload") or {}
                matched = {"chain_id": self.chain_id, "tx_id": tx_id, "contract_name": contract, "method": method}
                height = result.get("block_height")
                if any(payload.get(key) != value for key, value in matched.items()) or not isinstance(height, int) or height <= baseline:
                    raise ValueError("Transaction payload or block height differs from the demo request")
                final = tx.get("result")
                if not isinstance(final, dict) or (final.get("code", 0) == 0
                                                    and not isinstance(final.get("contract_result"), dict)):
                    raise ValueError("Receipt has no contract result")
                _, block_hash, txs = self.block(node, height, timeout=min(max(.1, deadline - time.monotonic()), 4))
                index = result.get("tx_index", 0)
                if (not isinstance(index, int) or not 0 <= index < len(txs)
                        or (txs[index].get("payload") or {}).get("tx_id") != tx_id
                        or (result.get("block_hash") and hash_hex(result["block_hash"]) != block_hash)):
                    raise ValueError("Transaction does not occur in its claimed block")
                return {"height": height, "block_hash": block_hash, "result": final,
                        "observed_ms": round((observed - started) * 1000, 3),
                        "observed_at": timestamp()}
            except (RuntimeError, ValueError) as exc:
                error = str(exc)
                time.sleep(min(.25, max(0, deadline - time.monotonic())))
        return {"error": error}


def invoke(pool, network, row, args, params, baseline):
    start = time.monotonic()
    row["started_at"] = timestamp()
    tx_id = row["tx_id"]
    try:
        ack = network.call(row["sender"], "invoke", "client", "contract", "user", "invoke",
                           "--contract-name", args.contract, "--method", args.method,
                           "--tx-id", tx_id, "--params", json.dumps(params, ensure_ascii=False),
                           "--sync-result=false", "--timeout", str(min(args.timeout, 10)), timeout=min(args.timeout, 12))
        row["submission"] = ack
        if ack.get("code", 0) or ack.get("tx_id") not in (None, tx_id):
            row["submission_error"] = "CMC submission returned a failure or a different transaction ID"
    except RuntimeError as exc:
        row["submission_error"] = str(exc)
    # Even a timed-out or unparseable submission may have made it into the ledger.
    deadline = start + args.timeout
    futures = {node: pool.submit(network.receipt, node, tx_id, args.contract, args.method,
                                 baseline, deadline, start) for node in NODES}
    receipts = {node: future.result() for node, future in futures.items()}
    row["receipts"] = receipts
    if any("error" in receipt for receipt in receipts.values()):
        row["status"] = "unknown"
        return
    signatures = {(r["height"], r["block_hash"], json.dumps(r["result"], sort_keys=True))
                  for r in receipts.values()}
    if len(signatures) != 1:
        row["status"] = "inconsistent"
        return
    first = receipts[NODES[0]]
    result = first["result"]
    row.update(block_height=first["height"], block_hash=first["block_hash"],
               e2e_ms=max(r["observed_ms"] for r in receipts.values()),
               status="success" if result.get("code", 0) == (result.get("contract_result") or {}).get("code", 0) == 0 else "failed")


def execute(args):
    params = read_json(args.params_file) if args.params_file else json.loads(args.params)
    if not isinstance(params, dict) or any(not isinstance(v, str) for v in params.values()):
        raise ValueError("Transaction parameters must be a JSON object with string values")
    if args.wasm and not args.wasm.is_file():
        raise ValueError("--wasm must point to an existing WASM file")
    output = args.output.resolve()
    output.mkdir(parents=True, mode=0o700)
    write_json(output / "invocation.json", {"argv": sys.argv, "cwd": os.getcwd(),
                                           "started_at": timestamp(), "params": params})
    commands = Commands(output)
    rows = []
    warnings = []
    failed = False
    captured = []
    chain_id = None
    label = f"{args.contract}.{args.method} · {args.confirm_network}"
    try:
        cmc, chain_id, genesis, configs, logs = configure(args, output)
        network = Network(commands, cmc, chain_id, configs)
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            heads = dict(zip(NODES, pool.map(lambda node: network.preflight(node, genesis, args.contract), NODES)))
            write_json(output / "preflight.json", heads)
            common = min(head["height"] for head in heads.values())
            hashes = list(pool.map(lambda node: network.block(node, common)[1], NODES))
            if len(set(hashes)) != 1:
                raise ValueError("Preflight nodes disagree at the last common block height")
            if len({(head["contract_version"], head["runtime"]) for head in heads.values()}) != 1:
                raise ValueError("Deployed contract metadata differs between nodes")
            with Capture(logs, output):
                before = dict(zip(NODES, pool.map(network.head, NODES)))
                write_json(output / "heads-before.json", before)
                baseline = max(head["height"] for head in before.values())
                for i in range(args.count):
                    row = {"tx_id": uuid.uuid4().hex + uuid.uuid4().hex, "sender": NODES[i % 4],
                           "status": "unknown"}
                    rows.append(row)
                    write_json(output / "transaction-attempts.json", rows)
                    invoke(pool, network, row, args, params, baseline)
                    write_json(output / "transaction-attempts.json", rows)
                    if row["status"] == "inconsistent":
                        raise RuntimeError("The four nodes returned conflicting committed receipts")
                write_json(output / "heads-after.json", dict(zip(NODES, pool.map(network.head, NODES))))
    except (OSError, ValueError, RuntimeError, TypeError, KeyError, ImportError, KeyboardInterrupt) as exc:
        failed = True
        warnings.append(f"实时执行中断 · {exc or type(exc).__name__}")
        (output / "execution-error.log").write_text(traceback.format_exc(), encoding="utf-8")
    if (output / "log-capture.json").exists():
        try:
            captured, errors = correlate(output, chain_id, rows)
            warnings.extend(errors)
        except (OSError, ValueError) as exc:
            warnings.append(f"日志关联失败 · {exc}")
            (output / "correlation-error.log").write_text(traceback.format_exc(), encoding="utf-8")
    analysis = None
    if args.wasm and rows:
        warnings.append("WASM 静态分析使用显式提供的本地文件；链上字节码哈希未核验。")
        snapshot = output / "input.wasm"
        shutil.copyfile(args.wasm, snapshot)
        _, code = commands("analyze", [sys.executable, SCRIPTS / "analyze.py",
                                       "--wasm", snapshot, "--mode", "static",
                                       "--method", args.method, "--output", output], 900)
        if (output / "analysis.json").is_file():
            analysis = output / "analysis.json"
        if code:
            warnings.append(f"WASM 分析退出码 {code}。")
            failed = True
        if code is None:
            warnings.append("WASM 分析命令失败。")
            failed = True

    if captured or analysis:
        command = [sys.executable, SCRIPTS / "diagnose.py", "--output", output, "--label", label]
        if captured:
            command += ["--logs", *captured]
        if analysis:
            command += ["--analysis", analysis]
        _, code = commands("diagnose", command, 120)
        if code != 0:
            warnings.append(f"诊断命令失败 · 退出码 {code}")
            failed = True
    if not captured:
        warnings.append("缺少可用于诊断的完整四节点关联日志。")
    success = sum(row["status"] == "success" for row in rows)
    complete = not failed and bool(captured) and success == args.count
    write_json(output / "transactions.json", {
        "chain_id": chain_id, "contract": args.contract, "method": args.method,
        "requested": args.count, "submitted": len(rows), "successes": success, "rows": rows,
        "warnings": warnings, "collection_status": "完成" if complete else "部分完成或失败",
        "latency_scope": "从启动 cmc 提交到客户端轮询观察到四节点回执中的最晚一次，含客户端和轮询开销",
    })
    dataset = load_dataset(output)
    dataset["name"] = label
    dataset["command"] = sys.argv
    render(output / "report.html", [dataset])
    print(output / "report.html")
    return 0 if complete else 1
