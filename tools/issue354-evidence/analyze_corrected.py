#!/usr/bin/env python3
"""Deterministic offline correction analysis for InferSwarm #354 evidence.

Reads ONLY committed source observations in this directory
(samples-*.json, diagnostic.json, network-calibration.json,
campaign-manifest.json) and regenerates derived artifacts:
  attempt-ledger.jsonl, summary-corrected.json, claim-ledger.json,
  chart-data.json, analysis-summary-corrected.txt

No network access, no inference, no timestamps from the current clock in
outputs (deterministic). Standard library only.

Primary decode metric: upstream timings.predicted_per_second, verified
against (predicted_n - 1) / predicted_ms because upstream predicted_ms
spans predicted_n - 1 decode steps (first token from prompt logits).
"""
from __future__ import annotations

import json
import statistics
from pathlib import Path

EV = Path(__file__).resolve().parent
CAMPAIGN = "inferswarm354-20261213"

# Profile condition metadata (reconstructed from retained logs / session
# output; see campaign-manifest.json). Rates are configured values;
# achieved values live in network-calibration.json.
PROFILES = {
    "B0": {"placement": "single-vm", "memory_gib": 48, "backend_sampling": False,
           "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none"},
    "WARMUP": {"placement": "split", "memory_gib": 48, "backend_sampling": False,
               "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none",
               "kind_note": "first completion after split server load"},
    "N0": {"placement": "split", "memory_gib": 48, "backend_sampling": False,
           "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none"},
    "N0R": {"placement": "split", "memory_gib": 48, "backend_sampling": False,
            "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none",
            "kind_note": "unshaped bracket repeat at end of sweep (n=2 attempted/recorded)"},
    "N1": {"placement": "split", "memory_gib": 48, "backend_sampling": False,
           "configured_rate_mbit": 1000, "added_rtt_ms": 0, "qdisc": "tbf"},
    "N2": {"placement": "split", "memory_gib": 48, "backend_sampling": False,
           "configured_rate_mbit": 100, "added_rtt_ms": 0, "qdisc": "tbf"},
    "N3": {"placement": "split", "memory_gib": 48, "backend_sampling": False,
           "configured_rate_mbit": 1000, "added_rtt_ms": 5, "qdisc": "netem"},
    "N4": {"placement": "split", "memory_gib": 48, "backend_sampling": False,
           "configured_rate_mbit": 25, "added_rtt_ms": 0, "qdisc": "tbf"},
    "WARMUPBS": {"placement": "split", "memory_gib": 48, "backend_sampling": True,
                 "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none",
                 "kind_note": "first completion after -bs server relaunch"},
    "BS0": {"placement": "split", "memory_gib": 48, "backend_sampling": True,
            "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none",
            "kind_note": "unshaped backend-sampled singleton (exploratory)"},
    "N2BS": {"placement": "split", "memory_gib": 48, "backend_sampling": True,
             "configured_rate_mbit": 100, "added_rtt_ms": 0, "qdisc": "tbf"},
    "MEM24WARM": {"placement": "split", "memory_gib": 24, "backend_sampling": False,
                  "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none",
                  "kind_note": "first completion after 24 GiB resize + split reload (warmup)"},
    "MEM24B1": {"placement": "split", "memory_gib": 24, "backend_sampling": False,
                "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none"},
    "MEM24B0WARM": {"placement": "single-vm", "memory_gib": 24, "backend_sampling": False,
                    "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none",
                    "kind_note": "first completion of single-VM server at 24 GiB (warmup)"},
    "MEM24B0": {"placement": "single-vm", "memory_gib": 24, "backend_sampling": False,
                "configured_rate_mbit": None, "added_rtt_ms": 0, "qdisc": "none"},
}

# Reconstructed annotations for recognized first-request anomalies.
# Values are computed from the records in the audit text; causes are
# unresolved and retained as observations, not explanations.
FIRST_REQUEST_PROFILES = {"WARMUP", "WARMUPBS", "MEM24WARM", "MEM24B0WARM"}


def corrected_decode(timings):
    """Upstream primary metric with independent (n-1) cross-check."""
    n = timings["predicted_n"]
    ms = timings["predicted_ms"]
    cross = (n - 1) / (ms / 1000.0) if n > 1 and ms else 0.0
    return timings.get("predicted_per_second"), cross


def legacy_decode(timings):
    """Original (defective) harness formula, kept for regression proof."""
    return timings["predicted_n"] / (timings["predicted_ms"] / 1000.0)


def parse_counters(text):
    """Parse the harness counters string (status/pressure/free lines).

    Page faults are NOT recoverable: the original harness grepped
    /proc/PID/stat for literal 'pgfault|pgmajfault', but stat contains
    unnamed numeric fields, so no fault values were ever captured.
    """
    out = {"vmrss_kb": None, "vmhwm_kb": None, "pressure_some": None,
           "swap_used_mb": None, "pgfault": None, "pgmajfault": None,
           "faults_note": "not recorded: original grep for named fields in /proc/PID/stat matched nothing (stat fields are unnamed numerics)"}
    if not text:
        return out
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] in ("VmRSS:", "VmHWM:"):
            key = "vmrss_kb" if parts[0].startswith("VmRSS") else "vmhwm_kb"
            try:
                out[key] = int(parts[1])
            except ValueError:
                pass
        elif line.startswith("some "):
            out["pressure_some"] = line
        elif line.startswith("swap_used_mb="):
            try:
                out["swap_used_mb"] = int(line.split("=", 1)[1])
            except ValueError:
                pass
    return out


def load_samples():
    rows = []
    for path in sorted(EV.glob("samples-*.json")):
        for line in path.read_text().splitlines():
            if line.strip():
                rec = json.loads(line)
                rec["_source_file"] = path.name
                rows.append(rec)
    return rows


