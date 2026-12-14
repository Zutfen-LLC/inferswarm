#!/usr/bin/env python3
"""#358 focused tests: frozen manifest/plan, netem shaping construction and
qdisc verification, calibration parsing, delay-profile isolation through
the #357 FIX1/FIX2 evaluator, retention/threshold analysis semantics."""
import json, sys, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "issue358-bandwidth"))
sys.path.insert(0, str(ROOT / "tools" / "issue357-measurement"))
import collect358 as C
import analyze358 as A
import measurement as M

MANIFEST = json.loads((ROOT / "tools" / "issue358-bandwidth" / "campaign358-manifest.json").read_text())
CID = MANIFEST["campaign_id"]


def cal_row(aid, rate, rtt=0, status="valid"):
    return {"attempt_id": aid, "attempt_kind": "calibration", "status": status,
            "campaign_id": CID, "condition_label": f"CAL-{rate}-{rtt}",
            "network_profile": {"placement": "split", "rate_mbit": rate, "added_rtt_ms": rtt},
            "configured_rate_mbit": rate, "placement": "split", "added_rtt_ms": rtt,
            "calibration": {"lab01_to_lab02_mbps": 94.0 if rate else 20000.0,
                            "lab02_to_lab01_mbps": 93.0 if rate else 19000.0}}


def sample_row(aid, cond, rate, rtt, refs, decode=5.0):
    return {"attempt_id": aid, "attempt_kind": "sample", "status": "valid",
            "campaign_id": CID, "condition_label": cond, "decode_tok_s": decode,
            "configured_rate_mbit": rate, "placement": "split", "added_rtt_ms": rtt,
            "network_profile": {"placement": "split", "rate_mbit": rate, "added_rtt_ms": rtt},
            "calibration_refs": refs}


class TestManifestAndPlan(unittest.TestCase):
    def test_manifest_validates_and_covers_matrix(self):
        self.assertEqual(M.validate_manifest(MANIFEST), [])
        ids = [c["id"] for c in MANIFEST["conditions"]]
        for pfx in ("DEF", "BE"):
            for suffix in ("UNR-OPEN", "1000", "500", "250", "100", "50", "25", "10", "1000-D5", "UNR-CLOSE"):
                self.assertIn(f"{pfx}-{suffix}", ids)
        d5 = [c for c in MANIFEST["conditions"] if c["id"].endswith("D5")]
        self.assertEqual(len(d5), 2)
        self.assertTrue(all(c["rate_mbit"] == 1000 and c["added_rtt_ms"] == 5 for c in d5))

    def test_build_plan_frozen_order(self):
        d = C.build_plan("default"); b = C.build_plan("backend")
        self.assertEqual(C.validate_plan(d), [])
        self.assertEqual(C.validate_plan(b), [])
        dlabels = [s["condition_label"] for s in d]
        blabels = [s["condition_label"] for s in b]
        # default descending, backend ascending (after opening + diagnostics)
        self.assertLess(dlabels.index("DEF-1000"), dlabels.index("DEF-10"))
        self.assertLess(dlabels.index("DEF-1000"), dlabels.index("DEF-1000-D5"))
        self.assertLess(blabels.index("BE-10"), blabels.index("BE-1000"))
        self.assertLess(blabels.index("BE-1000"), blabels.index("BE-1000-D5"))
        for pfx, plan in (("DEF", d), ("BE", b)):
            labels = [s["condition_label"] for s in plan]
            self.assertLess(labels.index([x for x in labels if x.startswith("WARM")][0]),
                            labels.index(f"{pfx}-UNR-OPEN"))
            self.assertEqual(labels[-1].endswith("UNR-CLOSE"), True)
            samples = [s for s in plan if s.get("kind") == "sample"]
            self.assertTrue(all(s["reps"] == 3 for s in samples))
            diags = [s for s in plan if s.get("kind") == "diagnostic"]
            self.assertEqual(sorted(x["max_tokens"] for x in diags for _ in range(x["reps"])), [1, 1, 64, 64])
            # every sample/calibration step explicit about rate+delay+placement
            for s in plan:
                self.assertIn("rate_mbit", s); self.assertIn("added_rtt_ms", s)
                self.assertEqual(s["placement"], "split")

    def test_validate_plan_rejects_bad_steps(self):
        base = C.build_plan("default")
        bad = json.loads(json.dumps(base))
        bad[3]["added_rtt_ms"] = 7
        self.assertTrue(any("added_rtt_ms" in e for e in C.validate_plan(bad)))
        bad2 = json.loads(json.dumps(base)); del bad2[3]["rate_mbit"]
        self.assertTrue(any("rate_mbit" in e for e in C.validate_plan(bad2)))
        # sample before its calibration step
        bad3 = [base[2]] + base  # WARM step before CAL step
        self.assertTrue(any("no prior calibration" in e for e in C.validate_plan(bad3)))


