"""Issue #354 evidence correction regressions (offline, stdlib only).

Reproduces the two original defects before correction:
1. harness decode_tok_s used predicted_n (=64) over predicted_ms, but the
   upstream predicted_ms interval spans only predicted_n-1 decode steps
   (first token comes from the prompt batch logits). Upstream
   predicted_per_second already uses n_gen_steps() = n_gen - 1
   (llama.cpp b12969 tools/server/server-common.h).
2. Latency penalty compared N3 against unshaped N0 instead of the matched
   equal-bandwidth control N1 (both 1000 Mbps configured).

All expected values are recomputed from the committed raw samples and the
recovered one-token diagnostic observations; nothing is taken from memory.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import shutil
import statistics
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EV = ROOT / "tools" / "issue354-evidence"


def load_samples():
    rows = []
    for path in sorted(EV.glob("samples-*.json")):
        for line in path.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                rec["_source_file"] = path.name
                rows.append(rec)
    return rows


def by_profile(rows):
    grouped = {}
    for rec in rows:
        grouped.setdefault(rec["profile"], []).append(rec)
    return grouped


def upstream_decode(rec):
    return rec["timings"]["predicted_per_second"]


def legacy_decode(rec):
    """Original harness formula: predicted_n / predicted_ms."""
    t = rec["timings"]
    return t["predicted_n"] / (t["predicted_ms"] / 1000.0)


class DecodeTimingTests(unittest.TestCase):
    def test_crosscheck_n_minus_1_matches_upstream_for_every_sample(self):
        for rec in load_samples():
            t = rec["timings"]
            calc = (t["predicted_n"] - 1) / (t["predicted_ms"] / 1000.0)
            self.assertAlmostEqual(calc, t["predicted_per_second"], places=9)

    def test_legacy_formula_overstates_by_64_over_63(self):
        for rec in load_samples():
            self.assertAlmostEqual(
                legacy_decode(rec) / upstream_decode(rec), 64 / 63, places=6)

    def test_corrected_medians_match_dispatch_values(self):
        grouped = by_profile(load_samples())
        expected = {
            "B0": 5.9032, "N0": 6.5821, "N0R": 6.5963, "N1": 6.5382,
            "N2": 4.6319, "N3": 6.3447, "N4": 2.1564, "N2BS": 7.4304,
        }
        for profile, want in expected.items():
            med = statistics.median(upstream_decode(r) for r in grouped[profile])
            self.assertAlmostEqual(med, want, places=4, msg=profile)

    def test_mem24warm_included(self):
        grouped = by_profile(load_samples())
        self.assertEqual(len(grouped["MEM24WARM"]), 1)
        self.assertAlmostEqual(
            upstream_decode(grouped["MEM24WARM"][0]), 2.2391, places=4)

    def test_harness_exposes_corrected_and_legacy_formulas(self):
        spec = importlib.util.spec_from_file_location("issue354_harness", EV / "harness.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        timings = {"predicted_n": 64, "predicted_ms": 9600.0,
                   "predicted_per_second": 6.5625}
        self.assertAlmostEqual(module.corrected_decode_tok_s(timings), 6.5625)
        self.assertAlmostEqual(
            module.legacy_decode_tok_s(timings), 64 / 9.6, places=3)
        # First-token semantics: 1 generated token has zero decode steps.
        self.assertEqual(
            module.corrected_decode_tok_s(
                {"predicted_n": 1, "predicted_ms": 100.0}), 0.0)


class MatchedControlTests(unittest.TestCase):
    def med(self, grouped, profile):
        return statistics.median(upstream_decode(r) for r in grouped[profile])

    def test_latency_penalty_uses_n1_not_n0(self):
        grouped = by_profile(load_samples())
        matched = 100 * (self.med(grouped, "N1") - self.med(grouped, "N3")) / self.med(grouped, "N1")
        wrong_control = 100 * (self.med(grouped, "N0") - self.med(grouped, "N3")) / self.med(grouped, "N0")
        self.assertAlmostEqual(matched, 2.959, places=3)
        # The original (unmatched) control gives a materially different value.
        self.assertGreater(abs(wrong_control - matched), 0.5)
        token_ms = lambda v: 1000.0 / v  # noqa: E731
        self.assertAlmostEqual(
            token_ms(self.med(grouped, "N3")) - token_ms(self.med(grouped, "N1")),
            4.664, places=3)

    def test_backend_sampling_matched_comparison(self):
        grouped = by_profile(load_samples())
        improvement = 100 * (self.med(grouped, "N2BS") - self.med(grouped, "N2")) / self.med(grouped, "N2")
        self.assertAlmostEqual(improvement, 60.416, places=3)
        wall = lambda p: statistics.median(r["wall_s"] for r in grouped[p])  # noqa: E731
        self.assertAlmostEqual(wall("N2"), 17.520, places=3)
        self.assertAlmostEqual(wall("N2BS"), 12.453, places=3)
        self.assertAlmostEqual(100 * (1 - wall("N2BS") / wall("N2")), 28.921, places=3)


class PayloadDiagnosticTests(unittest.TestCase):
    def diag(self):
        return json.loads((EV / "diagnostic.json").read_text())

    def slope(self, pair, key):
        one, sixtyfour = pair["one_token"], pair["sixtyfour_token"]
        return (sixtyfour[key] - one[key]) / 63.0

    def intercept(self, pair, key):
        return pair["one_token"][key] - self.slope(pair, key)

    def test_default_decode_slopes(self):
        pair = self.diag()["default_cpu_sampled"]
        self.assertAlmostEqual(self.slope(pair, "lab01_tx_bytes"), 56001.94, places=2)
        self.assertAlmostEqual(self.slope(pair, "lab01_rx_bytes"), 995491.81, places=2)

    def test_backend_sampled_decode_slopes_and_ratio(self):
        doc = self.diag()
        bs = doc["backend_sampled"]
        self.assertAlmostEqual(self.slope(bs, "lab01_rx_bytes"), 1307.14, places=2)
        ratio = self.slope(doc["default_cpu_sampled"], "lab01_rx_bytes") / self.slope(bs, "lab01_rx_bytes")
        self.assertAlmostEqual(ratio, 761.6, places=1)

    def test_zero_token_extrapolated_intercepts(self):
        doc = self.diag()
        self.assertAlmostEqual(
            self.intercept(doc["default_cpu_sampled"], "lab01_rx_bytes"),
            30774082.19, places=2)
        self.assertAlmostEqual(
            self.intercept(doc["backend_sampled"], "lab01_rx_bytes"),
            30774420.86, places=2)

    def test_original_995650_is_not_exactly_reproducible(self):
        # Published report value differs from its own recovered pair by
        # 158.19 B/token (0.016%); corrected value must be used.
        pair = self.diag()["default_cpu_sampled"]
        self.assertAlmostEqual(995650 - self.slope(pair, "lab01_rx_bytes"), 158.19, places=2)


class LedgerAndCorrectnessTests(unittest.TestCase):
    def test_attempt_ledger_covers_all_attempts_with_unique_ids(self):
        ledger = [json.loads(l) for l in (EV / "attempt-ledger.jsonl").read_text().splitlines() if l.strip()]
        ids = [r["attempt_id"] for r in ledger]
        self.assertEqual(len(ids), len(set(ids)))
        # 32 committed samples + 4 diagnostic completions.
        self.assertEqual(len(ledger), 36)
        kinds = {}
        for r in ledger:
            kinds[r["attempt_kind"]] = kinds.get(r["attempt_kind"], 0) + 1
        self.assertEqual(kinds.get("sample"), 32)
        self.assertEqual(kinds.get("diagnostic"), 4)

    def test_all_32_contents_byte_identical_and_start_with_85(self):
        rows = load_samples()
        self.assertEqual(len(rows), 32)
        contents = {r["content"] for r in rows}
        self.assertEqual(len(contents), 1)
        content = next(iter(contents))
        self.assertTrue(content.lstrip().startswith("85"))
        # Generated material continues after the answer; exact-text
        # agreement only, no token IDs are present in the records.
        self.assertGreater(len(content), 2)
        for r in rows:
            self.assertNotIn("token_ids", r)

    def test_committed_samples_unchanged(self):
        manifest = {}
        for line in (EV / "SHA256SUMS").read_text().splitlines():
            if line.strip() and not line.startswith("#"):
                digest, name = line.split(None, 1)
                manifest[name.strip()] = digest
        for name, digest in manifest.items():
            if name.startswith("samples-"):
                actual = hashlib.sha256((EV / name).read_bytes()).hexdigest()
                self.assertEqual(actual, digest, name)


class BandwidthModelTests(unittest.TestCase):
    def test_lsq_model_and_threshold(self):
        grouped = by_profile(load_samples())
        med = {p: statistics.median(upstream_decode(r) for r in grouped[p])
               for p in ("N1", "N2", "N4")}
        rates = {"N1": 960.4, "N2": 97.3, "N4": 24.7}  # achieved Mbps, averaged
        xs = [8 / (rates[p] * 1e6) for p in med]
        ys = [1 / med[p] for p in med]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
        intercept = my - slope * mx
        self.assertAlmostEqual(slope, 994966.25, places=2)
        self.assertAlmostEqual(intercept * 1000, 140.07, places=2)
        n0 = statistics.median(upstream_decode(r) for r in grouped["N0"])
        threshold = slope * 8 / (1 / (0.9 * n0) - intercept) / 1e6
        self.assertAlmostEqual(threshold, 277.0, places=0)



class DiagnosticInterceptSemanticsTests(unittest.TestCase):
    """F06: B(N) = B1 + (N-1)*D. B1 is the observed one-token total;
    the zero-token intercept is an extrapolation, not measured prefill."""

    EXPECTED_B1 = {
        "default_cpu_sampled": (2535901, 31769574),
        "backend_sampled": (2568993, 30775728),
    }

    def chart_diag(self):
        return json.loads((EV / "chart-data.json").read_text())["diagnostics"]

    def test_b1_plus_n_minus_1_d_reconstruction_both_modes_directions(self):
        diag = json.loads((EV / "diagnostic.json").read_text())
        chart = self.chart_diag()
        for mode, (b1_tx, b1_rx) in self.EXPECTED_B1.items():
            pair = diag[mode]
            self.assertEqual(pair["one_token"]["lab01_tx_bytes"], b1_tx, mode)
            self.assertEqual(pair["one_token"]["lab01_rx_bytes"], b1_rx, mode)
            entry = chart[mode]
            for direction, key, b1, b64 in (
                ("tx", "lab01_tx_bytes", b1_tx, pair["sixtyfour_token"]["lab01_tx_bytes"]),
                ("rx", "lab01_rx_bytes", b1_rx, pair["sixtyfour_token"]["lab01_rx_bytes"]),
            ):
                d = (b64 - b1) / 63.0
                self.assertAlmostEqual(
                    entry[f"one_token_total_{direction}_bytes"], b1, msg=f"{mode} B1 {direction}")
                self.assertAlmostEqual(
                    entry[f"decode_{direction}_bytes_per_additional_decode_interval"],
                    d, places=6, msg=f"{mode} D {direction}")
                # Reconstruction at N=1 and N=64 from the chart-data model.
                self.assertAlmostEqual(b1 + (1 - 1) * d, b1)
                self.assertAlmostEqual(b1 + (64 - 1) * d, b64, places=6)
                # Intercept retained only as zero-token extrapolation: B1 - D.
                self.assertAlmostEqual(
                    entry[f"zero_token_extrapolated_intercept_{direction}_bytes"],
                    b1 - d, places=6, msg=f"{mode} intercept {direction}")
        # Preserved derived values: slopes and reduction factor.
        self.assertAlmostEqual(
            chart["default_cpu_sampled"]["decode_rx_bytes_per_additional_decode_interval"],
            995491.81, places=2)
        self.assertAlmostEqual(
            chart["backend_sampled"]["decode_rx_bytes_per_additional_decode_interval"],
            1307.14, places=2)
        self.assertAlmostEqual(chart["reduction_factor_rx"], 761.6, places=1)

    def test_no_unqualified_prefill_attribution_of_intercept(self):
        chart_text = (EV / "chart-data.json").read_text()
        ledger_text = (EV / "claim-ledger.json").read_text()
        summary_text = (EV / "analysis-summary-corrected.txt").read_text()
        report_text = (ROOT / "docs" / "implementation"
                       / "issue354-qwen4-network-sensitivity.md").read_text()
        diag_doc = json.loads((EV / "diagnostic.json").read_text())
        definitions_text = json.dumps(diag_doc.get("definitions", {}))
        combined = chr(10).join([chart_text, ledger_text, summary_text,
                              report_text, definitions_text])
        for forbidden in (
            "prefill_tx_intercept", "prefill_rx_intercept",
            "Prefill intercept", "prefill intercept",
            "modeled 20-token prompt-processing traffic",
            "measured prefill traffic intercept",
            "unchanged prefill traffic intercept",
            "identical isolated prefill",
        ):
            self.assertNotIn(forbidden, combined)
        # The extrapolated intercept, where retained, must be labeled as
        # mathematical extrapolation with no established phase attribution.
        for mode in ("default_cpu_sampled", "backend_sampled"):
            semantics = self.chart_diag()[mode][
                "zero_token_extrapolated_intercept_semantics"].lower()
            self.assertIn("extrapolat", semantics, mode)
            self.assertIn("prefill", semantics, mode)
        self.assertIn("extrapolat", definitions_text.lower())
        # Measured prompt-processing throughput is reported separately
        # from inferred traffic composition (prompt tok/s medians exist).
        summary = json.loads((EV / "summary-corrected.json").read_text())
        for profile in ("N2", "N2BS"):
            self.assertIn("prompt_tok_s_upstream", summary[profile])


class ClaimLedgerStatisticalIntegrityTests(unittest.TestCase):
    """F07: generated statistics; no invented pooled medians; no point
    estimate duplicated as an observed range; null + reason."""

    def claims(self):
        doc = json.loads((EV / "claim-ledger.json").read_text())
        return {c["claim_id"]: c for c in doc["claims"]}

    def test_no_invented_pooled_median_for_chronological_mem24(self):
        claim = self.claims()["C-MEM24"]
        self.assertIsNone(claim["median"])
        self.assertTrue(claim.get("median_null_reason"))
        self.assertIsNone(claim["range"])
        self.assertTrue(claim.get("range_null_reason"))
        chrono = claim["per_configuration_chronology"]
        grouped = by_profile(load_samples())
        self.assertEqual(
            chrono["split"]["warmup_decode_tok_s_in_ts_order"],
            [upstream_decode(r) for r in grouped["MEM24WARM"]])
        self.assertEqual(
            chrono["split"]["timed_decode_tok_s_in_ts_order"],
            [upstream_decode(r) for r in grouped["MEM24B1"]])
        self.assertEqual(
            chrono["single_vm"]["warmup_decode_tok_s_in_ts_order"],
            [upstream_decode(r) for r in grouped["MEM24B0WARM"]])
        self.assertEqual(
            chrono["single_vm"]["timed_decode_tok_s_in_ts_order"],
            [upstream_decode(r) for r in grouped["MEM24B0"]])

    def test_no_duplicated_point_estimate_masquerading_as_range(self):
        claims = self.claims()
        for cid in ("C-LATENCY", "C-BS100", "C-BW-MODEL", "C-PAYLOAD",
                    "C-LOGITS-SIZE", "C-BS-UNRESTRICTED", "C-PAYLOAD-ORIGINAL"):
            claim = claims[cid]
            self.assertIsNone(claim["range"], cid)
            self.assertTrue(claim.get("range_null_reason"), cid)
            self.assertTrue(claim.get("point_estimates"), cid)
        # Generic invariant across every claim: a present range is a real
        # observed range (lo < hi), and every null statistic has a reason.
        for cid, claim in claims.items():
            if claim.get("median") is None:
                self.assertTrue(claim.get("median_null_reason"), cid)
            if claim.get("range") is None:
                self.assertTrue(claim.get("range_null_reason"), cid)
            else:
                self.assertLess(claim["range"][0], claim["range"][1], cid)

    def test_payload_claim_uses_per_mode_diagnostics_not_pooled_median(self):
        claim = self.claims()["C-PAYLOAD"]
        self.assertIsNone(claim["median"])
        per_mode = claim["per_mode_diagnostics"]
        self.assertAlmostEqual(
            per_mode["default_cpu_sampled"]["decode_rx_bytes_per_additional_decode_interval"],
            995491.81, places=2)
        self.assertAlmostEqual(
            per_mode["backend_sampled"]["decode_rx_bytes_per_additional_decode_interval"],
            1307.14, places=2)
        self.assertEqual(
            per_mode["default_cpu_sampled"]["one_token_total_rx_bytes"], 31769574)
        self.assertEqual(
            per_mode["backend_sampled"]["one_token_total_tx_bytes"], 2568993)

    def test_comparison_claims_carry_per_condition_statistics(self):
        claims = self.claims()
        for cid, profiles in (("C-LATENCY", ("N1", "N3")),
                              ("C-BS100", ("N2", "N2BS"))):
            per_condition = claims[cid]["per_condition"]
            for profile in profiles:
                self.assertIn(profile, per_condition)
                self.assertIn("decode_median_tok_s", per_condition[profile])
                self.assertIn("decode_range_tok_s", per_condition[profile])
                self.assertIn("n", per_condition[profile])


class MutationRegenerationTests(unittest.TestCase):
    """F07 item 5: changing a source measurement in an isolated fixture
    changes the calculated statistics and the generated narrative."""

    def _prepare_fixture(self, dest):
        dest.mkdir(parents=True)
        for path in EV.glob("samples-*.json"):
            shutil.copy2(path, dest / path.name)
        for name in ("diagnostic.json", "network-calibration.json",
                     "campaign-manifest.json", "analyze_corrected.py"):
            shutil.copy2(EV / name, dest / name)

    def _regenerate(self, dest):
        proc = subprocess.run(
            [sys.executable, "analyze_corrected.py"], cwd=dest,
            capture_output=True, text=True, timeout=120)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_source_mutation_changes_statistics_and_narrative(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "ev"
            self._prepare_fixture(dest)
            self._regenerate(dest)
            base_chart = json.loads((dest / "chart-data.json").read_text())
            base_claims = {c["claim_id"]: c for c in
                           json.loads((dest / "claim-ledger.json").read_text())["claims"]}
            base_summary_txt = (dest / "analysis-summary-corrected.txt").read_text()

            # Mutate one diagnostic source measurement: +63000 B on the
            # CPU-sampled 64-token return total => D_rx increases by 1000.
            diag = json.loads((dest / "diagnostic.json").read_text())
            diag["default_cpu_sampled"]["sixtyfour_token"]["lab01_rx_bytes"] += 63000
            (dest / "diagnostic.json").write_text(json.dumps(diag, indent=1) + "\n")
            self._regenerate(dest)
            mut_chart = json.loads((dest / "chart-data.json").read_text())
            base_d = base_chart["diagnostics"]["default_cpu_sampled"][
                "decode_rx_bytes_per_additional_decode_interval"]
            mut_d = mut_chart["diagnostics"]["default_cpu_sampled"][
                "decode_rx_bytes_per_additional_decode_interval"]
            self.assertAlmostEqual(mut_d - base_d, 1000.0, places=6)
            mut_claims = {c["claim_id"]: c for c in
                          json.loads((dest / "claim-ledger.json").read_text())["claims"]}
            self.assertNotEqual(base_claims["C-PAYLOAD"]["claim"],
                                mut_claims["C-PAYLOAD"]["claim"])
            self.assertIn(f"{mut_d:.2f}", mut_claims["C-PAYLOAD"]["claim"])
            self.assertNotEqual(
                base_summary_txt,
                (dest / "analysis-summary-corrected.txt").read_text())

            # Mutate one timed sample decode measurement: N0 median moves.
            base_summary = json.loads((dest / "summary-corrected.json").read_text())
            n0_path = dest / "samples-N0.json"
            rows = [json.loads(l) for l in n0_path.read_text().splitlines() if l.strip()]
            for row in rows:
                row["timings"]["predicted_per_second"] *= 2.0
                row["timings"]["predicted_ms"] /= 2.0
            n0_path.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
            self._regenerate(dest)
            mut_summary = json.loads((dest / "summary-corrected.json").read_text())
            self.assertAlmostEqual(
                mut_summary["N0"]["decode_tok_s"]["median"],
                2.0 * base_summary["N0"]["decode_tok_s"]["median"], places=9)


if __name__ == "__main__":
    unittest.main()
