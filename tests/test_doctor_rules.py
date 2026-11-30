"""Unit tests for the performance-doctor rule engine (no VM/WSL required).

Focus: log-format regressions found against real ChainMaker v2.4.0 logs and the
EX-003 semantic fix (ratio of two stage P50s, never a transaction-total share).
"""

from __future__ import annotations

import os
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                       "skills", "chainmaker-performance-doctor", "scripts")
sys.path.insert(0, SCRIPTS)

import diagnose as D  # noqa: E402


HEADER = ("2026-07-27 21:04:57.000\t[INFO]\t[Core]\t@chain1\t"
          "v2@v2.4.0\t")


class GoDurationTests(unittest.TestCase):
    def test_go_duration_units(self):
        cases = {
            "2m52.000516922s": 172000.516922,
            "30.001120768s": 30001.120768,
            "21.6557ms": 21.6557,
            "775.041µs": 0.775041,
            "1.5s": 1500.0,
            "250us": 0.25,
            "900ns": 0.0009,
            "2h": 7_200_000.0,
        }
        for text, expected in cases.items():
            got = D.parse_go_duration_ms(text)
            self.assertAlmostEqual(got, expected, places=6, msg=text)

    def test_bare_number_is_ms(self):
        self.assertEqual(D.parse_go_duration_ms("42"), 42.0)

    def test_invalid(self):
        self.assertIsNone(D.parse_go_duration_ms(None))
        self.assertIsNone(D.parse_go_duration_ms("not-a-duration"))


class RealLogFormatTests(unittest.TestCase):
    """Regressions against verbatim v2.4.0 line shapes (read-only research)."""

    def test_fetch_uses_time_block_not_tx_count(self):
        msg = ("FetchTxs, height:4, txs:[fetch:20,prune:0], "
               "time[fetch:1,prune:0,cache:0,total:1ms]")
        fields = D.extract_fields(D.timing_section(msg),
                                  ["fetch", "prune", "cache", "total"])
        self.assertEqual(fields["fetch"], 1.0)
        self.assertEqual(fields["total"], 1.0)

    def test_put_block_space_after_colon_and_marshal_alias(self):
        msg = ("put block[0] common (txs:1, bytes: 10374974), time used: "
               "marshal+writeFile: 46, writeCache: 0, writeKvDB: 15, total: 62")
        timing = D.timing_section(msg)
        fields = D.extract_fields(timing, ["marshal+writeFile", "writeFile",
                                           "writeCache", "writeKvDB", "total"])
        self.assertEqual(fields["marshal+writeFile"], 46.0)
        self.assertEqual(fields["writeKvDB"], 15.0)
        self.assertEqual(fields["total"], 62.0)

    def test_put_block_without_txs_and_bytes_still_parses(self):
        # v2.3.5 captures (and demos/scenario_b) have no "(txs:N, bytes: B)".
        msg = ("put block[101] common marshal:12ms, writeFile:6ms, writeCache:18ms, "
               "writeKvDB:190ms, total:246ms")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "system.log.1")
            with open(path, "w", encoding="utf-8") as f:
                f.write(HEADER + msg + "\n")
            col, meta = D.parse_logs([path])
        self.assertEqual(col.series["storage.put_block_total"], [246.0])
        self.assertEqual(col.series["storage.put_block_writekvdb"], [190.0])
        self.assertEqual(meta["put_block"], {})

    def test_consensus_cost_nested_rounds(self):
        body = ('{"Height":1,"EnterNewHeightTime":"2026-07-27T21:04:57.157",'
                '"Rounds":{"0":{"Round":0,"Proposal":"30.001120768s",'
                '"Prevote":"21.6557ms","Precommit":"775.041µs"},'
                '"1":{"Round":1,"Proposal":"2m52.000516922s",'
                '"Prevote":"1.5s","Precommit":"2ms"}}}')
        msg = "consensus cost: " + body
        m = D.PAT_CONSENSUS_COST.search(msg)
        self.assertIsNotNone(m)

        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "system.log.1")
            with open(path, "w", encoding="utf-8") as f:
                f.write(HEADER + msg + "\n")
            col, _ = D.parse_logs([path])
        self.assertEqual(col.series["consensus.proposal"],
                         [30001.120768, 172000.516922])
        self.assertEqual(col.series["consensus.prevote"], [21.6557, 1500.0])
        self.assertAlmostEqual(col.series["consensus.precommit"][0], 0.775041, places=6)
        self.assertEqual(col.series["consensus.precommit"][1], 2.0)

    def test_commit_absolute_interval_is_normalized(self):
        l1 = (HEADER + "commit block [5](count:1)time used(check:0,db:52,"
              "total:52,interval:1785157497241)")
        l2 = (HEADER + "commit block [6](count:1)time used(check:0,db:50,"
              "total:50,interval:1785157498241)")
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "system.log.1")
            with open(path, "w", encoding="utf-8") as f:
                f.write(l1 + "\n" + l2 + "\n")
            col, _ = D.parse_logs([path])
        # first absolute epoch-ms value establishes the baseline, second yields a delta
        self.assertEqual(len(col.series["core.commit_interval"]), 1)
        self.assertEqual(col.series["core.commit_interval"][0], 1000.0)

    def test_same_dated_filename_in_node_dirs_gets_distinct_ids(self):
        with tempfile.TemporaryDirectory() as td:
            for i in (1, 2):
                d = os.path.join(td, f"attempt1-node{i}-logs")
                os.makedirs(d)
                with open(os.path.join(d, "system.log.2026112416"), "w",
                          encoding="utf-8") as f:
                    f.write(HEADER + "commit block [1](count:1)time used(check:0,"
                            f"db:1,total:1,interval:{1000 * i})\n")
            col, meta = D.parse_logs([os.path.join(td, "attempt1-node1-logs"),
                                      os.path.join(td, "attempt1-node2-logs")])
        self.assertEqual(meta["nodes"], ["node1", "node2"])
        self.assertEqual(len(col.files), 2)

    def test_missing_markers_yield_no_metrics(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "system.log.1")
            with open(path, "w", encoding="utf-8") as f:
                f.write(HEADER + "node started, waiting for peers\n")
            col, meta = D.parse_logs([path])
        self.assertEqual(meta["nodes"], ["node1"])
        self.assertEqual(col.series, {})


