#!/usr/bin/env python3
"""#357 measurement harness: F01-F07 regression + mutation-sensitive tests."""
import json, os, shutil, statistics, sys, tempfile, unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools" / "issue357-measurement"))
import measurement as M  # noqa: E402

E354 = ROOT / "tools" / "issue354-evidence"
MEDIANS = {"B0": 5.9032, "N0": 6.5821, "N0R": 6.5963, "N1": 6.5382,
           "N2": 4.6319, "N3": 6.3447, "N4": 2.1564, "N2BS": 7.4304}


def load354():
    rows = []
    for f in sorted(E354.glob("samples-*.json")):
        prof = f.stem.split("-", 1)[1]
        for line in f.read_text().splitlines():
            if line.strip():
                r = json.loads(line); r["_profile"] = prof; rows.append(r)
    return rows


class TestRegression354(unittest.TestCase):
    def test_corrected_medians_reproduced(self):
        rows = load354()
        for prof, exp in MEDIANS.items():
            vals = [M.decode_rate(r["timings"])["corrected"] for r in rows
                    if r["_profile"] == prof and r.get("timings")]
            vals = [v for v in vals if v is not None]
            self.assertEqual(len(vals), 2 if prof == "N0R" else 3, prof)
            self.assertAlmostEqual(statistics.median(vals), exp, places=3, msg=prof)

    def test_decode_crosscheck_and_legacy_defect(self):
        # F01: legacy n/predicted_ms overstates by n/(n-1)=64/63; cross-check exact.
        for r in load354():
            t = r.get("timings")
            if not t: continue
            d = M.decode_rate(t)
            self.assertAlmostEqual(d["corrected"], t["predicted_per_second"], places=9)
            self.assertAlmostEqual(d["crosscheck"], t["predicted_per_second"], places=6)
            self.assertAlmostEqual(d["legacy_defective"] / d["corrected"], 64/63, places=6)

    def test_decode_undefined_for_n_le_1(self):
        d = M.decode_rate({"predicted_n": 1, "predicted_ms": 100.0, "predicted_per_second": 0.0})
        self.assertIsNone(d["corrected"]); self.assertIsNone(d["crosscheck"])
        self.assertIn("reason", d)

    def test_invalid_timing_rejected(self):
        for bad in ({"predicted_n": 64, "predicted_ms": 0}, {"predicted_n": 64, "predicted_ms": -5},
                    {"predicted_n": 0, "predicted_ms": 5}, {"predicted_n": 64}):
            d = M.decode_rate(bad)
            self.assertIsNone(d["corrected"], bad)

    def test_diagnostic_slopes_B1_plus_Nminus1_D(self):
        # F06: B(N)=B1+(N-1)D over 63 intervals; zero-token intercept is extrapolation only.
        diag = json.loads((E354 / "diagnostic.json").read_text())
        res = M.fit_decode_slope(diag)
        self.assertAlmostEqual(res["default"]["rx_per_interval"], 995491.81, places=2)
        self.assertAlmostEqual(res["default"]["tx_per_interval"], 56001.94, places=2)
        self.assertAlmostEqual(res["backend_sampled"]["rx_per_interval"], 1307.14, places=2)
        self.assertGreater(res["reduction_factor"], 761)
        self.assertLess(res["reduction_factor"], 762)
        # original published 995650 is superseded, not reproduced
        self.assertNotAlmostEqual(res["default"]["rx_per_interval"], 995650, places=0)
        for mode in res.values():
            if isinstance(mode, dict) and "zero_token_extrapolation" in mode:
                self.assertTrue(mode["zero_token_extrapolation"]["labeled_not_measured"])

    def test_matched_comparisons_F02(self):
        led = [json.loads(l) for l in (E354 / "attempt-ledger.jsonl").read_text().splitlines() if l.strip()]
        stats = M.condition_stats(led, value_key="decode_tok_s_upstream")
        lat = M.matched_claim("K-LAT", "latency N3 vs N1", stats["N3"], stats["N1"])
        self.assertAlmostEqual(-lat["point_estimates"]["pct_change"], 2.959, places=2)
        bs = M.matched_claim("K-BS", "backend sampling N2BS vs N2", stats["N2BS"], stats["N2"])
        self.assertAlmostEqual(bs["point_estimates"]["pct_change"], 60.416, places=2)
        # and our medians match the accepted claim ledger medians
        claims = {c["claim_id"]: c for c in json.loads((E354 / "claim-ledger.json").read_text())["claims"]}
        for prof in MEDIANS:
            self.assertAlmostEqual(stats[prof]["median"], claims[f"C-{prof}"]["median"], places=9)

    def test_F07_no_degenerate_ranges_no_pooled_warmup(self):
        # Every range in our regenerated 354 analysis must have lo<hi; warmups excluded.
        rows = [json.loads(l) for l in (E354 / "attempt-ledger.jsonl").read_text().splitlines() if l.strip()]
        stats = M.condition_stats(rows, value_key="decode_tok_s_upstream",
                                  kind_key="attempt_kind", cond_key="condition_label")
        for cond, s in stats.items():
            if s["range"] is not None:
                self.assertLess(s["range"][0], s["range"][1], cond)
            if s["valid"] == 1:
                self.assertIsNone(s["median"]); self.assertIsNotNone(s["median_null_reason"])
        warm = [r for r in rows if "WARM" in str(r.get("condition_label", "")) or "WARM" in str(r.get("profile", ""))]
        for r in warm:
            self.assertNotEqual(r.get("attempt_kind"), "sample_valid", r)


