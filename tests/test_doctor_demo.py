"""Exercise the live adapter without starting a chain or sending RPC traffic."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
GENESIS = "00" * 32
BLOCK = "ab" * 32
CHAIN = "doctor-demo"

FAKE_CMC = """#!/usr/bin/env python3
import json
from pathlib import Path
import sys

args = sys.argv[1:]
manifest = json.loads(Path("network.json").read_text())
node = Path(args[args.index("--sdk-conf-path") + 1]).name.split(".")[0]
state = Path("ledger-state.json")
tx = json.loads(state.read_text()) if state.exists() else None
if args[:3] == ["query", "contract", "info"]:
    print(json.dumps({"name": "compute", "version": "1.0.0", "runtime_type": 2}))
elif args[:2] == ["query", "block-by-height"]:
    height = int(args[2]) if args[2].isdigit() else (4 if tx else 3)
    header = {"chain_id": "doctor-demo", "block_hash": "00" * 32 if height == 0 else "ab" * 32}
    if height:
        header["block_height"] = height
    print(json.dumps({"block": {"header": header, "txs": [tx] if height == 4 else []}}))
elif args[:2] == ["query", "tx"]:
    assert args[2] == tx["payload"]["tx_id"]
    print(json.dumps({"transaction": tx, "block_height": 4}))
elif args[:4] == ["client", "contract", "user", "invoke"]:
    txid = args[args.index("--tx-id") + 1]
    tx = {"payload": {"chain_id": "doctor-demo", "tx_id": txid, "contract_name": "compute",
                      "method": "bigNumCal"},
          "result": {"contract_result": {"result": "c3VjY2Vzcw=="}}}
    for entry in manifest["nodes"].values():
        folder = Path(entry["log_dir"])
        def line(chain, text):
            return "2026-11-28 08:00:00.123\\t[INFO]\\t[Vm] @" + chain + "\\tsource.go:1\\t" + text + "\\n"
        vm = "invoke vm, tx id:" + txid + ", contractName:compute, contractMethod:bigNumCal, runtime type:WASMER, executionTime:0.001 s"
        with (folder / "system.log").open("a") as handle:
            handle.write(line("doctor-demo", vm))
        active = folder / "system.log"
        active.rename(folder / "system.log.2026112807")
        active.write_text(line("doctor-demo", "put block[4] common (txs:1, bytes:12), time used: total: 2")
                          + line("another-chain", vm)
                          + line("doctor-demo", vm.replace(txid, "f" * 64)))
    state.write_text(json.dumps(tx))
    # An ambiguous client response still requires four ledger lookups.
    print("[ERROR] invoke contract failed: lost response")
else:
    raise AssertionError(args)
"""


@unittest.skipUnless(os.name == "posix", "live cmc smoke fixture requires POSIX")
class DoctorDemoTests(unittest.TestCase):
    def setUp(self):
        try:
            __import__("yaml")
        except ImportError:
            self.skipTest("live mode requires PyYAML")
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        cmc = self.root / "cmc"
        cmc.write_text(FAKE_CMC, encoding="utf-8")
        cmc.chmod(0o700)
        nodes = {}
        for i in range(1, 5):
            node = f"node{i}"
            logs = self.root / node
            logs.mkdir()
            (logs / "system.log").write_text("prior run\n", encoding="utf-8")
            config = self.root / f"{node}.yml"
            address = f"127.0.0.1:{1230 + i}"
            config.write_text(
                f"chain_client:\n  chain_id: {CHAIN}\n  nodes:\n  - node_addr: {address}\n", encoding="utf-8")
            nodes[node] = {"rpc": address, "sdk_config": str(config), "log_dir": str(logs)}
        self.network = {"name": "fixture", "dedicated_test_network": True, "chain_id": CHAIN,
                        "genesis_hash": GENESIS, "cmc": str(cmc), "nodes": nodes}
        self.output = self.root / "output"

    def run_demo(self):
        manifest = self.root / "network.json"
        manifest.write_text(json.dumps(self.network), encoding="utf-8")
        return subprocess.run([sys.executable, str(ROOT / "doctor.py"), "live",
                               "--network", str(manifest), "--confirm-network", "fixture",
                               "--contract", "compute", "--method", "bigNumCal", "--count", "1",
                               "--timeout", "5", "--output", str(self.output)],
                              capture_output=True, text=True, timeout=25)

    def read(self, filename):
        return json.loads((self.output / filename).read_text(encoding="utf-8"))

    def test_committed_after_ambiguous_ack_and_log_rotation(self):
        process = self.run_demo()
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        tx = self.read("transactions.json")["rows"][0]
        self.assertEqual(tx["status"], "success")
        self.assertEqual(tx["block_hash"], BLOCK)
        self.assertEqual(len(tx["receipts"]), 4)
        self.assertIn("submission_error", tx)
        self.assertGreater(tx["e2e_ms"], 0)
        parsed = self.read("diagnosis.json")
        self.assertEqual(len(parsed["per_node"]), 4)
        for node in parsed["per_node"].values():
            self.assertEqual(node["metrics"]["vm.tx_exec"]["n"], 1)
            self.assertEqual(node["metrics"]["storage.put_block_total"]["max"], 2)
        self.assertEqual(self.read("log-correlation.json")["matched"], {f"node{i}": 2 for i in range(1, 5)})
        for segments in self.read("log-capture.json")["nodes"].values():
            self.assertEqual(len(segments), 2)
            self.assertGreater(segments[0]["start"], 0)
        self.assertTrue((self.output / "report.html").is_file())

    def test_genesis_mismatch_stops_before_invoke(self):
        self.network["genesis_hash"] = BLOCK
        process = self.run_demo()
        self.assertEqual(process.returncode, 1)
        self.assertFalse((self.output / "ledger-state.json").exists())
        self.assertEqual(self.read("transactions.json")["submitted"], 0)
        self.assertFalse(list((self.output / "commands").glob("*-invoke.json")))
        self.assertTrue((self.output / "report.html").is_file())