class TestShaping(unittest.TestCase):
    def test_netem_command_matched_mechanism(self):
        self.assertEqual(C.tc_add_command("eth1", 100, 0),
                         "sudo /usr/sbin/tc qdisc add dev eth1 root netem rate 100mbit")
        self.assertEqual(C.tc_add_command("eth1", 1000, 5),
                         "sudo /usr/sbin/tc qdisc add dev eth1 root netem rate 1000mbit delay 2.5ms")
        self.assertEqual(C.per_direction_delay_ms(5), 2.5)

    def test_qdisc_parse_and_verify(self):
        txt = "qdisc netem 8001: root refcnt 5 limit 1000 delay 2.5ms rate 1000Mbit"
        ok, parsed = C.verify_qdisc(txt, 1000, 5)
        self.assertTrue(ok); self.assertEqual(parsed["delay_ms_per_direction"], 2.5)
        # zero-delay profile must not accept a delayed qdisc
        ok2, _ = C.verify_qdisc(txt, 1000, 0)
        self.assertFalse(ok2)
        # +5ms profile must not accept zero-delay qdisc
        txt0 = "qdisc netem 8001: root refcnt 5 limit 1000 rate 1000Mbit"
        ok3, _ = C.verify_qdisc(txt0, 1000, 5)
        self.assertFalse(ok3)
        # wrong rate rejected
        ok4, _ = C.verify_qdisc("qdisc netem 8001: root refcnt 5 limit 1000 rate 100Mbit", 1000, 0)
        self.assertFalse(ok4)
        # unrestricted accepts any unshaped default qdisc but not netem
        self.assertTrue(C.verify_qdisc("qdisc pfifo_fast 0: root refcnt 2 bands 3 priomap 1 2 2 2 1 2 0 0", None, 0)[0])
        self.assertTrue(C.verify_qdisc("qdisc fq_codel 0: root refcnt 2 limit 10240p flows 1024 quantum 1514 target 5ms interval 100ms memory_limit 32Mb ecn drop_batch 64", None, 0)[0])
        self.assertFalse(C.verify_qdisc("qdisc tbf 8001: root refcnt 2 rate 100Mbit burst 1000Kb latency 100ms", None, 0)[0])
        self.assertFalse(C.verify_qdisc(txt0, None, 0)[0])

    def test_parse_ping_and_iperf(self):
        ping = ("20 packets transmitted, 20 received, 0% packet loss, time 4102ms\n"
                "rtt min/avg/max/mdev = 0.210/0.540/1.120/0.200 ms")
        p = C.parse_ping(ping)
        self.assertEqual(p["rtt_avg_ms"], 0.54); self.assertEqual(p["packet_loss_pct"], 0.0)
        self.assertIn("missing_reason", C.parse_ping("garbage"))
        ip = C.parse_iperf_json(json.dumps({"end": {"sum_sent": {"bits_per_second": 94.2e6, "retransmits": 3, "seconds": 5.0}}}))
        self.assertAlmostEqual(ip["mbps"], 94.2); self.assertEqual(ip["retransmits"], 3)
        self.assertIn("error", C.parse_iperf_json("not json"))