class TestManifestLedgerTiming(unittest.TestCase):
    def valid_manifest(self):
        import hashlib
        prompt = "What is 37 + 48?"
        return {"schema_version": 1, "campaign_id": "t1",
                "workload": {"prompt": prompt, "prompt_sha256": hashlib.sha256(prompt.encode()).hexdigest(), "prompt_token_ids": [1, 2],
                             "max_tokens": 64, "sampling": {"temperature": 0, "seed": 357}},
                "model": {"sha256": "f407d44ed39ee70442c97ca9b37d7f6594427562114ac562631562214367a752"}, "build": {"llama_cpp_commit": "74e7f44"},
                "conditions": [{"id": "C0", "placement": "single", "rate_mbit": None, "backend_sampling": False},
                               {"id": "C1", "placement": "split", "rate_mbit": 100, "backend_sampling": True}],
                "comparisons": [{"id": "K1", "numerator": "C1", "denominator": "C0",
                                 "metric": "decode_tok_s", "formula": "100*med(C1)/med(C0)"}],
                "repetitions_per_cell": 3, "order": "alternating", "stop_rules": ["pressure"],
                "exclusions": "warmup diagnostic separate", "cache_definitions": {"cold_verified": "x"},
                "primary_metrics": ["decode_tok_s", "ttft_s"]}

    def test_manifest_validation_and_mutation(self):
        m = self.valid_manifest(); self.assertEqual(M.validate_manifest(m), [])
        for mut in (lambda x: x.pop("comparisons"),
                    lambda x: x["comparisons"][0].update(denominator="NOPE"),
                    lambda x: x["conditions"].append(dict(x["conditions"][0])),
                    lambda x: x.update(schema_version=99),
                    lambda x: x["workload"].pop("prompt_token_ids")):
            bad = json.loads(json.dumps(m)); mut(bad)
            self.assertNotEqual(M.validate_manifest(bad), [], mut)

    def test_append_only_ledger_ids_before_and_unique(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "ledger.jsonl"; led = M.AppendOnlyLedger(p)
            a = led.reserve_attempt("a1"); led.append(a | {"status": "started"})
            led.append(a | {"status": "failed", "error": "boom"})
            with self.assertRaises(ValueError): led.reserve_attempt("a1")
            rows = [json.loads(l) for l in p.read_text().splitlines()]
            self.assertEqual([r["status"] for r in rows], ["reserved", "started", "failed"])
            # lifecycle rows collapse to the final row per attempt in analysis
            latest = M.latest_by_attempt(M.read_ledger(p))
            self.assertEqual(len(latest), 1); self.assertEqual(latest[0]["status"], "failed")
            # torn last line is detected, not silently dropped
            p.write_text(p.read_text() + '{"attempt_id":"a2","sta')
            with self.assertRaises(ValueError): M.read_ledger(p)

    def test_monotonic_intervals_and_no_cross_machine_subtraction(self):
        iv = M.interval(t_start=100.0, t_end=101.5, clock="guest1.monotonic")
        self.assertAlmostEqual(iv["elapsed_s"], 1.5)
        with self.assertRaises(ValueError):
            M.interval(t_start=100.0, t_end=101.5, clock="guest1.monotonic", other_clock="guest2.monotonic")
        with self.assertRaises(ValueError):
            M.interval(t_start=100.0, t_end=99.0, clock="x.monotonic")

    def test_streaming_measurements(self):
        ev = [(10.0, ""), (10.2, ""), (10.5, "8"), (10.6, "5"), (11.0, "")]
        r = M.streaming_measurements(ev, prompt_done=(9.0, 10.0))
        self.assertAlmostEqual(r["first_event_s"], 1.0)       # from prompt_done end 10.0? first event (may be empty)
        self.assertAlmostEqual(r["first_visible_s"], 1.5)     # from 9.0 start -> documented base below
        self.assertIsNotNone(r["completion_s"])
        # gaps between token-bearing events
        self.assertEqual(r["token_event_times"], [10.5, 10.6])

    def test_streaming_empty_never_visible(self):
        r = M.streaming_measurements([(1.0, ""), (2.0, "")], prompt_done=(0.0, 0.5))
        self.assertIsNone(r["first_visible"]["value"] if isinstance(r["first_visible"], dict) else r["first_visible"])


class TestTelemetryParsers(unittest.TestCase):
    def test_proc_stat_numeric_faults_with_spaces_in_comm(self):
        # field10 minflt, field12 majflt (1-indexed); comm may contain spaces/parens
        #65 fields: 1=pid 2=comm 3=state, then fields4..: 1,2,3,4,5,6, field10=100, field11=8, field12=200, field13=9, field14=10(utime), field15=11(stime)
        line = "123 (llama server) S 1 2 3 4 5 6 100 8 200 9 10 11 12 13 14 15 16 17 18 19 20"
        f = M.parse_proc_stat(line)
        self.assertEqual((f["minflt"], f["majflt"]), (100, 200))
        self.assertEqual(f["utime_ticks"] + f["stime_ticks"], 21)

    def test_proc_status_rss_and_pss_missing_is_null(self):
        s = M.parse_proc_status("VmRSS:\t  1024 kB\nVmHWM:\t2048 kB\n")
        self.assertEqual(s["rss_bytes"], 1024 * 1024)
        self.assertIsNone(s["pss_bytes"]); self.assertTrue(any(x.startswith("pss") for x in s["missing"]))
        s2 = M.parse_proc_status("VmRSS:\t1024 kB\nVmHWM:\t2048 kB\n", smaps_rollup="Pss:               512 kB\n")
        self.assertEqual(s2["pss_bytes"], 512 * 1024)

    def test_pressure_and_swap(self):
        p = M.parse_pressure("some avg10=1.23 avg60=4.56 avg300=7.89 total=12345\n")
        self.assertEqual(p["some_total_us"], 12345)
        self.assertEqual(M.parse_swap_used_mb("swap_used_mb=42"), 42)
        self.assertIsNone(M.parse_swap_used_mb("no data"))

    def test_counter_delta_reset_and_missing(self):
        d = M.counter_delta(1000, 2500); self.assertEqual(d["delta"], 1500)
        d = M.counter_delta(2500, 1000); self.assertIsNone(d["delta"]); self.assertIn("reset", d["reason"])
        d = M.counter_delta(None, 1000); self.assertIsNone(d["delta"]); self.assertIn("missing", d["reason"])
        d = M.counter_delta(1000, 1000); self.assertEqual(d["delta"], 0)  # genuine zero != missing

    def test_diskstats_sectors_to_bytes(self):
        # /proc/diskstats: reads_completed reads_merged sectors_read ...
        line = "   8       0 sda 100 0 2048 10 200 0 4096 20 0 5 30 0 0 0 0 0 0"
        d = M.parse_diskstats(line, device="sda")
        self.assertEqual(d["read_bytes"], 2048 * 512); self.assertEqual(d["reads_completed"], 100)

    def test_cache_state_classifier(self):
        self.assertEqual(M.classify_cache({"guest_cold_verified": True, "host_cache_verified_cold": True}), "cold_verified")
        self.assertEqual(M.classify_cache({"guest_cold_verified": True}), "guest_cold_host_unverified")
        self.assertEqual(M.classify_cache({"process_restarted": True, "warm_state_verified": True}), "warm_reuse")
        self.assertEqual(M.classify_cache({}), "unknown")

    def test_output_checks_separate_fields(self):
        r = M.output_checks(content="\n\n85\n", expected_answer="85", reference_content="85",
                            token_ids=None, reference_token_ids=[1], instruction="only number")
        self.assertTrue(r["expected_answer_present"]); self.assertFalse(r["exact_text_match"])
        self.assertIsNone(r["token_agreement"]); self.assertIn("reason", r["token_agreement_detail"])
        self.assertEqual(r["instruction_adherence"], "partial")  # leading blanks then answer then extra? computed below


class TestAnalysisClaims(unittest.TestCase):
    def rows(self):
        base = {"attempt_kind": "sample", "condition_label": "X", "status": "valid"}
        return [dict(base, attempt_id=f"x{i}", decode_tok_s=v) for i, v in enumerate([2.0, 4.0, 9.0])] + \
               [dict(base, attempt_id="xw", decode_tok_s=100.0, attempt_kind="warmup"),
                dict(base, attempt_id="xf", decode_tok_s=100.0, status="failed"),
                dict(base, attempt_id="xd", decode_tok_s=100.0, attempt_kind="diagnostic")]

    def test_stats_exclude_warmup_failed_diagnostic(self):
        s = M.condition_stats(self.rows(), cond_key="condition_label")["X"]
        self.assertEqual((s["valid"], s["attempted"]), (3, 6))
        self.assertEqual(s["median"], 4.0); self.assertEqual(s["range"], [2.0, 9.0])

    def test_singleton_has_null_median_and_not_narratable(self):
        rows = [{"attempt_id": "s1", "attempt_kind": "sample", "condition_label": "S", "status": "valid", "decode_tok_s": 3.0}]
        s = M.condition_stats(rows, cond_key="condition_label")["S"]
        self.assertIsNone(s["median"]); self.assertIsNone(s["range"])
        self.assertEqual(s.get("point_estimate"), 3.0)
        self.assertFalse(M.narration_eligible(s))

    def test_retention_uses_frozen_median_denominator(self):
        reg = M.retention_percent(5.0, 10.0); self.assertEqual(reg, 50.0)
        with self.assertRaises(ValueError): M.retention_percent(5.0, None)
        with self.assertRaises(ValueError): M.retention_percent(5.0, 0)

    def test_claim_ledger_generated_not_hardcoded(self):
        claims = M.build_claims(self.rows(), cond_key="condition_label")
        c = claims[0]
        self.assertEqual(c["median"], 4.0); self.assertIn("x0", c["source_ids"])
        self.assertNotIn("xw", c["source_ids"])
        # mutation: change a value -> claim text/stat must change
        rows2 = self.rows(); rows2[1]["decode_tok_s"] = 40.0
        self.assertNotEqual(M.build_claims(rows2, cond_key="condition_label")[0]["median"], 4.0)

    def test_missing_never_zero_in_stats(self):
        rows = [{"attempt_id": "m1", "attempt_kind": "sample", "condition_label": "M", "status": "valid", "decode_tok_s": None},
                {"attempt_id": "m2", "attempt_kind": "sample", "condition_label": "M", "status": "valid", "decode_tok_s": 4.0},
                {"attempt_id": "m3", "attempt_kind": "sample", "condition_label": "M", "status": "valid", "decode_tok_s": 6.0}]
        s = M.condition_stats(rows, cond_key="condition_label")["M"]
        self.assertEqual(s["valid"], 2); self.assertEqual(s["missing"], 1); self.assertEqual(s["median"], 5.0)

    def test_sanitizer_strips_private(self):
        dirty = "ssh hermes@10.0.0.170 cat /home/hermes/model/x key=ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINmFWcfnXFZ3zsFCjhEH9"
        clean = M.sanitize_text(dirty)
        self.assertNotIn("10.0.0.170", clean); self.assertNotIn("/home/hermes", clean); self.assertNotIn("AAAAC3", clean)

    def test_svg_chart_deterministic(self):
        stats = {"X": {"median": 4.0, "range": [2.0, 9.0], "valid": 3}}
        a = M.make_svg_bar_chart(stats, metric="decode_tok_s", title="t")
        b = M.make_svg_bar_chart(stats, metric="decode_tok_s", title="t")
        self.assertEqual(a, b); self.assertIn("<svg", a); self.assertIn("4.0", a)

    def test_cot_index_structure(self):
        rows = self.rows()
        idx = M.build_cot_index(rows, claims=M.build_claims(rows, cond_key="condition_label"),
                                  pilot_runs=[{"run_id": "r1", "attempt_ids": ["x0"]}])
        self.assertIn("demonstrations", idx); self.assertIn("pickup_list", idx)
        self.assertEqual(idx["demonstrations"][0]["footage_status"], "unavailable_pickup_listed") \
            if idx["demonstrations"] else None


class TestReviewProbes(unittest.TestCase):
    """Regressions for independent-review probes at 6db668ad (both NO-GO)."""
    def test_nan_bool_decode_rejected(self):
        for bad in ({"predicted_n": 64, "predicted_ms": float("nan")},
                    {"predicted_n": 64, "predicted_ms": True},
                    {"predicted_n": 64.5, "predicted_ms": 100}, {"predicted_n": 64, "predicted_ms": "x"}):
            self.assertIsNone(M.decode_rate(bad)["corrected"], bad)

    def test_nan_not_counted_valid(self):
        rows = [{"attempt_id": "a", "attempt_kind": "sample", "condition_label": "X", "status": "valid", "decode_tok_s": float("nan")},
                {"attempt_id": "b", "attempt_kind": "sample", "condition_label": "X", "status": "valid", "decode_tok_s": 4.0},
                {"attempt_id": "c", "attempt_kind": "sample", "condition_label": "X", "status": "valid", "decode_tok_s": 6.0}]
        s = M.condition_stats(rows, cond_key="condition_label")["X"]
        self.assertEqual((s["valid"], s["missing"], s["median"]), (2, 1, 5.0))
        self.assertEqual(s["source_ids"], ["b", "c"])

    def test_manifest_deep_mutations_rejected(self):
        base = TestManifestLedgerTiming().valid_manifest()
        muts = [lambda x: x.update(schema_version=True),
                lambda x: x.update(repetitions_per_cell=0),
                lambda x: x.update(repetitions_per_cell="3"),
                lambda x: x["workload"].update(prompt_sha256="0" * 64),
                lambda x: x["model"].update(sha256="zz"),
                lambda x: x["comparisons"][0].update(numerator="C0"),
                lambda x: x["comparisons"].append(dict(x["comparisons"][0])),
                lambda x: x.update(conditions=[{"id": "C0"}, "junk"])]
        for mut in muts:
            bad = json.loads(json.dumps(base)); mut(bad)
            self.assertNotEqual(M.validate_manifest(bad), [], mut)

    def test_streaming_whitespace_not_visible_and_order_checked(self):
        r = M.streaming_measurements([(10.0, "\n\n"), (10.5, "8")], prompt_done=(9.0, 10.0))
        self.assertAlmostEqual(r["first_visible_s"], 1.5)
        with self.assertRaises(ValueError):
            M.streaming_measurements([(10.5, "8"), (10.0, "x")], prompt_done=(9.0, 10.0))
        r2 = M.streaming_measurements([(100.0, "8"), (101.0, "5")], request_start=99.0)
        self.assertIsInstance(r2["prompt_processing_s"], dict)  # explicit missing, not bogus 0/completion

    def test_scalar_ledger_line_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "l.jsonl"; p.write_text('"hello"\n')
            with self.assertRaises(ValueError): M.read_ledger(p)

    def test_sanitizer_probes(self):
        for dirty in ('password: hunter2', '"api_key": "sekrit"', 'Authorization: Bearer abc123',
                      'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAINmFWcfnXFZ3zsFCjhEH9vmZXKMJzcd+BUo3KlWzFVHYX test',
                      'user:/home/someone/secret', 'https://user:p4ss@example.com/x'):
            out = M.sanitize_text(dirty)
            self.assertNotIn("hunter2", out); self.assertNotIn("sekrit", out); self.assertNotIn("abc123", out)
            self.assertNotIn("AAAAC3", out); self.assertNotIn("/home/someone", out); self.assertNotIn("p4ss", out)

    def test_matched_zero_median_no_crash(self):
        a = {"median": 0.0, "valid": 3, "source_ids": [], "range": None}
        b = {"median": 5.0, "valid": 3, "source_ids": [], "range": None}
        c = M.matched_claim("K", "x", a, b)
        self.assertFalse(c["approved_for_narration"])

    def test_degenerate_range_withheld(self):
        rows = [{"attempt_id": f"r{i}", "attempt_kind": "sample", "condition_label": "D", "status": "valid", "decode_tok_s": 4.0} for i in range(3)]
        s = M.condition_stats(rows, cond_key="condition_label")["D"]
        self.assertIsNone(s["range"]); self.assertEqual(s["median"], 4.0)

    def test_svg_escapes_and_csv_quotes(self):
        stats = {"<x>,y": {"median": 4.0, "range": [2.0, 9.0], "valid": 3, "attempted": 3}}
        svg = M.make_svg_bar_chart(stats)
        self.assertNotIn("<x>", svg)
        self.assertIn('"<x>,y"', M.chart_csv(stats))

    def test_analyzer_one_command_reproduces_pilot_claims(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run([sys.executable, str(ROOT / "tools/issue357-measurement/analyze_pilot.py"),
                                "--ledger", str(ROOT / "tools/issue357-measurement/pilot-evidence/attempt-ledger.jsonl"),
                                "--out", d], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = json.loads((Path(d) / "claim-ledger.json").read_text())
            want = json.loads((ROOT / "tools/issue357-measurement/pilot-evidence/claim-ledger.json").read_text())
            self.assertEqual([c["claim_id"] for c in got["claims"]], [c["claim_id"] for c in want["claims"]])
            self.assertTrue((Path(d) / "cot-index-generated.md").exists())


    def test_round3_blockers(self):
        # degenerate identical replicates: build_claims must not crash
        rows = [{"attempt_id": f"r{i}", "attempt_kind": "sample", "condition_label": "D", "status": "valid", "decode_tok_s": 4.0} for i in range(3)]
        claims = M.build_claims(rows, cond_key="condition_label")
        self.assertEqual(claims[0]["median"], 4.0); self.assertIsNone(claims[0]["range"])
        # pps string must not crash crosscheck
        d = M.decode_rate({"predicted_n": 64, "predicted_ms": 1000, "predicted_per_second": "x"})
        self.assertIsNone(d["crosscheck_abs_err"]); self.assertIsNotNone(d["corrected"])
        # retention strict finite
        for bad in ((float("nan"), 5.0), (5.0, float("inf")), (True, 5.0), (5.0, -0.0)):
            with self.assertRaises(ValueError): M.retention_percent(*bad)
        # cache classifier strict-True only
        self.assertEqual(M.classify_cache({"guest_cold_verified": "false", "host_cache_verified_cold": "false"}), "unknown")
        # sanitizer round-3 probes
        for dirty, secret in (("access_token=sekrit9", "sekrit9"), ("Authorization: Basic dXNlcjpwYXNz", "dXNlcjpwYXNz"),
                              ("cat /Users/alice/secret.txt", "/Users/alice"), ("cat /root/.ssh/id", "/root/")):
            self.assertNotIn(secret, M.sanitize_text(dirty), dirty)
        # collector plan validation (upfront, loud)
        sys.path.insert(0, str(ROOT / "tools" / "issue357-measurement"))
        import collect_pilot as C
        self.assertEqual(C.validate_plan([{"condition_label": "X", "rate_mbit": None}]), [])
        self.assertNotEqual(C.validate_plan([{"condition_label": "X", "calibrate": True}]), [])  # calib needs explicit rate+label
        self.assertEqual(C.validate_plan([{"condition_label": "C", "calibrate": True, "rate_mbit": None}]), [])
        self.assertNotEqual(C.validate_plan([{"condition_label": "X"}]), [])  # missing rate -> no silent carryover
        self.assertNotEqual(C.validate_plan([{"condition_label": "X", "rate_mbit": 100, "action": "start_server"}]), [])
        self.assertNotEqual(C.validate_plan([{"condition_label": "X", "rate_mbit": 100}, {"condition_label": "Y", "rate_mbit": 100, "action": "server"}]), [])


def _fix1_calibration_eligible_claims(manifest, rows):
    """Run the documented analyzer on a synthetic manifest+ledger; return
    {claim_id: claim} and summary. Behavioral surface (no internal APIs)."""
    import subprocess
    with tempfile.TemporaryDirectory() as d:
        mp = Path(d) / "manifest.json"; mp.write_text(json.dumps(manifest))
        lp = Path(d) / "ledger.jsonl"
        lp.write_text("".join(json.dumps(r) + "\n" for r in rows))
        out = Path(d) / "out"
        r = subprocess.run([sys.executable, str(ROOT / "tools/issue357-measurement/analyze_pilot.py"),
                            "--ledger", str(lp), "--out", str(out), "--manifest", str(mp)],
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise AssertionError(f"analyzer failed: {r.stderr}")
        claims = {c["claim_id"]: c for c in json.loads((out / "claim-ledger.json").read_text())["claims"]}
        summary = json.loads((out / "summary.json").read_text())
        return claims, summary


def _fix1_manifest():
    conds = [{"id": "REF_S", "placement": "single", "rate_mbit": None, "backend_sampling": False},
             {"id": "SPLIT0_S", "placement": "split", "rate_mbit": None, "backend_sampling": False},
             {"id": "SPLIT100_S", "placement": "split", "rate_mbit": 100, "backend_sampling": False},
             {"id": "SPLIT100BS_S", "placement": "split", "rate_mbit": 100, "backend_sampling": True},
             {"id": "SPLIT250_S", "placement": "split", "rate_mbit": 250, "backend_sampling": False}]
    comps = [{"id": "K-BS100", "numerator": "SPLIT100BS_S", "denominator": "SPLIT100_S", "formula": "pct"},
             {"id": "K-100-UNSHAPED", "numerator": "SPLIT100_S", "denominator": "SPLIT0_S", "formula": "pct"},
             {"id": "K-SPLIT0-REF", "numerator": "SPLIT0_S", "denominator": "REF_S", "formula": "pct"},
             {"id": "K-250-UNSHAPED", "numerator": "SPLIT250_S", "denominator": "SPLIT0_S", "formula": "pct"}]
    return {"schema_version": 1, "campaign_id": "fix1-campaign", "conditions": conds, "comparisons": comps}


def _fix1_samples():
    rows = []
    specs = {"REF_S": (None, "single"), "SPLIT0_S": (None, "split"),
             "SPLIT100_S": (100, "split"), "SPLIT100BS_S": (100, "split"), "SPLIT250_S": (250, "split")}
    for cond, (rate, placement) in specs.items():
        for i, v in enumerate([4.0, 5.0, 6.0]):
            rows.append({"attempt_id": f"{cond}-{i}", "campaign_id": "fix1-campaign",
                         "attempt_kind": "sample", "status": "valid", "condition_label": cond,
                         "decode_tok_s": v, "configured_rate_mbit": rate, "placement": placement,
                         "network_profile": {"placement": placement, "rate_mbit": rate},
                         "calibration_refs": []})
    return rows


def _fix1_calibration(rate=100, campaign="fix1-campaign", status="valid",
                      rates=(98.5, 97.25), explicit=True, aid=None):
    aid = aid or f"fix1-campaign-CAL{rate}"
    cal = {}
    if rates[0] is not None: cal["lab01_to_lab02_mbps"] = rates[0]
    if rates[1] is not None: cal["lab02_to_lab01_mbps"] = rates[1]
    row = {"attempt_id": aid, "campaign_id": campaign, "attempt_kind": "calibration",
           "status": status, "condition_label": f"CAL-SPLIT{rate}", "calibration": cal}
    if explicit:
        row["network_profile"] = {"placement": "split", "rate_mbit": rate}
        row["configured_rate_mbit"] = rate
        row["placement"] = "split"
    return row


def _with_calibrations(*calibrations):
    # Put the evidence before the samples and bind it explicitly, so FIX1
    # negatives still exercise the particular campaign/profile/rate defect.
    samples = _fix1_samples()
    for sample in samples:
        if sample["configured_rate_mbit"] is not None:
            sample["calibration_refs"] = [c["attempt_id"] for c in calibrations
                                          if c["condition_label"] == f"CAL-SPLIT{sample['configured_rate_mbit']}"]
    return [*calibrations, *samples]


class TestFix1CalibrationEligibility(unittest.TestCase):
    """F01: calibration evidence must fail closed, bound by campaign+profile."""

    def test_absent_calibration_blocks_shaped_claims_preserves_independent(self):
        claims, summary = _fix1_calibration_eligible_claims(_fix1_manifest(), _fix1_samples())
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])
        self.assertFalse(claims["K-100-UNSHAPED"]["approved_for_narration"])
        self.assertFalse(claims["K-250-UNSHAPED"]["approved_for_narration"])
        # calibration-independent comparison (unshaped split vs single) stays approved
        self.assertTrue(claims["K-SPLIT0-REF"]["approved_for_narration"])
        # descriptive numerical estimates are preserved, not deleted
        self.assertIn("pct_change", claims["K-BS100"]["point_estimates"])
        reasons = " ".join(claims["K-BS100"]["calibration"]["reasons"]).lower()
        self.assertIn("missing", reasons)
        self.assertIn("configured", claims["K-BS100"]["limitations"].lower())
        self.assertIn("unverified", claims["K-BS100"]["limitations"].lower())
        self.assertEqual(claims["K-BS100"]["calibration"]["matched_calibration_ids"], [])
        # summary carries the eligibility evaluation deterministically
        self.assertFalse(summary["calibration"]["comparisons"]["K-BS100"]["eligible"])
        self.assertTrue(summary["calibration"]["comparisons"]["K-SPLIT0-REF"]["eligible"])

    def test_unrelated_profile_does_not_satisfy(self):
        rows = _with_calibrations(_fix1_calibration(rate=250))
        claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])   # 250 cal != 100 profile
        self.assertTrue(claims["K-250-UNSHAPED"]["approved_for_narration"])

    def test_wrong_campaign_does_not_satisfy(self):
        rows = _with_calibrations(_fix1_calibration(rate=100, campaign="other-campaign"))
        claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])
        reasons = " ".join(claims["K-BS100"]["calibration"]["reasons"]).lower()
        self.assertIn("campaign", reasons)

    def test_failed_calibration_with_numeric_values_blocks(self):
        rows = _with_calibrations(_fix1_calibration(rate=100, status="failed"))
        claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])
        reasons = " ".join(claims["K-BS100"]["calibration"]["reasons"]).lower()
        self.assertTrue("failed" in reasons or "status" in reasons)

    def test_one_missing_direction_blocks_and_names_it(self):
        rows = _with_calibrations(_fix1_calibration(rate=100, rates=(98.5, None)))
        claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])
        reasons = " ".join(claims["K-BS100"]["calibration"]["reasons"])
        self.assertIn("lab02_to_lab01", reasons)

    def test_invalid_numeric_rates_rejected(self):
        for bad in (True, 0, -5, float("nan"), float("inf")):
            with self.subTest(bad=repr(bad)):
                rows = _with_calibrations(_fix1_calibration(rate=100, rates=(bad, 97.25)))
                claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
                self.assertFalse(claims["K-BS100"]["approved_for_narration"], bad)
                reasons = " ".join(claims["K-BS100"]["calibration"]["reasons"])
                self.assertIn("lab01_to_lab02", reasons, bad)

    def test_partial_profile_coverage_and_fully_valid_coverage(self):
        rows = _with_calibrations(_fix1_calibration(rate=100))
        claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
        self.assertTrue(claims["K-BS100"]["approved_for_narration"])
        self.assertFalse(claims["K-250-UNSHAPED"]["approved_for_narration"])  # 250 uncovered
        self.assertIn("fix1-campaign-CAL100", claims["K-BS100"]["calibration"]["matched_calibration_ids"])
        lim = claims["K-BS100"]["limitations"].lower()
        self.assertIn("achieved", lim); self.assertIn("verified", lim); self.assertIn("configured", lim)
        rows2 = _with_calibrations(_fix1_calibration(rate=100), _fix1_calibration(rate=250))
        claims2, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows2)
        self.assertTrue(claims2["K-BS100"]["approved_for_narration"])
        self.assertTrue(claims2["K-250-UNSHAPED"]["approved_for_narration"])
        self.assertTrue(claims2["K-100-UNSHAPED"]["approved_for_narration"])

    def test_implicit_label_never_retroactively_assigned(self):
        # Historical shape: condition_label CAL-SPLIT100 + numeric rates, but no
        # explicit network-profile binding. Must fail closed.
        rows = _with_calibrations(_fix1_calibration(rate=100, explicit=False))
        claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])

    def test_per_condition_shaped_claim_gated_independent_preserved(self):
        claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), _fix1_samples())
        self.assertFalse(claims["C-SPLIT100_S"]["approved_for_narration"])
        self.assertEqual(claims["C-SPLIT100_S"]["median"], 5.0)  # estimate preserved
        self.assertTrue(claims["C-REF_S"]["approved_for_narration"])
        self.assertTrue(claims["C-SPLIT0_S"]["approved_for_narration"])

    def test_pilot_without_calibration_reproduction_and_medians_unchanged(self):
        import subprocess
        led = ROOT / "tools/issue357-measurement/pilot-evidence/attempt-ledger.jsonl"
        rows = [json.loads(l) for l in led.read_text().splitlines() if l.strip()]
        filt = [r for r in rows if r.get("attempt_kind") != "calibration"]
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "no-cal.jsonl"; p.write_text("".join(json.dumps(r) + "\n" for r in filt))
            out = Path(d) / "out"
            r = subprocess.run([sys.executable, str(ROOT / "tools/issue357-measurement/analyze_pilot.py"),
                                "--ledger", str(p), "--out", str(out)], capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            claims = {c["claim_id"]: c for c in json.loads((out / "claim-ledger.json").read_text())["claims"]}
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])
        self.assertFalse(claims["K-100-UNSHAPED"]["approved_for_narration"])
        self.assertTrue(claims["K-SPLIT0-REF"]["approved_for_narration"])
        # four published primary medians + three matched comparisons unchanged
        self.assertAlmostEqual(claims["C-REF1_S"]["median"], 7.984301089768383, places=9)
        self.assertAlmostEqual(claims["C-SPLIT0_S"]["median"], 6.828445918328968, places=9)
        self.assertAlmostEqual(claims["C-SPLIT100_S"]["median"], 4.582082109747703, places=9)
        self.assertAlmostEqual(claims["C-SPLIT100BS_S"]["median"], 7.476060585994989, places=9)
        self.assertAlmostEqual(claims["K-BS100"]["point_estimates"]["pct_change"], 63.159, places=2)
        self.assertAlmostEqual(claims["K-100-UNSHAPED"]["point_estimates"]["retention_pct"], 67.103, places=2)
        self.assertAlmostEqual(claims["K-SPLIT0-REF"]["point_estimates"]["pct_change"], -14.477, places=2)

    def test_collector_persists_binding_fields(self):
        src = (ROOT / "tools/issue357-measurement/collect_pilot.py").read_text()
        for needle in ("configured_rate_mbit", "network_profile", "calibration_refs"):
            self.assertIn(needle, src, needle)
        self.assertIn("is_valid_achieved_rate", src)