class RuleSemanticsTests(unittest.TestCase):
    def setUp(self):
        self.rules = D.load_yaml(D.DEFAULT_RULES)
        self.by_id = {r["id"]: r for r in self.rules["rules"]}

    def test_ex003_is_a_stage_ratio_not_total_share(self):
        r = self.by_id["EX-003"]
        self.assertIn("ratio", r["condition"])
        self.assertNotIn("占比过高", r["title"])
        self.assertIn("vm.instance_to_call_p50_ratio", r["requires"])
        self.assertIn("不是单笔交易端到端耗时占比", r["fact_scope"])
        self.assertIn("插桩", r["fact_scope"])
        self.assertTrue(r["root_cause_hypotheses"])
        self.assertTrue(any("备选" in x for x in r["recommendations"]))
        # instance reuse must not be the first/default recommendation
        self.assertNotIn("实例复用", r["recommendations"][0])

    def test_all_rules_expose_required_fields(self):
        required = ["id", "category", "title", "severity", "priority", "requires",
                    "condition", "bottleneck_type", "evidence_source", "on_missing",
                    "probable_causes", "recommendations", "verification_steps",
                    "fact_class"]
        for r in self.rules["rules"]:
            for key in required:
                self.assertIn(key, r, msg=f"{r.get('id')} missing {key}")
            self.assertIn(r["category"], {c["id"] for c in self.rules["categories"]})

    def test_five_official_categories_covered(self):
        cats = {c["id"] for c in self.rules["categories"]}
        self.assertEqual(cats, set(D.CATEGORY_ORDER))

    def test_yaml_fallback_matches_pyyaml(self):
        with open(D.DEFAULT_RULES, encoding="utf-8") as f:
            text = f.read()
        fallback = D.parse_yaml_subset(text)
        ids = [r["id"] for r in fallback["rules"]]
        self.assertEqual(ids, [r["id"] for r in self.rules["rules"]])
        ex3 = {r["id"]: r for r in fallback["rules"]}["EX-003"]
        self.assertEqual(len(ex3["root_cause_hypotheses"]), 3)


if __name__ == "__main__":
    unittest.main()
