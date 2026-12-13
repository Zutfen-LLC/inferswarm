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
            "phase_split": "whole-request totals only; B(N)=B1+(N-1)*D diagnostic model derived in analysis (see claim ledger)",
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

    # --- diagnostic model: B(N) = B1 + (N-1)*D, D = (B64 - B1) / 63.
    # B1 is the observed one-token request total (prompt processing,
    # first-token production, request overhead, and any other unresolved
    # fixed traffic). The B1-D intercept is the algebraic extrapolation
    # of that line to zero generated tokens; it is NOT independently
    # measured prefill traffic, and no phase attribution is established.
    INTERCEPT_SEMANTICS = (
        "B1 - D: mathematical extrapolation of the observed line "
        "B(N) = B1 + (N-1)*D to zero generated tokens; not independently "
        "measured prefill-traffic and no phase attribution is established")

    def diag_entry(pair):
        tx1 = pair["one_token"]["lab01_tx_bytes"]
        rx1 = pair["one_token"]["lab01_rx_bytes"]
        d_tx = slope(pair, "lab01_tx_bytes")
        d_rx = slope(pair, "lab01_rx_bytes")
        return {
            "model": "B(N) = B1 + (N-1)*D",
            "one_token_total_tx_bytes": tx1,
            "one_token_total_rx_bytes": rx1,
            "decode_tx_bytes_per_additional_decode_interval": d_tx,
            "decode_rx_bytes_per_additional_decode_interval": d_rx,
            "decode_tx_bytes_per_token": d_tx,
            "decode_rx_bytes_per_token": d_rx,
            "zero_token_extrapolated_intercept_tx_bytes": tx1 - d_tx,
            "zero_token_extrapolated_intercept_rx_bytes": rx1 - d_rx,
            "zero_token_extrapolated_intercept_semantics": INTERCEPT_SEMANTICS,
            "sixtyfour_token_total_tx_bytes": pair["sixtyfour_token"]["lab01_tx_bytes"],
            "sixtyfour_token_total_rx_bytes": pair["sixtyfour_token"]["lab01_rx_bytes"],
        }

    cpu_pair = diagnostics["default_cpu_sampled"]
    bs_pair = diagnostics["backend_sampled"]
    diag_calc = {
        "default_cpu_sampled": diag_entry(cpu_pair),
        "backend_sampled": diag_entry(bs_pair),
    }
    diag_calc["reduction_factor_rx"] = (
        diag_calc["default_cpu_sampled"]["decode_rx_bytes_per_additional_decode_interval"]
        / diag_calc["backend_sampled"]["decode_rx_bytes_per_additional_decode_interval"])
    vocab_fp32_bytes = manifest["model"]["geometry"]["n_vocab"] * 4
    diag_calc["fp32_logits_bytes_vocab_x4"] = vocab_fp32_bytes
    diag_calc["rx_slope_minus_fp32_bytes"] = (
        diag_calc["default_cpu_sampled"]["decode_rx_bytes_per_additional_decode_interval"] - vocab_fp32_bytes)
    diag_calc["rx_slope_over_fp32_pct"] = 100 * diag_calc["rx_slope_minus_fp32_bytes"] / vocab_fp32_bytes

    # --- bandwidth model: token_time = c + B * 8 / achieved_rate (LSQ on
    # shaped-profile medians N4/N2/N1 at achieved mean rates)
    rates = {p: (calibration[p]["achieved_mbps_lab01_to_lab02"]
                 + calibration[p]["achieved_mbps_lab02_to_lab01"]) / 2
             for p in ("N1", "N2", "N4")}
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
    # Sensitivity parameterization: B fixed at the diagnostic return slope,
    # c taken from the unrestricted N0 token time at its achieved mean rate.
    b_diag_rx = diag_calc["default_cpu_sampled"]["decode_rx_bytes_per_additional_decode_interval"]
    rate_n0_bps = ((calibration["N0"]["achieved_mbps_lab01_to_lab02"]
                    + calibration["N0"]["achieved_mbps_lab02_to_lab01"]) / 2) * 1e6
    c_alt = 1 / pmed("N0") - b_diag_rx * 8 / rate_n0_bps
    threshold90_alt = b_diag_rx * 8 / (1 / target90 - c_alt) / 1e6
    fit_vs_diag_pct = 100 * abs(Bfit - b_diag_rx) / b_diag_rx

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
            "unrestricted_mbps_note": (f"N0 unshaped achieved {calibration['N0']['achieved_mbps_lab01_to_lab02']}/" f"{calibration['N0']['achieved_mbps_lab02_to_lab01']} Mbps by direction " "(network-calibration.json); plotted at mean of the two directions and labeled unshaped, not a shaped rate."),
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
            "threshold_classification": (f"ESTIMATED interpolation between tested 100 and 1000 Mbps configured rates; lowest tested configured rate at/above 90% of N0 is 1000 Mbps (achieved {rates['N1']})"),
        },
        "diagnostics": diag_calc,
    }
    (EV / "chart-data.json").write_text(json.dumps(chart_data, indent=1, sort_keys=True) + "\n")

    # --- claim ledger
    # Statistical discipline (F07): every numerical value is generated
    # from the retained observations above. A median/range is reported
    # only for a genuine per-condition sample distribution (n>=2 within
    # one condition). Derived comparison values are point estimates.
    # Inapplicable pooled statistics are null with an explicit reason;
    # no confidence intervals, replicates, or distributions are invented.
    def ids(profile):
        return summary[profile]["attempt_ids"]

    def n_ids(*profiles):
        return sum(len(ids(p)) for p in profiles)

    def per_condition(profile):
        s = summary[profile]
        n = s["n_attempted"]
        return {
            "decode_median_tok_s": s["decode_tok_s"]["median"] if n >= 2 else None,
            "decode_point_estimate_tok_s": s["decode_tok_s"]["median"] if n == 1 else None,
            "decode_range_tok_s": s["decode_tok_s"]["range"] if n >= 2 else None,
            "decode_values_in_ts_order": s["decode_tok_s"]["values_in_ts_order"],
            "prompt_median_tok_s_upstream": s["prompt_tok_s_upstream"]["median"],
            "wall_median_s": s["wall_s"]["median"],
            "n": n,
            "attempt_ids": s["attempt_ids"],
        }

    POINT_MEDIAN_REASON = ("no pooled median: this claim is a derived point "
                           "estimate from per-condition statistics, not a "
                           "sample distribution over one condition")
    POINT_RANGE_REASON = ("no observed range: a single derived point estimate "
                          "must not be duplicated as a range; per-condition "
                          "ranges are reported in per_condition")

    def prof_claim(profile, metric="decode rate", units="tok/s (upstream predicted_per_second; (n-1)/predicted_ms)"):
        s = summary[profile]
        single = s["n_valid_decode"] < 2
        return {
            "metric": metric, "units": units, "source_ids": s["attempt_ids"],
            "baseline": None,
            "formula": ("single observed upstream predicted_per_second value"
                        if single else
                        "median of upstream predicted_per_second over valid samples"),
            "attempted": s["n_attempted"], "valid": s["n_valid_decode"],
            "median": None if single else s["decode_tok_s"]["median"],
            "median_null_reason": ("single observation; a median over n=1 is "
                                   "reported as a point estimate, not a median"
                                   ) if single else None,
            "range": None if single else s["decode_tok_s"]["range"],
            "range_null_reason": ("single observation; no observed range exists"
                                  ) if single else None,
            "point_estimates": ({"decode_tok_s": s["decode_tok_s"]["median"]}
                                if single else None),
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
        if pc["median"] is None:
            text = (f"{profile} single observed decode rate is "
                    f"{pc['point_estimates']['decode_tok_s']:.4f} tok/s (n={pc['valid']}; "
                    "no median or range statistic for a single observation).")
        else:
            text = (f"{profile} median decode rate is {pc['median']:.4f} tok/s "
                    f"(range {pc['range'][0]:.4f}--{pc['range'][1]:.4f}, n={pc['valid']}).")
        add(f"C-{profile}", status, "DERIVED", approved, text, **pc)

    add("C-LATENCY", "corrected", "DERIVED", True,
        f"At equal configured 1000 Mbps, adding 5 ms RTT (N3, netem) vs no added delay (N1, tbf) reduces median decode by {latency_penalty_pct:.3f}%; median token time increases by {token_time_diff_ms:.3f} ms.",
        metric="decode penalty and token-time difference, N3 vs matched N1",
        units="percent; ms/token",
        source_ids=ids("N1") + ids("N3"),
        baseline=(f"N1 median decode {pmed('N1'):.4f} tok/s (1000 Mbps tbf, measured RTT avg "
                  f"{calibration['N1']['ping_rtt_avg_ms']} ms, achieved "
                  f"{calibration['N1']['achieved_mbps_lab01_to_lab02']}/{calibration['N1']['achieved_mbps_lab02_to_lab01']} Mbps)"),
        formula="100*(medN1-medN3)/medN1; 1000/medN3 - 1000/medN1",
        attempted=n_ids("N1", "N3"), valid=n_ids("N1", "N3"),
        median=None, median_null_reason=POINT_MEDIAN_REASON,
        range=None, range_null_reason=POINT_RANGE_REASON,
        point_estimates={"decode_penalty_pct": latency_penalty_pct,
                         "token_time_difference_ms": token_time_diff_ms,
                         "measured_rtt_difference_ms": rtt_diff_ms},
        per_condition={"N1": per_condition("N1"), "N3": per_condition("N3")},
        exclusions="none",
        limitations=(f"qdisc implementations differ (N1 tbf vs N3 netem+rate); achieved rates "
                     f"{calibration['N1']['achieved_mbps_lab01_to_lab02']}/{calibration['N1']['achieved_mbps_lab02_to_lab01']} (N1) vs "
                     f"{calibration['N3']['achieved_mbps_lab01_to_lab02']}/{calibration['N3']['achieved_mbps_lab02_to_lab01']} Mbps (N3); "
                     f"measured RTT difference is {rtt_diff_ms:.3f} ms while token-time difference is {token_time_diff_ms:.3f} ms, "
                     "consistent with roughly one serial round trip per token but NOT an exact serial dependency count"))

    add("C-BS100", "corrected", "DERIVED", True,
        f"Matched 100 Mbps comparison (N2BS vs N2, both tbf): backend sampling improves median decode by {bs_improvement_pct:.3f}% ({pmed('N2'):.4f} -> {pmed('N2BS'):.4f} tok/s); median wall time {wall('N2'):.3f} s -> {wall('N2BS'):.3f} s ({wall_reduction_pct:.3f}% reduction).",
        metric="backend-sampling decode improvement and wall-time reduction at 100 Mbps",
        units="percent; tok/s; seconds",
        source_ids=ids("N2") + ids("N2BS"),
        baseline=(f"N2 median decode {pmed('N2'):.4f} tok/s, median wall {wall('N2'):.3f} s "
                  f"(100 Mbps tbf, achieved {calibration['N2']['achieved_mbps_lab01_to_lab02']}/{calibration['N2']['achieved_mbps_lab02_to_lab01']} Mbps)"),
        formula="100*(medN2BS-medN2)/medN2; wall from harness time.time() wall_s medians",
        attempted=n_ids("N2", "N2BS"), valid=n_ids("N2", "N2BS"),
        median=None, median_null_reason=POINT_MEDIAN_REASON,
        range=None, range_null_reason=POINT_RANGE_REASON,
        point_estimates={"decode_improvement_pct": bs_improvement_pct,
                         "wall_time_reduction_pct": wall_reduction_pct,
                         "n2_decode_median_tok_s": pmed("N2"),
                         "n2bs_decode_median_tok_s": pmed("N2BS"),
                         "n2_wall_median_s": wall("N2"),
                         "n2bs_wall_median_s": wall("N2BS")},
        per_condition={"N2": per_condition("N2"), "N2BS": per_condition("N2BS")},
        exclusions="none",
        limitations=(f"wall_s is controller wall-clock (time.time) including prompt+decode+HTTP overhead; "
                     f"decode medians are upstream server timings. Measured prompt-processing throughput "
                     f"(upstream prompt_per_second median) at 100 Mbps is essentially unchanged "
                     f"(N2 {summary['N2']['prompt_tok_s_upstream']['median']:.4f} vs "
                     f"N2BS {summary['N2BS']['prompt_tok_s_upstream']['median']:.4f} tok/s); that is a "
                     "throughput measurement reported separately from inferred traffic composition, and no "
                     "claim that isolated prefill-traffic is identical under both sampling modes is made"))

    add("C-BS-UNRESTRICTED", "corrected", "DERIVED", True,
        f"Reported separately from C-BS100: unrestricted CPU-sampled N0 median is {pmed('N0'):.4f} tok/s; "
        f"N2BS median {pmed('N2BS'):.4f} tok/s is {100 * pmed('N2BS') / pmed('N0'):.2f}% of that CPU-sampled "
        f"unrestricted median, and the unrestricted backend-sampled singleton BS0 is {pmed('BS0'):.4f} tok/s "
        f"({100 * pmed('BS0') / pmed('N0'):.2f}% of N0, exploratory).",
        metric="cross-condition unrestricted comparison (separate reporting)",
        units="tok/s; percent of N0",
        source_ids=ids("N0") + ids("N2BS") + ids("BS0"),
        baseline=f"N0 median {pmed('N0'):.4f} tok/s (unshaped, CPU-sampled)",
        formula="100*med/median(N0), computed per condition",
        attempted=n_ids("N0", "N2BS", "BS0"), valid=n_ids("N0", "N2BS", "BS0"),
        median=None,
        median_null_reason=("no pooled median: percentages are per-condition point estimates against "
                            "the N0 baseline across unlike conditions (shaped N2BS, singleton BS0)"),
        range=None,
        range_null_reason=("no observed range: min/max across unlike conditions (a singleton and a "
                           "shaped triple) is not an observed range of one quantity"),
        point_estimates={"n0_decode_median_tok_s": pmed("N0"),
                         "n2bs_pct_of_n0": 100 * pmed("N2BS") / pmed("N0"),
                         "bs0_pct_of_n0": 100 * pmed("BS0") / pmed("N0"),
                         "bs0_decode_tok_s": pmed("BS0")},
        per_condition={"N0": per_condition("N0"), "N2BS": per_condition("N2BS"),
                       "BS0": per_condition("BS0")},
        exclusions="BS0 retained as singleton exploratory; not pooled",
        limitations="Do NOT describe this as recovery of unrestricted backend-sampled throughput: the only unrestricted backend-sampled observation is the BS0 singleton (first-request anomaly profile), which is below N0. No unrestricted backend-sampled triple exists.")

    bw_pct = {p: 100 * pmed(p) / pmed("N0") for p in ("N1", "N2", "N4", "N0R")}
    add("C-BW-PCT", "corrected", "DERIVED", True,
        f"Decode as percent of opening unrestricted N0 median ({pmed('N0'):.4f} tok/s): "
        + ", ".join(f"{p} {bw_pct[p]:.3f}%" for p in ("N1", "N2", "N4"))
        + f", N0R bracket {bw_pct['N0R']:.3f}%.",
        metric="decode retention vs unrestricted split baseline",
        units="percent",
        source_ids=ids("N0") + ids("N1") + ids("N2") + ids("N4") + ids("N0R"),
        baseline="N0 median (opening, unshaped CPU-sampled)",
        formula="100*median(profile)/median(N0), computed per profile; N0R shown separately to expose drift, not pooled into baseline",
        attempted=n_ids("N0", "N1", "N2", "N4", "N0R"), valid=n_ids("N0", "N1", "N2", "N4", "N0R"),
        median=None,
        median_null_reason="no pooled median: each percentage is a per-profile point estimate against the N0 baseline",
        range=None,
        range_null_reason="no observed range: percentages span unlike shaping conditions, not replicates of one quantity",
        point_estimates={f"{p}_pct_of_n0": bw_pct[p] for p in ("N1", "N2", "N4", "N0R")},
        per_condition={p: per_condition(p) for p in ("N0", "N1", "N2", "N4", "N0R")},
        exclusions="none; all attempted samples retained including N4 first-request anomaly",
        limitations="Percentages use corrected upstream decode medians; original report percentages (99.3/70.4/32.8) were numerically similar because the 64/63 defect partially cancels in ratios, but absolute tok/s and token times were wrong")

    cpu_diag = diag_calc["default_cpu_sampled"]
    bs_diag = diag_calc["backend_sampled"]
    add("C-PAYLOAD", "corrected", "DERIVED", True,
        f"Diagnostic traffic model B(N) = B1 + (N-1)*D over {cpu_pair['sixtyfour_token']['max_tokens'] - cpu_pair['one_token']['max_tokens']} "
        f"additional decode intervals: CPU-sampled B1 tx/rx "
        f"{cpu_diag['one_token_total_tx_bytes']}/{cpu_diag['one_token_total_rx_bytes']} B, D tx "
        f"{cpu_diag['decode_tx_bytes_per_additional_decode_interval']:.2f} B/interval, rx "
        f"{cpu_diag['decode_rx_bytes_per_additional_decode_interval']:.2f} B/interval; backend-sampled B1 tx/rx "
        f"{bs_diag['one_token_total_tx_bytes']}/{bs_diag['one_token_total_rx_bytes']} B, D tx "
        f"{bs_diag['decode_tx_bytes_per_additional_decode_interval']:.2f} B/interval, rx "
        f"{bs_diag['decode_rx_bytes_per_additional_decode_interval']:.2f} B/interval; return D reduction factor "
        f"{diag_calc['reduction_factor_rx']:.1f}x (approximately 762x).",
        metric="interface-counter bytes per additional decode interval by direction and sampling mode",
        units="bytes (interface counters, overhead included)",
        source_ids=["DIAG-CPU-1", "DIAG-CPU-64", "DIAG-BS-1", "DIAG-BS-64"],
        baseline="paired 1-token vs 64-token diagnostic requests, same server/prompt, no reshaping between pair members",
        formula="D=(bytes64-bytes1)/63 per direction/mode; B(N)=B1+(N-1)*D with B1 the observed one-token total; zero-token extrapolated intercept = B1-D (mathematical extrapolation only, not measured prefill-traffic)",
        attempted=4, valid=4,
        median=None,
        median_null_reason=("no pooled median: slopes are per-mode point estimates from a single "
                            "diagnostic pair per mode; pooling the two modes would invent a median "
                            "across unlike sampling conditions"),
        range=None,
        range_null_reason=("no observed range: the two mode slopes are unlike conditions with n=1 pair "
                           "each, not replicates of one quantity"),
        point_estimates={"reduction_factor_rx": diag_calc["reduction_factor_rx"]},
        per_mode_diagnostics={"default_cpu_sampled": cpu_diag, "backend_sampled": bs_diag},
        exclusions="none available: exactly one diagnostic pair per mode exists in recovered record",
        limitations=("n=1 pair per mode; interface counters include Ethernet/IP/TCP/RPC overhead and are not "
                     "application payload alone; forward-traffic tensor composition unresolved. B1 includes "
                     "prompt processing, first-token production, request overhead and any other unresolved "
                     "fixed traffic. The zero-token extrapolated intercept (B1-D) is a mathematical "
                     "extrapolation to zero generated tokens, not independently measured prefill-traffic, "
                     "and no phase attribution is established; no claim that isolated prefill-traffic is "
                     "identical under both sampling modes is made. Measured prompt-processing throughput "
                     "(upstream prompt_per_second per profile) is reported separately in per-profile claims "
                     "and is not an inferred traffic-composition quantity"))

    published_rx_d = 995650.0
    published_rx_intercept = 30773924.0
    corrected_rx_d = cpu_diag["decode_rx_bytes_per_additional_decode_interval"]
    corrected_rx_intercept = cpu_diag["zero_token_extrapolated_intercept_rx_bytes"]
    orig_delta = published_rx_d - corrected_rx_d
    add("C-PAYLOAD-ORIGINAL", "superseded", "UNVERIFIED", False,
        f"Original published default return D {published_rx_d:.0f} B per additional decode interval and published "
        f"zero-token extrapolated intercept {published_rx_intercept:.0f} B are superseded: recovered pair yields "
        f"D_rx {corrected_rx_d:.2f} B and extrapolated intercept {corrected_rx_intercept:.2f} B "
        f"(difference {orig_delta:.2f} B/interval, {100 * orig_delta / corrected_rx_d:.3f}%).",
        metric="original published diagnostic slopes", units="bytes per additional decode interval; bytes",
        source_ids=["DIAG-CPU-1", "DIAG-CPU-64"], baseline="recovered diagnostic pair arithmetic",
        formula=(f"({cpu_pair['sixtyfour_token']['lab01_rx_bytes']}-"
                 f"{cpu_pair['one_token']['lab01_rx_bytes']})/63"),
        attempted=2, valid=2,
        median=None,
        median_null_reason="superseded published point estimate; not an observed distribution statistic",
        range=None,
        range_null_reason="superseded published point estimate; no observed range exists",
        point_estimates={"published_return_d_bytes": published_rx_d,
                         "published_zero_token_extrapolated_intercept_rx_bytes": published_rx_intercept,
                         "corrected_return_d_bytes": corrected_rx_d,
                         "corrected_zero_token_extrapolated_intercept_rx_bytes": corrected_rx_intercept,
                         "difference_bytes_per_interval": orig_delta},
        exclusions="n/a (superseded arithmetic)", limitations="effect on conclusions is negligible (<0.02%) but exact narration must use corrected derived values")

    add("C-LOGITS-SIZE", "corrected", "DERIVED", True,
        f"One FP32 vocab vector is {manifest['model']['geometry']['n_vocab']}*4 = {vocab_fp32_bytes} B; recovered CPU-sampled return D "
        f"{corrected_rx_d:.2f} B exceeds it by {diag_calc['rx_slope_minus_fp32_bytes']:.2f} B "
        f"({diag_calc['rx_slope_over_fp32_pct']:.3f}%), consistent with one full-vocabulary FP32 "
        "logits-sized transfer per decode step plus interface/protocol overhead.",
        metric="FP32 logits vector size vs measured return D", units="bytes; percent",
        source_ids=["DIAG-CPU-1", "DIAG-CPU-64"], baseline=f"{manifest['model']['geometry']['n_vocab']} vocab (server log geometry, campaign-manifest.json)",
        formula=f"{manifest['model']['geometry']['n_vocab']}*4; D_rx-{vocab_fp32_bytes}; 100*(D_rx-{vocab_fp32_bytes})/{vocab_fp32_bytes}",
        attempted=1, valid=1,
        median=None,
        median_null_reason="constant geometry-derived size compared against one per-mode point estimate; no sample distribution",
        range=None, range_null_reason=POINT_RANGE_REASON,
        point_estimates={"fp32_vocab_bytes": vocab_fp32_bytes,
                         "cpu_sampled_return_d_bytes": corrected_rx_d,
                         "excess_bytes": diag_calc["rx_slope_minus_fp32_bytes"],
                         "excess_pct": diag_calc["rx_slope_over_fp32_pct"]},
        exclusions="none",
        limitations="Traffic volume alone does not identify a tensor (issue #354 prohibition). Tensor placement is INFERRED from pinned upstream source (see C-PLACEMENT), not measured from counters")

    add("C-PLACEMENT", "corrected", "INFERRED", True,
        "Upstream b12969 source places the output layer on the last split device (llama-model.cpp dev_output=get_layer_buft_list(n_layer_all)) and embedding on CPU; with the single RPC worker as last device, output projection is on lab02 while default sampling is CPU-side. -bs registers samplers into the context graph (common.cpp/arg.cpp) so argmax/greedy sampling can execute on the output device. Combined with measured slopes, this supports (does not by counter volume alone prove) logits return by default and sampled-token return under -bs.",
        metric="output placement / sampling locus (source-supported inference)", units="n/a",
        source_ids=["DIAG-CPU-1", "DIAG-CPU-64", "DIAG-BS-1", "DIAG-BS-64"] + ids("N0") + ids("N2BS"),
        baseline="pinned upstream commit 74e7f44650e264c311e777cd894e24f9847dc050",
        formula="source inspection: src/llama-model.cpp get_layer_buft_list/dev_output; common/arg.cpp -bs; common/common.cpp backend sampler registration; src/llama-sampler.cpp greedy argmax graph",
        attempted=4, valid=4, median=None,
        median_null_reason="qualitative placement inference; no numerical sample distribution",
        range=None,
        range_null_reason="qualitative placement inference; no observed numerical range",
        exclusions="none",
        limitations="No RPC-level tracing was performed; per-tensor attribution of forward and prefill streams remains unresolved. Wording must say 'consistent with / supported by source placement', not 'counters prove tensor X'")

    add("C-BW-MODEL", "corrected", "ESTIMATED", True,
        f"Serial-transfer model token_time = {cfit*1000:.2f} ms + {Bfit:.0f} B * 8 / rate fits shaped medians with residuals N1 {residuals['N1']['residual_measured_vs_predicted_pct']:+.2f}%, N2 {residuals['N2']['residual_measured_vs_predicted_pct']:+.2f}%, N4 {residuals['N4']['residual_measured_vs_predicted_pct']:+.2f}%. Estimated 90%-of-N0 threshold is {threshold90:.0f} Mbps (interpolation); lowest tested configured rate at/above 90% is 1000 Mbps (achieved {rates['N1']} Mbps, {bw_pct['N1']:.3f}% of N0).",
        metric="bandwidth serial-transfer model and 90% threshold", units="tok/s; Mbps (achieved, per direction)",
        source_ids=ids("N4") + ids("N2") + ids("N1") + ids("N0"),
        baseline=f"90% of opening N0 median = {target90:.4f} tok/s",
        formula=(f"least-squares token_time = c + B*8/rate on N4/N2/N1 medians at achieved mean rates "
                 f"({rates['N4']}, {rates['N2']}, {rates['N1']} Mbps)"),
        attempted=n_ids("N4", "N2", "N1", "N0"), valid=n_ids("N4", "N2", "N1", "N0"),
        median=None,
        median_null_reason="model-derived point estimate from three per-condition medians; not a sample median",
        range=None, range_null_reason=POINT_RANGE_REASON,
        point_estimates={"threshold_90pct_mbps_estimated": threshold90,
                         "threshold_90pct_mbps_sensitivity_fixed_diag_slope": threshold90_alt,
                         "c_seconds": cfit, "B_bytes": Bfit},
        per_condition={p: per_condition(p) for p in ("N4", "N2", "N1", "N0")},
        exclusions="none; N4 first-request anomaly retained in median of 3",
        limitations=(f"ESTIMATED interpolation between tested 100 and 1000 Mbps configured rates, not a tested rate. "
                     f"Model-form sensitivity: fixing B at the diagnostic return D ({b_diag_rx:.0f} B) with c from the N0 token "
                     f"time gives ~{threshold90_alt:.0f} Mbps; fitted B ({Bfit:.0f} B) agrees with the diagnostic return D "
                     f"({b_diag_rx:.0f} B) within {fit_vs_diag_pct:.2f}%. Some transfer/compute overlap is absorbed into fitted c"))

    def chrono(profile):
        return summary[profile]["decode_tok_s"]["values_in_ts_order"]

    def fmt_vals(vals):
        return "/".join(f"{v:.4f}" for v in vals)

    add("C-MEM24", "corrected", "DERIVED", True,
        f"24 GiB chronology (separate configurations, never pooled): split MEM24WARM warmup "
        f"{fmt_vals(chrono('MEM24WARM'))} tok/s (singleton, first request after resize/reload), then "
        f"MEM24B1 in chronological order {fmt_vals(chrono('MEM24B1'))} tok/s; single-VM MEM24B0WARM "
        f"warmup {fmt_vals(chrono('MEM24B0WARM'))} tok/s (singleton), then MEM24B0 in chronological "
        f"order {fmt_vals(chrono('MEM24B0'))} tok/s (not pooled with warmup). No pooled median across "
        "the chronological sequence is reported.",
        metric="24 GiB decode chronology by configuration", units="tok/s",
        source_ids=ids("MEM24WARM") + ids("MEM24B1") + ids("MEM24B0WARM") + ids("MEM24B0"),
        baseline="within-configuration chronological sequence from warmup through every subsequent sample",
        formula=("upstream predicted_per_second per attempt in timestamp order; warmups listed "
                 "separately from timed samples; per-configuration chronology only"),
        attempted=n_ids("MEM24WARM", "MEM24B1", "MEM24B0WARM", "MEM24B0"),
        valid=n_ids("MEM24WARM", "MEM24B1", "MEM24B0WARM", "MEM24B0"),
        median=None,
        median_null_reason=("pooled median inapplicable: the chronological attempts span two "
                            "configurations and include warmups; a pooled median would invent a "
                            "statistic for a sequence that is not one sample distribution. "
                            "Per-configuration chronology is reported instead"),
        range=None,
        range_null_reason=("pooled range inapplicable for the same reason: min/max across both "
                           "configurations and warmups is not an observed range of one condition"),
        per_configuration_chronology={
            "split": {"warmup_decode_tok_s_in_ts_order": chrono("MEM24WARM"),
                      "timed_decode_tok_s_in_ts_order": chrono("MEM24B1")},
            "single_vm": {"warmup_decode_tok_s_in_ts_order": chrono("MEM24B0WARM"),
                          "timed_decode_tok_s_in_ts_order": chrono("MEM24B0")}},
        exclusions="none; warmups listed explicitly, not excluded silently and not counted as steady-state timed samples",
        limitations="Measured feasibility only: both configurations executed the workload at 24 GiB guest RAM. Single-VM model file (35.17 GB) exceeds guest RAM, so execution necessarily involves file-backed mappings/page cache; guest RSS/HWM and pressure lines are recorded per attempt but host caching cannot be separated from guest file cache in this data. No sustained-duration steady-state, cache-churn, or residency-stability claim is supported (see withdrawn claims)")

    content_lengths = [a["output_check"]["content_length_chars"] for a in sample_attempts]
    all_identical = all(a["output_check"]["content_equals_b0_reference"] for a in sample_attempts)
    all_start_85 = all(a["output_check"]["content_stripped_starts_with_85"] for a in sample_attempts)
    unique_lengths = sorted(set(content_lengths))
    add("C-CORRECTNESS", "corrected", "MEASURED", True,
        f"All {len(sample_attempts)} committed 64-token contents are byte-identical to one another and to the "
        f"B0 reference (content length {unique_lengths} chars); stripped content begins with '85' "
        f"(all_start_with_85={all_start_85}) and continues with additional generated material. Exact "
        "content-text agreement is established; token-ID equivalence is not (no token IDs recorded).",
        metric="exact output agreement and arithmetic-answer presence", units="attempts; characters",
        source_ids=[a["attempt_id"] for a in sample_attempts],
        baseline="B0 first sample content",
        formula="string equality over all records; lstrip().startswith('85') as separate presence check",
        attempted=len(sample_attempts), valid=len(sample_attempts),
        median=None,
        median_null_reason=("content length is a constant observed value across records, not a "
                            "sample distribution; reported as an observation, not a median"),
        range=None,
        range_null_reason=("no observed range: lengths are constant across all records; a duplicated "
                           "point value must not be presented as a range"),
        point_estimates={"n_contents": len(sample_attempts),
                         "unique_content_lengths_chars": unique_lengths,
                         "all_byte_identical": all_identical,
                         "all_stripped_start_with_85": all_start_85},
        exclusions="none",
        limitations="Instruction adherence (answer-only) is NOT established: output begins with 85 after whitespace but continues with further generated text (additional arithmetic prompts/answers), so exact-output agreement must not be narrated as instruction-following success. Token-ID equivalence: UNVERIFIED (see U-TOKENID)")

    add("U-SERIAL-COUNT", "withdrawn", "INFERRED", False,
        "Exact serial RPC dependency count per decode token (original: approximately 1 RTT/token as an exact structural count) is withdrawn as an exact claim.",
        metric="serial RPC dependencies per token", units="count (dimensionless)",
        source_ids=ids("N1") + ids("N3"), baseline="N1 matched control",
        formula=f"token-time difference {token_time_diff_ms:.3f} ms vs measured RTT difference {rtt_diff_ms:.3f} ms",
        attempted=n_ids("N1", "N3"), valid=n_ids("N1", "N3"),
        median=None, median_null_reason="withdrawn qualitative count claim; no numerical sample distribution",
        range=None, range_null_reason="withdrawn qualitative count claim; no observed numerical range",
        exclusions="none",
        limitations="Difference is consistent with roughly one round-trip-scale serial term, but qdisc implementations differ (tbf vs netem), achieved rates differ slightly, and no RPC tracing exists. Do not narrate an exact dependency count")

    add("U-MEM24-STEADY", "withdrawn", "UNVERIFIED", False,
        f"Withdrawn: immediate full-speed split operation at first 24 GiB request, absence of cache churn, sustained single-VM steady state, and proven residency stability. MEM24WARM ({fmt_vals(chrono('MEM24WARM'))} tok/s) directly contradicts immediate full-speed first-request split operation; only {len(chrono('MEM24B1'))} and {len(chrono('MEM24B0'))} post-warmup samples per 24 GiB configuration exist.",
        metric="24 GiB warmup/steady-state characterization", units="tok/s; n/a",
        source_ids=ids("MEM24WARM") + ids("MEM24B1") + ids("MEM24B0WARM") + ids("MEM24B0"),
        baseline="within-configuration chronology",
        formula="per-attempt upstream decode rates",
        attempted=n_ids("MEM24WARM", "MEM24B1", "MEM24B0WARM", "MEM24B0"),
        valid=n_ids("MEM24WARM", "MEM24B1", "MEM24B0WARM", "MEM24B0"),
        median=None,
        median_null_reason="withdrawn claim; chronological attempts span two configurations and include warmups, so no pooled median is reported",
        range=None,
        range_null_reason="withdrawn claim; no pooled range across unlike configurations/warmups is reported",
        exclusions="none",
        limitations="Short post-warmup series cannot establish sustained steady state, churn absence, or stability. Guest memory vs file-backed mapping vs host caching are not separable in retained counters")

    add("U-BS-RECOVERY", "withdrawn", "UNVERIFIED", False,
        f"Withdrawn: any claim that backend sampling recovers unrestricted backend-sampled throughput. The sole unrestricted -bs observation (BS0, {pmed('BS0'):.4f} tok/s) is a first-request-anomaly singleton below CPU-sampled N0 ({pmed('N0'):.4f} tok/s).",
        metric="unrestricted backend-sampled decode rate", units="tok/s",
        source_ids=ids("BS0") + ids("WARMUPBS"), baseline=f"N0 CPU-sampled unrestricted median {pmed('N0'):.4f} tok/s",
        formula="upstream predicted_per_second (singleton)",
        attempted=n_ids("BS0", "WARMUPBS"), valid=n_ids("BS0", "WARMUPBS"),
        median=None,
        median_null_reason=("no pooled median: one exploratory singleton plus one warmup are unlike "
                            "attempt kinds, not a timed sample distribution"),
        range=None,
        range_null_reason=("no observed range: min/max across a warmup and a singleton would pool "
                           "unlike attempt kinds"),
        point_estimates={"bs0_decode_tok_s": pmed("BS0"),
                         "warmupbs_decode_tok_s": pmed("WARMUPBS")},
        exclusions="none; BS0 labeled exploratory singleton",
        limitations="BS0 remains exploratory. WARMUPBS is a warmup, not a timed sample. No unrestricted -bs triple exists")

    add("U-TOKENID", "withdrawn", "UNVERIFIED", False,
        "Token-ID equivalence across profiles is unverified: samples record content text and timings only; no token IDs were captured.",
        metric="token-ID agreement", units="n/a",
        source_ids=[a["attempt_id"] for a in sample_attempts], baseline="B0 reference",
        formula="unavailable (field absent)",
        attempted=len(sample_attempts), valid=len(sample_attempts), median=None,
        median_null_reason="unavailable measurement; field absent from retained records, null not zero",
        range=None,
        range_null_reason="unavailable measurement; no observed values exist to range over",
        exclusions="n/a",
        limitations="Byte-identical text under greedy decoding is strong content evidence but is not token-ID evidence")

    add("U-FIRSTOUTPUT", "withdrawn", "UNVERIFIED", False,
        "First observed output latency / time-to-first-token is unverified for every attempt: original harness used stream=false and recorded no per-token arrival times. Server prompt_ms measures prompt processing only and must not be renamed first-output latency.",
        metric="first observed output time", units="seconds (unavailable)",
        source_ids=[a["attempt_id"] for a in sample_attempts], baseline="n/a",
        formula="unavailable (no streaming timestamps)",
        attempted=len(sample_attempts), valid=len(sample_attempts), median=None,
        median_null_reason="unavailable measurement; field absent from retained records, null not zero",
        range=None,
        range_null_reason="unavailable measurement; no observed values exist to range over",
        exclusions="n/a",
        limitations="Nonstreaming limitation is a historical instrumentation gap; do not retroactively assert TTFT from prompt_ms, predicted_ms, or wall_s")

    add("U-CPU-FAULTS", "withdrawn", "UNVERIFIED", False,
        "Per-attempt CPU utilization and page-fault counts are unverified: CPU was not snapshotted per attempt, and fault fields were grepped by name from /proc/PID/stat (unnamed numeric fields), yielding no values in any sample.",
        metric="CPU utilization; minflt/majflt", units="percent (unavailable); counts (unavailable)",
        source_ids=[a["attempt_id"] for a in sample_attempts], baseline="n/a",
        formula="unavailable (grep pattern cannot match /proc/PID/stat format; fields 10=minflt, 12=majflt would be required)",
        attempted=len(sample_attempts), valid=len(sample_attempts), median=None,
        median_null_reason="unavailable measurement; field absent from retained records, null not zero",
        range=None,
        range_null_reason="unavailable measurement; no observed values exist to range over",
        exclusions="n/a",
        limitations="Memory pressure lines and VmRSS/VmHWM were captured and are in the ledger; they are not CPU utilization or fault evidence")

    claim_ledger = {
        "description": "Narration claim ledger for InferSwarm #354 corrected evidence. Every claim carries metric, units, source attempt IDs, baseline, formula, attempted/valid counts, median, range, exclusions, limitations, classification (MEASURED/DERIVED/ESTIMATED/INFERRED/UNVERIFIED), and approved_for_narration. All numerical values are generated from retained observations by analyze_corrected.py. Median/range are reported only for genuine per-condition distributions (n>=2 within one condition); derived comparisons are point_estimates with per_condition statistics; inapplicable pooled statistics are null with median_null_reason/range_null_reason. Withdrawn claims (U-*) and superseded claims must not appear in narration or graphics.",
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
    lines.append(f"Diagnostics: CPU-sampled decode tx {diag_calc['default_cpu_sampled']['decode_tx_bytes_per_additional_decode_interval']:.2f} B/interval, rx {diag_calc['default_cpu_sampled']['decode_rx_bytes_per_additional_decode_interval']:.2f} B/interval; "
                 f"BS decode tx {diag_calc['backend_sampled']['decode_tx_bytes_per_additional_decode_interval']:.2f} B/interval, rx {diag_calc['backend_sampled']['decode_rx_bytes_per_additional_decode_interval']:.2f} B/interval; factor {diag_calc['reduction_factor_rx']:.1f}x.")
    lines.append("Diagnostic model: B(N) = B1 + (N-1)*D, D = (B64-B1)/63. B1 is the observed one-token request total.")
    for mode_name, mode_key in (("CPU-sampled", "default_cpu_sampled"), ("Backend-sampled", "backend_sampled")):
        d = diag_calc[mode_key]
        lines.append(f"{mode_name}: B1 tx {d['one_token_total_tx_bytes']} B, rx {d['one_token_total_rx_bytes']} B; "
                     f"D tx {d['decode_tx_bytes_per_additional_decode_interval']:.2f} B/interval, rx {d['decode_rx_bytes_per_additional_decode_interval']:.2f} B/interval; "
                     f"zero-token extrapolated intercept tx {d['zero_token_extrapolated_intercept_tx_bytes']:.2f} B, rx {d['zero_token_extrapolated_intercept_rx_bytes']:.2f} B "
                     "(mathematical extrapolation to zero generated tokens only; not independently measured prefill-traffic, no phase attribution established).")
    lines.append(f"Bandwidth model LSQ: c={cfit*1000:.2f} ms B={Bfit:.1f} bytes; 90% threshold estimated {threshold90:.1f} Mbps (interpolation).")
    lines.append(f"Attempts in ledger: {len(attempts)} ({len(sample_attempts)} samples + {len(attempts) - len(sample_attempts)} diagnostics). All {len(sample_attempts)} contents byte-identical: {all_identical}.")
    (EV / "analysis-summary-corrected.txt").write_text("\n".join(lines) + "\n")
    # analysis-summary.txt is the historical derived filename; regenerate
    # corrected so the defective legacy table is not left as current truth.
    (EV / "analysis-summary.txt").write_text("\n".join(lines) + "\n")
    print(f"wrote attempt-ledger.jsonl ({len(attempts)}), summary-corrected.json, claim-ledger.json ({len(claims)} claims), chart-data.json, analysis-summary-corrected.txt")
    print(f"model c_ms={cfit*1000:.4f} B={Bfit:.2f} threshold90_mbps={threshold90:.3f}")
    print(f"latency_penalty_pct={latency_penalty_pct:.4f} token_diff_ms={token_time_diff_ms:.4f} bs_improve_pct={bs_improvement_pct:.4f} wall_reduction_pct={wall_reduction_pct:.4f}")


if __name__ == "__main__":
    main()