class TestCalibrationAttribution(unittest.TestCase):
    def test_historical_pilot_and_unreferenced_late_calibration(self):
        base = ROOT / "tools/issue357-measurement"
        manifest = json.loads((base / "pilot-manifest.json").read_text())
        rows = M.read_ledger(base / "pilot-evidence/attempt-ledger.jsonl")
        late = {"attempt_id": "late", "campaign_id": manifest["campaign_id"],
                "attempt_kind": "calibration", "condition_label": "CAL-SPLIT100",
                "network_profile": {"placement": "split", "rate_mbit": 100}, "status": "valid",
                "calibration": {"lab01_to_lab02_mbps": 95, "lab02_to_lab01_mbps": 95}}
        altered = [r for r in rows if r.get("attempt_kind") != "calibration"] + [late]
        for name, ledger in (("historical", rows), ("late", altered)):
            with self.subTest(ledger=name):
                claims, _ = _fix1_calibration_eligible_claims(manifest, ledger)
                shaped = [claims[k] for k in ("K-BS100", "K-100-UNSHAPED")]
                self.assertEqual([c["approved_for_narration"] for c in shaped], [False, False])
                for claim in shaped:
                    self.assertEqual(claim["calibration"]["matched_calibration_ids"], [])
                    self.assertIn("pct_change", claim["point_estimates"])
                self.assertTrue(claims["K-SPLIT0-REF"]["approved_for_narration"])

    def test_unrelated_success_cannot_replace_unknown_failed_or_missing_ref(self):
        good = _fix1_calibration(aid="good")
        failed = _fix1_calibration(aid="failed", status="failed")
        for refs in ([], ["unknown"], ["failed"], "good"):
            with self.subTest(refs=refs):
                rows = _with_calibrations(good, failed)
                for row in rows:
                    if row.get("attempt_kind") == "sample":
                        row["calibration_refs"] = refs
                claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
                self.assertFalse(claims["K-BS100"]["approved_for_narration"])
                self.assertEqual(claims["K-BS100"]["calibration"]["matched_calibration_ids"], [])

    def test_completion_must_precede_sample_even_with_early_reservation(self):
        cal, *samples = _with_calibrations(_fix1_calibration(aid="later"))
        reserved = {"attempt_id": "later", "attempt_kind": "reserved", "status": "reserved"}
        first = next(r for r in samples if r["condition_label"] == "SPLIT100_S")
        for rows in (samples + [cal], [reserved, dict(first, status="started"), cal, *samples]):
            with self.subTest(first=rows[0]["attempt_id"]):
                claims, summary = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
                self.assertFalse(claims["K-BS100"]["approved_for_narration"])
                self.assertFalse(summary["calibration"]["conditions"]["SPLIT100_S"]["eligible"])

    def test_every_contributor_must_match_but_excluded_rows_do_not_count(self):
        for changes in ({"calibration_refs": []}, {"campaign_id": "other"},
                        {"network_profile": {"placement": "split", "rate_mbit": 250}}):
            with self.subTest(changes=changes):
                rows = _with_calibrations(_fix1_calibration())
                sample = next(r for r in rows if r["condition_label"] == "SPLIT100BS_S")
                sample.update(changes)
                claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
                self.assertFalse(claims["K-BS100"]["approved_for_narration"])
                self.assertFalse(claims["C-SPLIT100BS_S"]["approved_for_narration"])
                self.assertTrue(claims["K-100-UNSHAPED"]["approved_for_narration"])
                self.assertEqual(claims["C-SPLIT100BS_S"]["median"], 5.0)
                sample["decode_tok_s"] = None
                claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
                self.assertTrue(claims["K-BS100"]["approved_for_narration"])

    def test_rate_only_pilot_cannot_silently_record_delay_as_zero(self):
        import collect_pilot as C
        for calibration in (True, False):
            step = {"calibrate": calibration, "condition_label": "split", "rate_mbit": 1000}
            self.assertEqual(C.validate_plan([dict(step, added_rtt_ms=0)]), [])
            self.assertTrue(C.validate_plan([dict(step, added_rtt_ms=5)]))

    def test_wrong_rate_even_if_referenced(self):
        rows = _with_calibrations(_fix1_calibration(rate=250))
        for sample in rows[1:]:
            sample["calibration_refs"] = [rows[0]["attempt_id"]]
        claims, _ = _fix1_calibration_eligible_claims(_fix1_manifest(), rows)
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])
        self.assertTrue(claims["K-250-UNSHAPED"]["approved_for_narration"])

    def test_same_rate_different_delay_needs_distinct_prior_references(self):
        manifest = _fix1_manifest()
        delays = {"SPLIT100_S": 0, "SPLIT100BS_S": 5}
        for cond in manifest["conditions"]:
            if cond["id"] in delays:
                cond.update(rate_mbit=1000, added_rtt_ms=delays[cond["id"]])
        zero = _fix1_calibration(rate=1000, aid="zero")
        delayed = _fix1_calibration(rate=1000, aid="delayed")
        delayed["network_profile"]["added_rtt_ms"] = 5
        rows = [zero, delayed, _fix1_calibration(rate=1000, aid="unused"), *_fix1_samples()]
        for row in rows:
            if row["condition_label"] in delays:
                row["configured_rate_mbit"] = 1000
                row["network_profile"].update(rate_mbit=1000, added_rtt_ms=delays[row["condition_label"]])
                row["calibration_refs"] = ["zero"]
        claims, _ = _fix1_calibration_eligible_claims(manifest, rows)
        self.assertFalse(claims["K-BS100"]["approved_for_narration"])
        self.assertTrue(claims["K-100-UNSHAPED"]["approved_for_narration"])
        for row in rows:
            if row["condition_label"] == "SPLIT100BS_S":
                row["calibration_refs"] = ["delayed"]
        claims, summary = _fix1_calibration_eligible_claims(manifest, rows)
        self.assertTrue(claims["K-BS100"]["approved_for_narration"])
        evaluation = claims["K-BS100"]["calibration"]
        self.assertEqual(evaluation, summary["calibration"]["comparisons"]["K-BS100"])
        self.assertCountEqual(evaluation["matched_calibration_ids"], ["zero", "delayed"])
        self.assertEqual({p["added_rtt_ms"] for p in evaluation["required_profiles"]}, {0, 5})