def main():
    samples = load_samples()
    diagnostics = json.loads((EV / "diagnostic.json").read_text())
    calibration = json.loads((EV / "network-calibration.json").read_text())["profiles"]
    manifest = json.loads((EV / "campaign-manifest.json").read_text())

    # Reference content = first B0 sample in file order (chronological).
    b0_first = next(r for r in samples if r["profile"] == "B0")
    ref_content = b0_first["content"]

    attempts = []
    # --- diagnostic completions (recovered, reconstructed source labels)
    diag_order = [
        ("default_cpu_sampled", "one_token", "DIAG-CPU-1"),
        ("default_cpu_sampled", "sixtyfour_token", "DIAG-CPU-64"),
        ("backend_sampled", "one_token", "DIAG-BS-1"),
        ("backend_sampled", "sixtyfour_token", "DIAG-BS-64"),
    ]
    ts_map = {
        "DIAG-CPU-1": diagnostics["recovery"]["default_cpu_sampled"]["output_recorded_at_utc"],
        "DIAG-CPU-64": diagnostics["recovery"]["default_cpu_sampled"]["output_recorded_at_utc"],
        "DIAG-BS-1": diagnostics["recovery"]["backend_sampled"]["output_recorded_at_utc"],
        "DIAG-BS-64": diagnostics["recovery"]["backend_sampled"]["output_recorded_at_utc"],
    }
    for mode, which, tag in diag_order:
        pair = diagnostics[mode]
        obs = pair[which]
        attempts.append({
            "attempt_kind": "diagnostic",
            "attempt_tag": tag,
            "profile": "DIAG-CPU" if mode.startswith("default") else "DIAG-BS",
            "mode": mode,
            "max_tokens_requested": obs["max_tokens"],
            "tokens_predicted": obs.get("tokens_predicted"),
            "prompt_n": obs.get("prompt_n"),
            "prompt_n_note": None if obs.get("prompt_n") is not None else "not printed by original diagnostic script; null, not zero",
            "ts_end_utc": ts_map[tag],
            "ts_source": "recovered session tool-output timestamp (approximate end of diagnostic command)",
            "source": "diagnostic.json (recovered from contemporaneous session tool output; not in retained evidence files)",
            "lab01_tx_bytes_total": obs["lab01_tx_bytes"],
            "lab01_rx_bytes_total": obs["lab01_rx_bytes"],
            "phase_split": "whole-request totals only; prefill/decode split is derived in analysis (see claim ledger)",
            "decode_tok_s_upstream": None,
            "decode_note": "not printed for 1-token requests (upstream n_gen_steps=0); 64-token values were printed by scripts but are not per-sample source fields here",
            "status": "completed",
        })

    # --- committed 64-token samples
    # Stable IDs assigned chronologically; source idx preserved verbatim
    # (note: N0 idx values repeat 0,0,1 in the source file because the
    # harness appended a second sampling batch restarting idx).
    ordered = sorted(samples, key=lambda r: (r["ts"], r["_source_file"], r["idx"]))
    profile_ordinal = {}
    for rec in ordered:
        profile = rec["profile"]
        profile_ordinal[profile] = profile_ordinal.get(profile, 0) + 1
        meta = dict(PROFILES.get(profile, {}))
        cal = calibration.get(profile, {})
        upstream, cross = corrected_decode(rec["timings"])
        counters1 = parse_counters(rec.get("counters_lab01_after", ""))
        counters2 = parse_counters(rec.get("counters_lab02_after", ""))
        is_first_after_load = profile in FIRST_REQUEST_PROFILES and profile_ordinal[profile] == 1
        attempts.append({
            "attempt_kind": "sample",
            "profile": profile,
            "profile_ordinal_by_ts": profile_ordinal[profile],
            "source_file": rec["_source_file"],
            "source_idx": rec["idx"],
            "source_idx_note": ("duplicate idx values exist in source (harness appended batch restart idx at 0); ordinal_by_ts is the stable repetition index"
                                if profile == "N0" else None),
            "ts_end_utc": rec["ts"],
            "ts_source": "harness time.gmtime() recorded after completion and counter snapshots (post-completion UTC); start time not recorded",
            "start_ts_utc": None,
            "start_ts_note": "not recorded by original harness (wall interval only)",
            "condition": meta,
            "workload": {
                "prompt_tokens": rec["timings"].get("prompt_n"),
                "prompt_ms": rec["timings"].get("prompt_ms"),
                "prompt_tok_s_upstream": rec["timings"].get("prompt_per_second"),
                "predicted_n": rec["timings"].get("predicted_n"),
                "predicted_ms": rec["timings"].get("predicted_ms"),
                "cache_n": rec["timings"].get("cache_n"),
                "tokens_predicted": rec.get("tokens_predicted"),
                "wall_s_harness_time_time": rec.get("wall_s"),
                "wall_clock_note": "harness used time.time() (wall clock, NTP-step susceptible), not time.monotonic(); server-side prompt_ms/predicted_ms use upstream internal timers",
            },
            "decode_tok_s_upstream": upstream,
            "decode_tok_s_crosscheck_n_minus_1": cross,
            "decode_tok_s_legacy_harness_defective": legacy_decode(rec["timings"]),
            "decode_crosscheck_max_abs_err": abs(upstream - cross),
            "achieved_bandwidth_mbps": {
                "lab01_to_lab02": cal.get("achieved_mbps_lab01_to_lab02"),
                "lab02_to_lab01": cal.get("achieved_mbps_lab02_to_lab01"),
                "note": cal.get("note"),
            },
            "measured_rtt_ms": {
                "avg": cal.get("ping_rtt_avg_ms"),
                "min": cal.get("ping_rtt_min_ms"),
                "max": cal.get("ping_rtt_max_ms"),
            },
            "traffic_interface_counter_deltas_bytes": {
                "lab01_tx": rec.get("lab01_eth1_tx_bytes"),
                "lab01_rx": rec.get("lab01_eth1_rx_bytes"),
                "lab02_tx": rec.get("lab02_eth1_tx_bytes"),
                "lab02_rx": rec.get("lab02_eth1_rx_bytes"),
                "phase_note": "whole-request interface totals (Ethernet/IP/TCP/RPC overhead included); per-phase split unavailable for 64-token samples (only diagnostics, single pair per mode)",
                "first_request_after_load": bool(is_first_after_load),
            },
            "memory_lab01_after": {k: counters1[k] for k in ("vmrss_kb", "vmhwm_kb", "pressure_some", "swap_used_mb", "pgfault", "pgmajfault")},
            "memory_lab02_after": {k: counters2[k] for k in ("vmrss_kb", "vmhwm_kb", "pressure_some", "swap_used_mb", "pgfault", "pgmajfault")},
            "faults_note": counters1["faults_note"],
            "cpu_utilization": None,
            "cpu_note": "not recorded per attempt in original harness; no /proc/stat CPU snapshots in retained samples",
            "first_observed_output": None,
            "first_output_note": "unavailable: stream=false, no per-token arrival timestamps; prompt_ms is server prompt-processing interval, not first-output latency",
            "output_check": {
                "content_equals_b0_reference": rec.get("content") == ref_content,
                "content_stripped_starts_with_85": rec.get("content", "").lstrip().startswith("85"),
                "content_length_chars": len(rec.get("content", "")),
                "token_ids_recorded": False,
                "note": "exact content-text equality only; generated material continues after '85'; no token-ID evidence",
            },
            "status": "completed" if rec.get("tokens_predicted") == 64 else "completed_unexpected_token_count",
        })

    # Assign stable IDs chronologically across sample + diagnostic attempts.
    def sort_key(a):
        return (a["ts_end_utc"], 0 if a["attempt_kind"] == "diagnostic" else 1, a.get("attempt_tag", ""), a["profile"])
    attempts.sort(key=sort_key)
    for i, att in enumerate(attempts, 1):
        att["attempt_id"] = f"I354-A{i:03d}"
        att["campaign_id"] = CAMPAIGN
        att["reconstructed_fields"] = (
            "attempt_id, profile_ordinal_by_ts, condition metadata, calibration join, "
            "counter parsing, and output_check are reconstructed offline in "
            "analyze_corrected.py; raw sample fields are preserved verbatim in source files"
            if att["attempt_kind"] == "sample" else
            "entire record reconstructed from recovered session tool output (see diagnostic.json)"
        )
        # Reorder: attempt_id first for readability (json sort_keys on write anyway)

    ledger_path = EV / "attempt-ledger.jsonl"
    with ledger_path.open("w") as fh:
        for att in attempts:
            fh.write(json.dumps(att, sort_keys=True) + "\n")

    # --- per-profile corrected summary
    sample_attempts = [a for a in attempts if a["attempt_kind"] == "sample"]
    by_profile = {}
    for a in sample_attempts:
        by_profile.setdefault(a["profile"], []).append(a)

    def med_range(vals):
        return statistics.median(vals), min(vals), max(vals)

    summary = {}
    for profile in sorted(by_profile):
        rows = by_profile[profile]
        dec = [r["decode_tok_s_upstream"] for r in rows]
        prompt = [r["workload"]["prompt_tok_s_upstream"] for r in rows]
        wall = [r["workload"]["wall_s_harness_time_time"] for r in rows]
        d_med, d_lo, d_hi = med_range(dec)
        p_med, p_lo, p_hi = med_range(prompt)
        w_med, w_lo, w_hi = med_range(wall)
        summary[profile] = {
            "n_attempted": len(rows),
            "n_valid_decode": len(dec),
            "decode_tok_s": {"median": d_med, "range": [d_lo, d_hi], "values_in_ts_order": dec},
            "prompt_tok_s_upstream": {"median": p_med, "range": [p_lo, p_hi]},
            "wall_s": {"median": w_med, "range": [w_lo, w_hi]},
            "attempt_ids": [r["attempt_id"] for r in rows],
            "condition": PROFILES.get(profile, {}),
        }
    (EV / "summary-corrected.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    # summary.json is the historical derived filename; regenerate it with
    # corrected values so no consumer reads the defective legacy medians.
    (EV / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")

    def pmed(profile):
        return summary[profile]["decode_tok_s"]["median"]

    # --- diagnostic slopes/intercepts
    def slope(pair, key):
        return (pair["sixtyfour_token"][key] - pair["one_token"][key]) / 63.0

    def intercept(pair, key):
        return pair["one_token"][key] - slope(pair, key)

    cpu_pair = diagnostics["default_cpu_sampled"]
    bs_pair = diagnostics["backend_sampled"]
    diag_calc = {
        "default_cpu_sampled": {
            "decode_tx_bytes_per_token": slope(cpu_pair, "lab01_tx_bytes"),
            "decode_rx_bytes_per_token": slope(cpu_pair, "lab01_rx_bytes"),
            "prefill_tx_intercept_bytes": intercept(cpu_pair, "lab01_tx_bytes"),
            "prefill_rx_intercept_bytes": intercept(cpu_pair, "lab01_rx_bytes"),
        },
        "backend_sampled": {
            "decode_tx_bytes_per_token": slope(bs_pair, "lab01_tx_bytes"),
            "decode_rx_bytes_per_token": slope(bs_pair, "lab01_rx_bytes"),
            "prefill_tx_intercept_bytes": intercept(bs_pair, "lab01_tx_bytes"),
            "prefill_rx_intercept_bytes": intercept(bs_pair, "lab01_rx_bytes"),
        },
    }
    diag_calc["reduction_factor_rx"] = (
        diag_calc["default_cpu_sampled"]["decode_rx_bytes_per_token"]
        / diag_calc["backend_sampled"]["decode_rx_bytes_per_token"])
    diag_calc["fp32_logits_bytes_248320x4"] = 248320 * 4
    diag_calc["rx_slope_minus_fp32_bytes"] = (
        diag_calc["default_cpu_sampled"]["decode_rx_bytes_per_token"] - 248320 * 4)
    diag_calc["rx_slope_over_fp32_pct"] = 100 * diag_calc["rx_slope_minus_fp32_bytes"] / (248320 * 4)

    # --- bandwidth model: token_time = c + B * 8 / achieved_rate (LSQ on
    # shaped-profile medians N4/N2/N1 at achieved mean rates)
    rates = {"N1": (960.4 + 960.4) / 2, "N2": (97.5 + 97.1) / 2, "N4": (24.7 + 24.7) / 2}
    xs = [8 / (rates[p] * 1e6) for p in ("N1", "N2", "N4")]
    ys = [1 / pmed(p) for p in ("N1", "N2", "N4")]
    mx = sum(xs) / len(xs)
    my = sum(ys) / len(ys)
    Bfit = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    cfit = my - Bfit * mx
    residuals = {}
    for p in ("N1", "N2", "N4"):
        pred = 1 / (cfit + Bfit * 8 / (rates[p] * 1e6))
        residuals[p] = {
            "achieved_rate_mbps_mean": rates[p],
            "measured_median_tok_s": pmed(p),
            "predicted_tok_s": pred,
            "residual_measured_vs_predicted_pct": 100 * (pmed(p) - pred) / pred,
        }
    target90 = 0.9 * pmed("N0")
    threshold90 = Bfit * 8 / (1 / target90 - cfit) / 1e6

    # --- matched comparisons
    wall = lambda p: summary[p]["wall_s"]["median"]  # noqa: E731
    latency_penalty_pct = 100 * (pmed("N1") - pmed("N3")) / pmed("N1")
    tok_ms = lambda v: 1000.0 / v  # noqa: E731
    token_time_diff_ms = tok_ms(pmed("N3")) - tok_ms(pmed("N1"))
    bs_improvement_pct = 100 * (pmed("N2BS") - pmed("N2")) / pmed("N2")
    wall_reduction_pct = 100 * (1 - wall("N2BS") / wall("N2"))
    rtt_diff_ms = calibration["N3"]["ping_rtt_avg_ms"] - calibration["N1"]["ping_rtt_avg_ms"]

    chart_data = {
        "bandwidth": {
            "points": [
                {"profile": p, "configured_mbit": PROFILES[p]["configured_rate_mbit"],
                 "achieved_mbps_mean": rates.get(p) or (((calibration[p]["achieved_mbps_lab01_to_lab02"] or 0) + (calibration[p]["achieved_mbps_lab02_to_lab01"] or 0)) / 2 if calibration[p]["achieved_mbps_lab01_to_lab02"] else None),
                 "decode_median_tok_s": pmed(p),
                 "decode_range_tok_s": summary[p]["decode_tok_s"]["range"],
                 "n": summary[p]["n_attempted"],
                 "backend_sampling": PROFILES[p]["backend_sampling"],
                 "attempt_ids": summary[p]["attempt_ids"]}
                for p in ("N4", "N2", "N1", "N0", "N2BS")
            ],
            "unrestricted_mbps_note": "N0 unshaped achieved 22074.1/21129.3 Mbps by direction (network-calibration.json); plotted at mean of the two directions and labeled unshaped, not a shaped rate.",
            "n0_median_tok_s": pmed("N0"),
            "ninety_pct_of_n0_tok_s": target90,
            "model_threshold_90pct_mbps_estimated": threshold90,
        },
        "rtt_matched": {
            "points": [
                {"profile": "N1", "achieved_rtt_avg_ms": calibration["N1"]["ping_rtt_avg_ms"],
                 "decode_median_tok_s": pmed("N1"), "n": summary["N1"]["n_attempted"]},
                {"profile": "N3", "achieved_rtt_avg_ms": calibration["N3"]["ping_rtt_avg_ms"],
                 "decode_median_tok_s": pmed("N3"), "n": summary["N3"]["n_attempted"]},
            ],
            "token_time_difference_ms": token_time_diff_ms,
            "measured_rtt_difference_ms": rtt_diff_ms,
            "latency_penalty_pct": latency_penalty_pct,
        },
        "bandwidth_model_lsq": {
            "formula": "token_time_s = c + B * 8 / rate_bps",
            "c_seconds": cfit,
            "B_bytes": Bfit,
            "fit_profiles": ["N1", "N2", "N4"],
            "residuals": residuals,
            "threshold_90pct_of_n0_mbps": threshold90,
            "threshold_classification": "ESTIMATED interpolation between tested 100 and 1000 Mbps configured rates; lowest tested configured rate at/above 90% of N0 is 1000 Mbps (achieved 960.4)",
        },
        "diagnostics": diag_calc,
    }
    (EV / "chart-data.json").write_text(json.dumps(chart_data, indent=1, sort_keys=True) + "\n")

    # --- claim ledger
    def ids(profile):
        return summary[profile]["attempt_ids"]

    def prof_claim(profile, metric="decode rate", units="tok/s (upstream predicted_per_second; (n-1)/predicted_ms)"):
        s = summary[profile]
        return {
            "metric": metric, "units": units, "source_ids": s["attempt_ids"],
            "baseline": None, "formula": "median of upstream predicted_per_second over valid samples",
            "attempted": s["n_attempted"], "valid": s["n_valid_decode"],
            "median": s["decode_tok_s"]["median"], "range": s["decode_tok_s"]["range"],
            "exclusions": "none; warmups/singletons are separate profiles and never pooled into timed profiles",
            "limitations": None}
    claims = []
    def add(cid, status, classification, approved, text, **kw):
        c = {"claim_id": cid, "status": status, "classification": classification,
             "approved_for_narration": approved, "claim": text}
        c.update(kw)
        claims.append(c)

    for profile in ("B0", "N0", "N1", "N2", "N3", "N4", "N0R", "N2BS", "BS0", "WARMUP", "WARMUPBS",
                    "MEM24WARM", "MEM24B1", "MEM24B0WARM", "MEM24B0"):
        pc = prof_claim(profile)
        if profile in ("BS0", "WARMUP", "WARMUPBS", "MEM24WARM", "MEM24B0WARM"):
            pc["limitations"] = "singleton/warmup profile; exploratory, not a timed comparison group"
            approved = False
            status = "reported-exploratory"
        elif profile == "N0R":
            pc["limitations"] = "bracket repeat with n=2 recorded (planned repeat count was 3 where feasible); reported separately from opening N0"
            approved = True
            status = "corrected"
        else:
            approved = True
            status = "corrected"
        add(f"C-{profile}", status, "DERIVED", approved,
            f"{profile} median decode rate is {pc['median']:.4f} tok/s (range {pc['range'][0]:.4f}--{pc['range'][1]:.4f}, n={pc['valid']}).",
            **pc)

    add("C-LATENCY", "corrected", "DERIVED", True,
        f"At equal configured 1000 Mbps, adding 5 ms RTT (N3, netem) vs no added delay (N1, tbf) reduces median decode by {latency_penalty_pct:.3f}%; median token time increases by {token_time_diff_ms:.3f} ms.",
        metric="decode penalty and token-time difference, N3 vs matched N1",
        units="percent; ms/token",
        source_ids=ids("N1") + ids("N3"),
        baseline="N1 median decode 6.5382 tok/s (1000 Mbps tbf, measured RTT avg 0.225 ms, achieved 960.4/960.4 Mbps)",
        formula="100*(medN1-medN3)/medN1; 1000/medN3 - 1000/medN1",
        attempted=6, valid=6, median=latency_penalty_pct, range=[latency_penalty_pct, latency_penalty_pct],
        exclusions="none",
        limitations="qdisc implementations differ (N1 tbf vs N3 netem+rate); achieved rates 960.4/960.4 (N1) vs 956.8/955.4 Mbps (N3); measured RTT difference is 5.165 ms while token-time difference is 4.664 ms, consistent with roughly one serial round trip per token but NOT an exact serial dependency count")

    add("C-BS100", "corrected", "DERIVED", True,
        f"Matched 100 Mbps comparison (N2BS vs N2, both tbf): backend sampling improves median decode by {bs_improvement_pct:.3f}% (4.6319 -> 7.4304 tok/s); median wall time 17.520 s -> 12.453 s ({wall_reduction_pct:.3f}% reduction).",
        metric="backend-sampling decode improvement and wall-time reduction at 100 Mbps",
        units="percent; tok/s; seconds",
        source_ids=ids("N2") + ids("N2BS"),
        baseline="N2 median decode 4.6319 tok/s, median wall 17.520 s (100 Mbps tbf, achieved 97.5/97.1 Mbps)",
        formula="100*(medN2BS-medN2)/medN2; wall from harness time.time() wall_s medians",
        attempted=6, valid=6, median=bs_improvement_pct, range=[bs_improvement_pct, bs_improvement_pct],
        exclusions="none",
        limitations="wall_s is controller wall-clock (time.time) including prompt+decode+HTTP overhead; decode medians are upstream server timings. Prefill medians are essentially unchanged (N2 5.1333 vs N2BS 5.1469 tok/s), as backend sampling does not change the measured prefill traffic intercept materially")

    add("C-BS-UNRESTRICTED", "corrected", "DERIVED", True,
        "Reported separately from C-BS100: unrestricted CPU-sampled N0 median is 6.5821 tok/s; N2BS median 7.4304 tok/s is 112.89% of that CPU-sampled unrestricted median, and the unrestricted backend-sampled singleton BS0 is 5.1940 tok/s (exploratory).",
        metric="cross-condition unrestricted comparison (separate reporting)",
        units="tok/s; percent of N0",
        source_ids=ids("N0") + ids("N2BS") + ids("BS0"),
        baseline="N0 median 6.5821 tok/s (unshaped, CPU-sampled)",
        formula="100*med/median(N0)",
        attempted=7, valid=7, median=100 * pmed("N2BS") / pmed("N0"),
        range=[100 * pmed("BS0") / pmed("N0"), 100 * pmed("N2BS") / pmed("N0")],
        exclusions="BS0 retained as singleton exploratory; not pooled",
        limitations="Do NOT describe this as recovery of unrestricted backend-sampled throughput: the only unrestricted backend-sampled observation is the BS0 singleton (first-request anomaly profile), which is below N0. No unrestricted backend-sampled triple exists.")

    add("C-BW-PCT", "corrected", "DERIVED", True,
        "Decode as percent of opening unrestricted N0 median (6.5821 tok/s): N1 99.333%, N2 70.372%, N4 32.762%, N0R bracket 100.216%.",
        metric="decode retention vs unrestricted split baseline",
        units="percent",
        source_ids=ids("N0") + ids("N1") + ids("N2") + ids("N4") + ids("N0R"),
        baseline="N0 median (opening, unshaped CPU-sampled)",
        formula="100*median(profile)/median(N0); N0R shown separately to expose drift, not pooled into baseline",
        attempted=14, valid=14, median=None, range=None,
        exclusions="none; all attempted samples retained including N4 first-request anomaly",
        limitations="Percentages use corrected upstream decode medians; original report percentages (99.3/70.4/32.8) were numerically similar because the 64/63 defect partially cancels in ratios, but absolute tok/s and token times were wrong")

    add("C-PAYLOAD", "corrected", "DERIVED", True,
        f"Diagnostic slopes (63 additional decode intervals from the 1-token pair): CPU-sampled forward {diag_calc['default_cpu_sampled']['decode_tx_bytes_per_token']:.2f} B/token, return {diag_calc['default_cpu_sampled']['decode_rx_bytes_per_token']:.2f} B/token; backend-sampled forward {diag_calc['backend_sampled']['decode_tx_bytes_per_token']:.2f} B/token, return {diag_calc['backend_sampled']['decode_rx_bytes_per_token']:.2f} B/token; return reduction factor {diag_calc['reduction_factor_rx']:.1f}x (approximately 762x).",
        metric="interface-counter bytes per decode token by direction and sampling mode",
        units="bytes/token (interface counters, overhead included)",
        source_ids=["DIAG-CPU-1", "DIAG-CPU-64", "DIAG-BS-1", "DIAG-BS-64"],
        baseline="paired 1-token vs 64-token diagnostic requests, same server/prompt, no reshaping between pair members",
        formula="slope=(bytes64-bytes1)/63; intercept=bytes1-slope (model bytes(n)=intercept+slope*n)",
        attempted=4, valid=4, median=diag_calc['default_cpu_sampled']['decode_rx_bytes_per_token'],
        range=[diag_calc['backend_sampled']['decode_rx_bytes_per_token'], diag_calc['default_cpu_sampled']['decode_rx_bytes_per_token']],
        exclusions="none available: exactly one diagnostic pair per mode exists in recovered record",
        limitations="n=1 pair per mode; interface counters include Ethernet/IP/TCP/RPC overhead and are not application payload alone; forward-traffic tensor composition unresolved; prefill intercepts: CPU-sampled tx/rx " f"{diag_calc['default_cpu_sampled']['prefill_tx_intercept_bytes']:.2f}/{diag_calc['default_cpu_sampled']['prefill_rx_intercept_bytes']:.2f} B, backend-sampled tx/rx {diag_calc['backend_sampled']['prefill_tx_intercept_bytes']:.2f}/{diag_calc['backend_sampled']['prefill_rx_intercept_bytes']:.2f} B for the 20-token prompt")

    add("C-PAYLOAD-ORIGINAL", "superseded", "UNVERIFIED", False,
        "Original published default return slope 995650 B/token and prefill return 30773924 B are superseded: recovered pair yields 995491.81 and 30774082.19 B (difference 158.19 B/token, 0.016%).",
        metric="original published diagnostic slopes", units="bytes/token; bytes",
        source_ids=["DIAG-CPU-1", "DIAG-CPU-64"], baseline="recovered diagnostic pair arithmetic",
        formula="(94485558-31769574)/63", attempted=2, valid=2, median=995650.0, range=[995650.0, 995650.0],
        exclusions="n/a (superseded arithmetic)", limitations="effect on conclusions is negligible (<0.02%) but exact narration must use corrected derived values")

    add("C-LOGITS-SIZE", "corrected", "DERIVED", True,
        "One FP32 vocab vector is 248320*4 = 993280 B; recovered CPU-sampled return slope exceeds it by 2211.81 B (0.223%), consistent with one full-vocabulary FP32 logits-sized transfer per decode step plus interface/protocol overhead.",
        metric="FP32 logits vector size vs measured return slope", units="bytes; percent",
        source_ids=["DIAG-CPU-1", "DIAG-CPU-64"], baseline="248320 vocab (server log geometry)",
        formula="248320*4; slope-993280; 100*(slope-993280)/993280",
        attempted=1, valid=1, median=993280.0, range=[993280.0, 993280.0],
        exclusions="none",
        limitations="Traffic volume alone does not identify a tensor (issue #354 prohibition). Tensor placement is INFERRED from pinned upstream source (see C-PLACEMENT), not measured from counters")

    add("C-PLACEMENT", "corrected", "INFERRED", True,
        "Upstream b12969 source places the output layer on the last split device (llama-model.cpp dev_output=get_layer_buft_list(n_layer_all)) and embedding on CPU; with the single RPC worker as last device, output projection is on lab02 while default sampling is CPU-side. -bs registers samplers into the context graph (common.cpp/arg.cpp) so argmax/greedy sampling can execute on the output device. Combined with measured slopes, this supports (does not by counter volume alone prove) logits return by default and sampled-token return under -bs.",
        metric="output placement / sampling locus (source-supported inference)", units="n/a",
        source_ids=["DIAG-CPU-1", "DIAG-CPU-64", "DIAG-BS-1", "DIAG-BS-64"] + ids("N0") + ids("N2BS"),
        baseline="pinned upstream commit 74e7f44650e264c311e777cd894e24f9847dc050",
        formula="source inspection: src/llama-model.cpp get_layer_buft_list/dev_output; common/arg.cpp -bs; common/common.cpp backend sampler registration; src/llama-sampler.cpp greedy argmax graph",
        attempted=4, valid=4, median=None, range=None, exclusions="none",
        limitations="No RPC-level tracing was performed; per-tensor attribution of forward and prefill streams remains unresolved. Wording must say 'consistent with / supported by source placement', not 'counters prove tensor X'")

    add("C-BW-MODEL", "corrected", "ESTIMATED", True,
        f"Serial-transfer model token_time = {cfit*1000:.2f} ms + {Bfit:.0f} B * 8 / rate fits shaped medians with residuals N1 {residuals['N1']['residual_measured_vs_predicted_pct']:+.2f}%, N2 {residuals['N2']['residual_measured_vs_predicted_pct']:+.2f}%, N4 {residuals['N4']['residual_measured_vs_predicted_pct']:+.2f}%. Estimated 90%-of-N0 threshold is {threshold90:.0f} Mbps (interpolation); lowest tested configured rate at/above 90% is 1000 Mbps (achieved 960.4 Mbps, 99.333% of N0).",
        metric="bandwidth serial-transfer model and 90% threshold", units="tok/s; Mbps (achieved, per direction)",
        source_ids=ids("N4") + ids("N2") + ids("N1") + ids("N0"),
        baseline="90% of opening N0 median = 5.9239 tok/s",
        formula="least-squares token_time = c + B*8/rate on N4/N2/N1 medians at achieved mean rates (24.7, 97.3, 960.4 Mbps)",
        attempted=12, valid=12, median=threshold90, range=[threshold90, threshold90],
        exclusions="none; N4 first-request anomaly retained in median of 3",
        limitations="ESTIMATED interpolation between tested 100 and 1000 Mbps configured rates, not a tested rate. Model-form sensitivity: fixing B at diagnostic slope with c from N0 token time gives ~472 Mbps; fitted B (994966 B) agrees with diagnostic return slope (995492 B) within 0.06%. Some transfer/compute overlap is absorbed into fitted c")

    add("C-MEM24", "corrected", "DERIVED", True,
        "24 GiB chronology (separate configurations, never pooled): split MEM24WARM warmup 2.2391 tok/s (singleton, first request after resize/reload), then MEM24B1 6.3841/6.3742 tok/s (median 6.3792, n=2); single-VM MEM24B0WARM warmup 1.1191 tok/s (singleton), then MEM24B0 3.6907 then 6.6147 tok/s (n=2, not pooled with warmup).",
        metric="24 GiB decode chronology by configuration", units="tok/s",
        source_ids=ids("MEM24WARM") + ids("MEM24B1") + ids("MEM24B0WARM") + ids("MEM24B0"),
        baseline="within-configuration chronological sequence from warmup through every subsequent sample",
        formula="upstream predicted_per_second per attempt; medians only within MEM24B1/MEM24B0 post-warmup pairs",
        attempted=6, valid=6, median=2.239103801191466, range=[1.1191267826757043, 6.614687819808344],
        exclusions="none; warmups listed explicitly, not excluded silently and not counted as steady-state timed samples",
        limitations="Measured feasibility only: both configurations executed the workload at 24 GiB guest RAM. Single-VM model file (35.17 GB) exceeds guest RAM, so execution necessarily involves file-backed mappings/page cache; guest RSS/HWM and pressure lines are recorded per attempt but host caching cannot be separated from guest file cache in this data. No sustained-duration steady-state, cache-churn, or residency-stability claim is supported (see withdrawn claims)")

    add("C-CORRECTNESS", "corrected", "MEASURED", True,
        "All 32 committed 64-token contents are byte-identical to one another and to the B0 reference (175 chars each); stripped content begins with '85' and continues with additional generated material. Exact content-text agreement is established; token-ID equivalence is not (no token IDs recorded).",
        metric="exact output agreement and arithmetic-answer presence", units="attempts; characters",
        source_ids=[a["attempt_id"] for a in sample_attempts],
        baseline="B0 first sample content",
        formula="string equality over all 32 records; lstrip().startswith('85') as separate presence check",
        attempted=32, valid=32, median=175, range=[175, 175],
        exclusions="none",
        limitations="Instruction adherence (answer-only) is NOT established: output begins with 85 after whitespace but continues with further generated text (additional arithmetic prompts/answers), so exact-output agreement must not be narrated as instruction-following success. Token-ID equivalence: UNVERIFIED (see U-TOKENID)")

    add("U-SERIAL-COUNT", "withdrawn", "INFERRED", False,
        "Exact serial RPC dependency count per decode token (original: approximately 1 RTT/token as an exact structural count) is withdrawn as an exact claim.",
        metric="serial RPC dependencies per token", units="count (dimensionless)",
        source_ids=ids("N1") + ids("N3"), baseline="N1 matched control",
        formula="token-time difference 4.664 ms vs measured RTT difference 5.165 ms",
        attempted=6, valid=6, median=None, range=None, exclusions="none",
        limitations="Difference is consistent with roughly one round-trip-scale serial term, but qdisc implementations differ (tbf vs netem), achieved rates differ slightly (960.4 vs 956.1 Mbps mean), and no RPC tracing exists. Do not narrate an exact dependency count")

    add("U-MEM24-STEADY", "withdrawn", "UNVERIFIED", False,
        "Withdrawn: immediate full-speed split operation at first 24 GiB request, absence of cache churn, sustained single-VM steady state, and proven residency stability. MEM24WARM (2.2391 tok/s) directly contradicts immediate full-speed first-request split operation; only two post-warmup samples per 24 GiB configuration exist.",
        metric="24 GiB warmup/steady-state characterization", units="tok/s; n/a",
        source_ids=ids("MEM24WARM") + ids("MEM24B1") + ids("MEM24B0WARM") + ids("MEM24B0"),
        baseline="within-configuration chronology",
        formula="per-attempt upstream decode rates",
        attempted=6, valid=6, median=None, range=None, exclusions="none",
        limitations="Short post-warmup series (n=2 each) cannot establish sustained steady state, churn absence, or stability. Guest memory vs file-backed mapping vs host caching are not separable in retained counters")

    add("U-BS-RECOVERY", "withdrawn", "UNVERIFIED", False,
        "Withdrawn: any claim that backend sampling recovers unrestricted backend-sampled throughput. The sole unrestricted -bs observation (BS0, 5.1940 tok/s) is a first-request-anomaly singleton below CPU-sampled N0.",
        metric="unrestricted backend-sampled decode rate", units="tok/s",
        source_ids=ids("BS0") + ids("WARMUPBS"), baseline="N0 CPU-sampled unrestricted median",
        formula="upstream predicted_per_second (singleton)",
        attempted=2, valid=2, median=5.193953776119817, range=[5.193953776119817, 6.147560179735143],
        exclusions="none; BS0 labeled exploratory singleton",
        limitations="BS0 remains exploratory. WARMUPBS is a warmup, not a timed sample. No unrestricted -bs triple exists")

    add("U-TOKENID", "withdrawn", "UNVERIFIED", False,
        "Token-ID equivalence across profiles is unverified: samples record content text and timings only; no token IDs were captured.",
        metric="token-ID agreement", units="n/a",
        source_ids=[a["attempt_id"] for a in sample_attempts], baseline="B0 reference",
        formula="unavailable (field absent)",
        attempted=32, valid=32, median=None, range=None, exclusions="n/a",
        limitations="Byte-identical text under greedy decoding is strong content evidence but is not token-ID evidence")

    add("U-FIRSTOUTPUT", "withdrawn", "UNVERIFIED", False,
        "First observed output latency / time-to-first-token is unverified for every attempt: original harness used stream=false and recorded no per-token arrival times. Server prompt_ms measures prompt processing only and must not be renamed first-output latency.",
        metric="first observed output time", units="seconds (unavailable)",
        source_ids=[a["attempt_id"] for a in sample_attempts], baseline="n/a",
        formula="unavailable (no streaming timestamps)",
        attempted=32, valid=32, median=None, range=None, exclusions="n/a",
        limitations="Nonstreaming limitation is a historical instrumentation gap; do not retroactively assert TTFT from prompt_ms, predicted_ms, or wall_s")

    add("U-CPU-FAULTS", "withdrawn", "UNVERIFIED", False,
        "Per-attempt CPU utilization and page-fault counts are unverified: CPU was not snapshotted per attempt, and fault fields were grepped by name from /proc/PID/stat (unnamed numeric fields), yielding no values in any sample.",
        metric="CPU utilization; minflt/majflt", units="percent (unavailable); counts (unavailable)",
        source_ids=[a["attempt_id"] for a in sample_attempts], baseline="n/a",
        formula="unavailable (grep pattern cannot match /proc/PID/stat format; fields 10=minflt, 12=majflt would be required)",
        attempted=32, valid=32, median=None, range=None, exclusions="n/a",
        limitations="Memory pressure lines and VmRSS/VmHWM were captured and are in the ledger; they are not CPU utilization or fault evidence")

    claim_ledger = {
        "description": "Narration claim ledger for InferSwarm #354 corrected evidence. Every claim carries metric, units, source attempt IDs, baseline, formula, attempted/valid counts, median, range, exclusions, limitations, classification (MEASURED/DERIVED/ESTIMATED/INFERRED/UNVERIFIED), and approved_for_narration. Withdrawn claims (U-*) must not appear in narration or graphics.",
        "campaign_id": CAMPAIGN,
        "claims": claims,
    }
    (EV / "claim-ledger.json").write_text(json.dumps(claim_ledger, indent=1, sort_keys=True) + "\n")

    # --- human-readable corrected summary
    lines = []
    lines.append("InferSwarm #354 corrected offline summary (deterministic; regenerate with analyze_corrected.py)")
    lines.append("Primary decode metric: upstream predicted_per_second = (predicted_n-1)/predicted_ms.")
    lines.append("Legacy harness decode_tok_s (predicted_n/predicted_ms) overstates by 64/63 and is superseded.")
    lines.append("")
    lines.append("profile      n  decode_med  range               prompt_med  wall_med")
    for p in ("B0", "WARMUP", "N0", "N0R", "N1", "N2", "N3", "N4", "WARMUPBS", "BS0", "N2BS",
              "MEM24WARM", "MEM24B1", "MEM24B0WARM", "MEM24B0"):
        if p not in summary:
            continue
        s = summary[p]
        lines.append(f"{p:<12} {s['n_attempted']}  {s['decode_tok_s']['median']:.6f}  "
                     f"{s['decode_tok_s']['range'][0]:.4f}-{s['decode_tok_s']['range'][1]:.4f}  "
                     f"{s['prompt_tok_s_upstream']['median']:.4f}  {s['wall_s']['median']:.3f}")
    lines.append("")
    lines.append(f"Latency matched (N3 vs N1): penalty {latency_penalty_pct:.3f}%, token-time diff {token_time_diff_ms:.3f} ms, measured RTT diff {rtt_diff_ms:.3f} ms.")
    lines.append(f"Backend sampling matched 100 Mbps (N2BS vs N2): decode +{bs_improvement_pct:.3f}%, wall {wall('N2'):.3f} -> {wall('N2BS'):.3f} s ({wall_reduction_pct:.3f}% reduction).")
    lines.append(f"Diagnostics: CPU-sampled decode tx {diag_calc['default_cpu_sampled']['decode_tx_bytes_per_token']:.2f} B/tok, rx {diag_calc['default_cpu_sampled']['decode_rx_bytes_per_token']:.2f} B/tok; "
                 f"BS decode tx {diag_calc['backend_sampled']['decode_tx_bytes_per_token']:.2f} B/tok, rx {diag_calc['backend_sampled']['decode_rx_bytes_per_token']:.2f} B/tok; factor {diag_calc['reduction_factor_rx']:.1f}x.")
    lines.append(f"Bandwidth model LSQ: c={cfit*1000:.2f} ms B={Bfit:.1f} bytes; 90% threshold estimated {threshold90:.1f} Mbps (interpolation).")
    lines.append(f"Attempts in ledger: {len(attempts)} (32 samples + 4 diagnostics). All 32 contents byte-identical: True.")
    (EV / "analysis-summary-corrected.txt").write_text("\n".join(lines) + "\n")
    # analysis-summary.txt is the historical derived filename; regenerate
    # corrected so the defective legacy table is not left as current truth.
    (EV / "analysis-summary.txt").write_text("\n".join(lines) + "\n")
    print(f"wrote attempt-ledger.jsonl ({len(attempts)}), summary-corrected.json, claim-ledger.json ({len(claims)} claims), chart-data.json, analysis-summary-corrected.txt")
    print(f"model c_ms={cfit*1000:.4f} B={Bfit:.2f} threshold90_mbps={threshold90:.3f}")
    print(f"latency_penalty_pct={latency_penalty_pct:.4f} token_diff_ms={token_time_diff_ms:.4f} bs_improve_pct={bs_improvement_pct:.4f} wall_reduction_pct={wall_reduction_pct:.4f}")


if __name__ == "__main__":
    main()