class TestDelayIsolation(unittest.TestCase):
    def test_zero_delay_sample_rejects_delay_calibration_and_vice_versa(self):
        rows = [cal_row("CAL0", 1000, 0), cal_row("CAL5", 1000, 5),
                sample_row("S0", "DEF-1000", 1000, 0, ["CAL0"]), sample_row("S0b", "DEF-1000", 1000, 0, ["CAL0"]),
                sample_row("S5", "DEF-1000-D5", 1000, 5, ["CAL5"]), sample_row("S5b", "DEF-1000-D5", 1000, 5, ["CAL5"])]
        ev = M.evaluate_calibration(rows, MANIFEST, ["DEF-1000", "DEF-1000-D5"])
        self.assertTrue(ev["eligible"], ev["reasons"])
        # cross-refs: zero-delay samples referencing the +5ms calibration (and vice versa)
        bad = [cal_row("CAL0", 1000, 0), cal_row("CAL5", 1000, 5),
               sample_row("S0", "DEF-1000", 1000, 0, ["CAL5"]), sample_row("S0b", "DEF-1000", 1000, 0, ["CAL5"]),
               sample_row("S5", "DEF-1000-D5", 1000, 5, ["CAL0"]), sample_row("S5b", "DEF-1000-D5", 1000, 5, ["CAL0"])]
        ev2 = M.evaluate_calibration(bad, MANIFEST, ["DEF-1000", "DEF-1000-D5"])
        self.assertFalse(ev2["eligible"])
        self.assertTrue(any("mismatched" in r or "profile" in r for r in ev2["reasons"]))

    def test_calibration_after_sample_rejected_and_failed_calibration_rejected(self):
        late = [sample_row("S0", "DEF-100", 100, 0, ["CAL-LATE"]),
                sample_row("S0b", "DEF-100", 100, 0, ["CAL-LATE"]),
                cal_row("CAL-LATE", 100, 0)]
        ev = M.evaluate_calibration(late, MANIFEST, ["DEF-100"])
        self.assertFalse(ev["eligible"])
        self.assertTrue(any("did not precede" in r for r in ev["reasons"]))
        failed = [cal_row("CALF", 100, 0, status="failed"),
                  sample_row("S0", "DEF-100", 100, 0, ["CALF"]), sample_row("S0b", "DEF-100", 100, 0, ["CALF"])]
        ev2 = M.evaluate_calibration(failed, MANIFEST, ["DEF-100"])
        self.assertFalse(ev2["eligible"])

    def test_rate_mismatch_rejected(self):
        rows = [cal_row("CAL500", 500, 0),
                sample_row("S0", "DEF-100", 100, 0, ["CAL500"]), sample_row("S0b", "DEF-100", 100, 0, ["CAL500"])]
        ev = M.evaluate_calibration(rows, MANIFEST, ["DEF-100"])
        self.assertFalse(ev["eligible"])


class TestAnalysisSemantics(unittest.TestCase):
    def test_lowest_retaining_no_interpolation_and_nonmonotonic(self):
        rmap = {1000: 99.0, 500: 97.0, 250: 92.0, 100: 88.0, 50: 91.0, 25: 70.0, 10: 40.0}
        self.assertEqual(A.lowest_retaining(rmap, 90.0)["rate_mbit"], 50)   # nonmonotonic dip at 100 reported via table
        self.assertEqual(A.lowest_retaining(rmap, 95.0)["rate_mbit"], 500)
        none = A.lowest_retaining({1000: 80.0}, 90.0)
        self.assertIsNone(none["rate_mbit"])

    def test_sanitized_ledger_redacts_nested_addresses(self):
        row = {"attempt_id": "X", "qdisc_verification": {"lab01": {"apply_err": "ssh: connect to host 10.0.0.192 port 22 failed", "nested": ["see /home/hermes/model/file.gguf"]}},
               "telemetry_before": {"raw": "10.0.0.192"}}
        s = A.sanitize_row(row)
        blob = json.dumps(s)
        self.assertNotIn("10.0.0.192", blob); self.assertNotIn("/home/hermes", blob)
        self.assertIn("redacted_reason", json.dumps(s["telemetry_before"]))

    def test_streaming_gap_invariants_preserved(self):
        # whitespace-inclusive content gaps and separate visible gaps (FIX2-era 357 semantics)
        ev = [(10.0, " 8"), (10.5, "5"), (12.0, " "), (13.0, "x")]
        sm = M.streaming_measurements(ev, request_start=9.0)
        self.assertEqual(sm["inter_token_gaps_s"], [0.5, 1.5, 1.0])          # whitespace event included
        self.assertEqual(sm["inter_visible_content_gaps_s"], [0.5, 2.5])      # whitespace excluded here
        self.assertIsInstance(sm["prompt_processing_s"], dict)               # explicit missing, never fabricated
        self.assertEqual(M.decode_rate({"predicted_n": 64, "predicted_ms": 9000})["corrected"], 63 / 9.0)
        self.assertIsNone(M.decode_rate({"predicted_n": 1, "predicted_ms": 10})["corrected"])


if __name__ == "__main__":
    unittest.main()