class TestFix1StreamingGaps(unittest.TestCase):
    """F02: inter_token_gaps_s from nonempty content events; visible gaps separate."""

    def test_whitespace_between_visible_events(self):
        r = M.streaming_measurements([(1.0, "a"), (1.5, " "), (2.0, "b")], request_start=0)
        self.assertEqual(r["inter_token_gaps_s"], [0.5, 0.5])
        self.assertEqual(r["inter_visible_content_gaps_s"], [1.0])
        self.assertAlmostEqual(r["first_visible_s"], 1.0)
        self.assertEqual(r["token_event_times"], [1.0, 1.5, 2.0])
        self.assertEqual(r["visible_event_times"], [1.0, 2.0])

    def test_leading_newlines_first_visible_skips_whitespace(self):
        r = M.streaming_measurements([(1.0, "\n\n"), (2.0, "a")], request_start=0)
        self.assertAlmostEqual(r["first_visible_s"], 2.0)
        self.assertEqual(r["inter_token_gaps_s"], [1.0])
        self.assertEqual(r["inter_visible_content_gaps_s"], [])

    def test_consecutive_whitespace_events(self):
        r = M.streaming_measurements([(1.0, "a"), (1.25, " "), (1.5, "\n"), (2.0, "b")], request_start=0)
        self.assertEqual(r["inter_token_gaps_s"], [0.25, 0.25, 0.5])
        self.assertEqual(r["inter_visible_content_gaps_s"], [1.0])

    def test_whitespace_only_stream(self):
        r = M.streaming_measurements([(1.0, " "), (1.5, "\n")], request_start=0)
        self.assertIsNone(r["first_visible_s"])
        self.assertEqual(r["inter_token_gaps_s"], [0.5])
        self.assertEqual(r["inter_visible_content_gaps_s"], [])

    def test_empty_metadata_events_excluded(self):
        r = M.streaming_measurements([(1.0, "a"), (1.5, ""), (2.0, "b")], request_start=0)
        self.assertEqual(r["token_event_times"], [1.0, 2.0])
        self.assertEqual(r["inter_token_gaps_s"], [1.0])

    def test_single_event_no_gaps(self):
        r = M.streaming_measurements([(1.0, "a")], request_start=0)
        self.assertEqual(r["inter_token_gaps_s"], [])
        self.assertEqual(r["inter_visible_content_gaps_s"], [])
        self.assertAlmostEqual(r["first_visible_s"], 1.0)

    def test_ordinary_visible_stream(self):
        r = M.streaming_measurements([(1.0, "a"), (1.5, "b"), (2.5, "c")], request_start=0)
        self.assertEqual(r["inter_token_gaps_s"], [0.5, 1.0])
        self.assertEqual(r["inter_visible_content_gaps_s"], [0.5, 1.0])

    def test_prompt_processing_never_completion_substitute(self):
        r = M.streaming_measurements([(1.0, "a"), (2.0, "b")], request_start=0)
        self.assertIsInstance(r["prompt_processing_s"], dict)
        self.assertIsNone(r["prompt_processing_s"]["value"])
        joined = " ".join(r.get("timing_limitations", [])).lower()
        self.assertIn("token", joined)
        self.assertIn("prompt", joined)
        doc = M.streaming_measurements.__doc__ or ""
        self.assertIn("request_start", doc)
        self.assertNotIn("(request_start, request_start) if prompt end is", doc)


if __name__ == "__main__":
    unittest.main()
