#!/usr/bin/env python3
"""#358 offline analyzer: one documented command regenerates all derived
artifacts from the raw private attempt ledger.

Usage:
  python3 tools/issue358-bandwidth/analyze358.py \
      --ledger <attempt-ledger.jsonl> --out <outdir> \
      [--manifest tools/issue358-bandwidth/campaign358-manifest.json]

Outputs (deterministic): summary.json, results.csv, chart-data.json,
claim-ledger.json, claims.txt, graph-decode-curves.svg,
graph-retention.svg, graph-response.svg, graph-traffic.svg,
sanitized-ledger.jsonl, cot-index.json, cot-index.md.
Retention denominators are the same-mode unrestricted OPENING medians;
closing controls are reported as drift and never pooled. Thresholds
(90%/95%) are selections among tested rates only — never interpolated.
"""
import argparse, csv, io, json, statistics, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "issue357-measurement"))
import measurement as M

RATES = [1000, 500, 250, 100, 50, 25, 10]
MODES = [("DEF", "default sampling"), ("BE", "backend sampling")]


def _fin(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x and abs(x) != float("inf")


def median_or_none(vals):
    vals = [v for v in vals if _fin(v)]
    return statistics.median(vals) if vals else None


def lowest_retaining(retention_by_rate, threshold):
    """Lowest TESTED rate whose retention >= threshold. No interpolation."""
    ok = [(r, v) for r, v in retention_by_rate.items() if _fin(v) and v >= threshold]
    if not ok:
        return {"rate_mbit": None, "retention_pct": None,
                "reason": f"no tested rate retained >= {threshold}% for this mode"}
    r, v = min(ok)
    return {"rate_mbit": r, "retention_pct": v,
            "note": "lowest tested rate meeting threshold; nonmonotonic cells listed in retention table"}


def cond_rows(latest, cid):
    return [r for r in latest if r.get("condition_label") == cid and r.get("attempt_kind") == "sample"
            and str(r.get("status", "")).lower() in M.VALID_STATUSES]


def per_condition_extra(rows):
    def med(getter):
        return median_or_none([getter(r) for r in rows])
    def sm(r, k):
        s = r.get("streaming") or {}
        v = s.get(k)
        return v if _fin(v) else None
    def mx_gap(r):
        gaps = (r.get("streaming") or {}).get("inter_visible_content_gaps_s") or []
        gaps = [g for g in gaps if _fin(g)]
        return max(gaps) if gaps else None
    def delta(r, k):
        d = (r.get("deltas") or {}).get(k)
        return d if _fin(d) else None
    return {
        "first_visible_s_median": med(lambda r: sm(r, "first_visible_s")),
        "completion_s_median": med(lambda r: sm(r, "completion_s")),
        "wall_s_median": med(lambda r: r.get("wall_s") if _fin(r.get("wall_s")) else None),
        "prompt_processing_s_server_median": med(lambda r: r.get("prompt_processing_s_server")),
        "max_visible_gap_s_median": med(mx_gap),
        "max_visible_gap_s_max": (max([mx_gap(r) for r in rows if mx_gap(r) is not None], default=None)),
        "lab01_tx_bytes_median": med(lambda r: delta(r, "lab01_tx_bytes")),
        "lab01_rx_bytes_median": med(lambda r: delta(r, "lab01_rx_bytes")),
        "lab02_tx_bytes_median": med(lambda r: delta(r, "lab02_tx_bytes")),
        "lab02_rx_bytes_median": med(lambda r: delta(r, "lab02_rx_bytes")),
        "decode_values": [r.get("decode_tok_s") for r in rows if _fin(r.get("decode_tok_s"))],
        "outputs": [{"attempt_id": r.get("attempt_id"), "content": r.get("content"),
                     "content_sha256": r.get("content_sha256"),
                     "expected_answer_present": (r.get("output_checks") or {}).get("expected_answer_present"),
                     "instruction_adherence": (r.get("output_checks") or {}).get("instruction_adherence"),
                     "token_agreement": (r.get("output_checks") or {}).get("token_agreement"),
                     "token_agreement_detail": (r.get("output_checks") or {}).get("token_agreement_detail")} for r in rows],
    }


def diagnostic_traffic(latest, pfx):
    """Incremental per-decode-interval bytes from matched 1/64-token pairs."""
    def totals(label):
        rs = [r for r in latest if r.get("condition_label") == label and r.get("attempt_kind") == "diagnostic"
              and str(r.get("status", "")).lower() in M.VALID_STATUSES]
        out = {}
        for k in ("lab01_tx_bytes", "lab01_rx_bytes"):
            out[k] = median_or_none([(r.get("deltas") or {}).get(k) for r in rs])
        out["attempt_ids"] = [r.get("attempt_id") for r in rs]
        out["n"] = len(rs)
        return out
    b1, b64 = totals(f"DIAG-{pfx}-1TOK"), totals(f"DIAG-{pfx}-64TOK")
    res = {"one_token": b1, "sixtyfour_token": b64}
    for k in ("lab01_tx_bytes", "lab01_rx_bytes"):
        if b1.get(k) is not None and b64.get(k) is not None:
            d = (b64[k] - b1[k]) / 63.0
            res[k + "_per_decode_interval"] = d
            res[k + "_network_limited_tok_s_at_rate"] = {
                str(r): (r * 1e6 / 8.0) / d if d > 0 else None for r in (1000, 500, 250, 100, 50, 25, 10)}
        else:
            res[k + "_per_decode_interval"] = None
            res[k + "_missing_reason"] = "diagnostic pair incomplete or NIC deltas unavailable; incremental traffic unverified for this direction"
    if res.get("lab01_tx_bytes_per_decode_interval") and res.get("lab01_rx_bytes_per_decode_interval"):
        res["reduction_factor_rx_per_interval_vs_default"] = None  # filled by caller cross-mode
    return res


def _sanitize_deep(v):
    if isinstance(v, str): return M.sanitize_text(v)
    if isinstance(v, dict): return {k: _sanitize_deep(x) for k, x in v.items()}
    if isinstance(v, list): return [_sanitize_deep(x) for x in v]
    return v


def sanitize_row(r):
    drop = {"telemetry_before", "telemetry_after"}
    out = {}
    for k, v in r.items():
        if k in drop:
            out[k] = {"redacted_reason": "raw telemetry removed in sanitized ledger; parsed deltas retained"}
        else:
            out[k] = _sanitize_deep(v)
    return out


# ---------- deterministic SVG line charts ----------
def _scale(v, lo, hi, px_lo, px_hi):
    if hi == lo: return (px_lo + px_hi) / 2.0
    return px_lo + (v - lo) * (px_hi - px_lo) / (hi - lo)


def line_chart(title, xs, series, y_label, h_lines=()):
    W, H, pad_l, pad_b, pad_t = 760, 400, 70, 60, 40
    vals = [v for _, ys in series for v in ys if _fin(v)]
    if not vals: vals = [0, 1]
    lo, hi = min(vals), max(vals)
    if h_lines: lo = min(lo, min(v for v, _ in h_lines)); hi = max(hi, max(v for v, _ in h_lines))
    span = (hi - lo) or 1.0; lo -= 0.05 * span; hi += 0.05 * span
    xpos = {x: pad_l + i * (W - pad_l - 20) / max(len(xs) - 1, 1) for i, x in enumerate(xs)}
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
             f"<title>{title}</title>",
             f'<text x="70" y="24" font-size="16">{title}</text>',
             f'<text x="10" y="{H//2}" font-size="12" transform="rotate(-90 14 {H//2})">{y_label}</text>']
    for hv, lab in h_lines:
        y = _scale(hv, lo, hi, H - pad_b, pad_t)
        parts.append(f'<line x1="{pad_l}" y1="{y:.1f}" x2="{W-20}" y2="{y:.1f}" stroke="#cc3333" stroke-dasharray="5,3"/>'
                     f'<text x="{W-24}" y="{y-4:.1f}" font-size="11" fill="#cc3333" text-anchor="end">{lab}</text>')
    colors = ["#3366cc", "#cc7a1a", "#2a9d5f"]
    for si, (name, ys) in enumerate(series):
        pts = [(xpos[x], _scale(v, lo, hi, H - pad_b, pad_t)) for x, v in zip(xs, ys) if _fin(v)]
        if len(pts) >= 2:
            parts.append(f'<polyline fill="none" stroke="{colors[si % len(colors)]}" stroke-width="2" points="'
                         + " ".join(f"{x:.1f},{y:.1f}" for x, y in pts) + '"/>')
        for (x, y), v in zip(pts, [v for v in ys if _fin(v)]):
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="3.5" fill="{colors[si % len(colors)]}"/>'
                         f'<text x="{x:.1f}" y="{y-8:.1f}" font-size="10" text-anchor="middle">{v:.3g}</text>')
        parts.append(f'<text x="{pad_l + si*180}" y="{H-12}" font-size="12" fill="{colors[si % len(colors)]}">{name}</text>')
    for x in xs:
        parts.append(f'<text x="{xpos[x]:.1f}" y="{H-pad_b+16}" font-size="11" text-anchor="middle">{x}</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", required=True); ap.add_argument("--out", required=True)
    ap.add_argument("--manifest", default=str(Path(__file__).resolve().parent / "campaign358-manifest.json"))
    a = ap.parse_args()
    manifest = json.loads(Path(a.manifest).read_text())
    merrs = M.validate_manifest(manifest)
    if merrs: raise SystemExit("manifest invalid: " + "; ".join(merrs))
    rows_raw = M.read_ledger(a.ledger)
    rows = M.latest_by_attempt(rows_raw)
    stats = M.condition_stats(rows)
    cond_ids = [c["id"] for c in manifest["conditions"]]
    cond_meta = {c["id"]: c for c in manifest["conditions"]}

    table = {}
    for cid in cond_ids:
        s = stats.get(cid, {"valid": 0, "attempted": 0, "median": None, "range": None, "source_ids": []})
        extra = per_condition_extra(cond_rows(rows, cid))
        table[cid] = {**{k: s.get(k) for k in ("valid", "attempted", "missing", "median", "range", "source_ids", "attempted_ids")},
                      "rate_mbit": cond_meta[cid].get("rate_mbit"), "added_rtt_ms": cond_meta[cid].get("added_rtt_ms", 0),
                      "backend_sampling": cond_meta[cid].get("backend_sampling"), **extra}

    # calibration evidence table (all calibration rows, latest per attempt)
    cal_rows = [r for r in rows if r.get("attempt_kind") == "calibration"]
    calibrations = []
    for r in cal_rows:
        cal = r.get("calibration") or {}
        ping = cal.get("ping") or {}
        calibrations.append({
            "calibration_id": r.get("attempt_id"), "condition_label": r.get("condition_label"),
            "status": r.get("status"), "configured_rate_mbit": r.get("configured_rate_mbit"),
            "added_rtt_ms": (r.get("network_profile") or {}).get("added_rtt_ms"),
            "achieved_lab01_to_lab02_mbps": cal.get("lab01_to_lab02_mbps"),
            "achieved_lab02_to_lab01_mbps": cal.get("lab02_to_lab01_mbps"),
            "retransmits_lab01_to_lab02": cal.get("lab01_to_lab02_retransmits"),
            "retransmits_lab02_to_lab01": cal.get("lab02_to_lab01_retransmits"),
            "ping_rtt_avg_ms": ping.get("rtt_avg_ms"), "ping_packet_loss_pct": ping.get("packet_loss_pct"),
            "ping_reverse_rtt_avg_ms": (cal.get("ping_reverse") or {}).get("rtt_avg_ms"),
            "qdisc_verification": _sanitize_deep(r.get("qdisc_verification")),
            "error": r.get("error")})

    # retention analysis
    retention = {}; lowest = {}
    for pfx, _ in MODES:
        opening = table[f"{pfx}-UNR-OPEN"]["median"]
        rmap = {}
        for rate in RATES:
            med = table[f"{pfx}-{rate}"]["median"]
            rmap[rate] = (100.0 * med / opening) if (_fin(med) and _fin(opening) and opening) else None
        retention[pfx] = {
            "denominator_condition": f"{pfx}-UNR-OPEN", "denominator_median": opening,
            "denominator_source_ids": table[f"{pfx}-UNR-OPEN"]["source_ids"],
            "by_rate_mbit": {str(k): v for k, v in rmap.items()},
            "latency_1000_plus5ms_retention_pct": (
                100.0 * table[f"{pfx}-1000-D5"]["median"] / opening
                if _fin(table[f"{pfx}-1000-D5"]["median"]) and _fin(opening) and opening else None),
            "closing_drift_pct_vs_opening": (
                100.0 * table[f"{pfx}-UNR-CLOSE"]["median"] / opening
                if _fin(table[f"{pfx}-UNR-CLOSE"]["median"]) and _fin(opening) and opening else None)}
        lowest[pfx] = {"ge90": lowest_retaining(rmap, 90.0), "ge95": lowest_retaining(rmap, 95.0)}

    # matched comparisons + claims (Frozen manifest comparisons)
    claims = M.build_claims(rows_raw, manifest=manifest)
    comparisons = {}
    for c in manifest["comparisons"]:
        ev = M.evaluate_calibration(rows_raw, manifest, [c["numerator"], c["denominator"]], stats=stats)
        claim = M.matched_claim(c["id"], c["label"], stats[c["numerator"]], stats[c["denominator"]], calibration=ev)
        comparisons[c["id"]] = claim
        claims.append(claim)
    # threshold claims (derived selections among tested rates; no interpolation)
    for pfx, _ in MODES:
        for thr, key in ((90.0, "ge90"), (95.0, "ge95")):
            sel = lowest[pfx][key]
            cid_hit = f"{pfx}-{sel['rate_mbit']}" if sel["rate_mbit"] is not None else None
            src = (table[cid_hit]["source_ids"] + table[f"{pfx}-UNR-OPEN"]["source_ids"]) if cid_hit else table[f"{pfx}-UNR-OPEN"]["source_ids"]
            ev = M.evaluate_calibration(rows_raw, manifest, [cid_hit, f"{pfx}-UNR-OPEN"], stats=stats) if cid_hit else {"eligible": False, "reasons": [sel.get("reason", "no tested rate meets threshold")]}
            claims.append({
                "claim_id": f"THR-{pfx}-{int(thr)}", "classification": "DERIVED",
                "claim": (f"Lowest tested rate retaining >= {thr:.0f}% for {pfx}: {sel['rate_mbit']} Mbit/s "
                          f"(retention {sel['retention_pct']:.2f}%, denominator {pfx}-UNR-OPEN)"
                          if sel["rate_mbit"] is not None else
                          f"No tested rate retained >= {thr:.0f}% for {pfx}"),
                "formula": "retention = 100 * median(profile) / median(same-mode unrestricted opening); lowest tested rate with retention >= threshold (no interpolation)",
                "source_ids": src, "approved_for_narration": bool(ev.get("eligible")),
                "limitations": "; ".join(ev.get("reasons") or []), "calibration": ev})

    diag = {pfx: diagnostic_traffic(rows, pfx) for pfx, _ in MODES}
    d_rx, b_rx = diag["DEF"].get("lab01_rx_bytes_per_decode_interval"), diag["BE"].get("lab01_rx_bytes_per_decode_interval")
    if _fin(d_rx) and _fin(b_rx) and b_rx:
        diag["BE"]["reduction_factor_rx_per_interval_vs_default"] = d_rx / b_rx
        diag["DEF"]["reduction_factor_rx_per_interval_vs_default"] = 1.0

    # median-selected representative 100 Mbps attempts (closest to median decode)
    representative = {}
    for cid in ("DEF-100", "BE-100"):
        rs = [r for r in cond_rows(rows, cid) if _fin(r.get("decode_tok_s"))]
        med = table[cid]["median"]
        if rs and _fin(med):
            best = min(rs, key=lambda r: abs(r["decode_tok_s"] - med))
            representative[cid] = {"attempt_id": best.get("attempt_id"), "decode_tok_s": best.get("decode_tok_s"),
                                   "condition_median": med, "selection_rule": "attempt whose decode_tok_s is closest to the condition median (median-selected, not best take)"}
        else:
            representative[cid] = {"attempt_id": None, "selection_rule": "no valid samples; representative unavailable"}

    summary = {"schema_version": 1, "campaign_id": manifest["campaign_id"],
               "attempts_total": len(rows), "attempts_raw_rows": len(rows_raw),
               "conditions": table, "calibrations": calibrations,
               "retention": retention, "lowest_retaining": lowest,
               "diagnostic_traffic": diag, "representative_100mbps": representative,
               "comparisons": comparisons,
               "limitations_global": [
                   "SSE content-event gaps are not proven per-token gaps (no chunk boundaries/token IDs guaranteed)",
                   "prompt_processing_s in-stream is explicit missing by design; server timings.prompt_ms reported separately",
                   "host per-VM physical storage attribution unsupported; guest disk counters only",
                   "small-n medians (target n=3/cell); ratios carry no CI",
                   "rates are symmetric guest-egress netem shaping on one isolated virtual bridge, not physical Ethernet/NIC behaviour"]}

    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    (out / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    (out / "chart-data.json").write_text(json.dumps({"conditions": table, "retention": retention}, indent=1, sort_keys=True) + "\n")
    buf = io.StringIO(); w = csv.writer(buf, lineterminator="\n")
    w.writerow(["condition", "mode", "rate_mbit", "added_rtt_ms", "valid", "attempted", "median_decode_tok_s",
                "min_decode_tok_s", "max_decode_tok_s", "retention_pct_vs_same_mode_opening",
                "first_visible_s_median", "completion_s_median", "wall_s_median",
                "prompt_processing_s_server_median", "max_visible_gap_s_median",
                "lab01_tx_bytes_median", "lab01_rx_bytes_median"])
    for cid in cond_ids:
        t = table[cid]; pfx = cid.split("-")[0]
        ret = retention[pfx]["by_rate_mbit"].get(str(t["rate_mbit"])) if t["rate_mbit"] else None
        if cid.endswith("1000-D5"): ret = retention[pfx]["latency_1000_plus5ms_retention_pct"]
        if cid.endswith("UNR-CLOSE"): ret = retention[pfx]["closing_drift_pct_vs_opening"]
        rng = t.get("range") or [None, None]
        w.writerow([cid, pfx, "" if t["rate_mbit"] is None else t["rate_mbit"], t["added_rtt_ms"],
                    t["valid"], t["attempted"], "" if t["median"] is None else f"{t['median']:.6f}",
                    "" if rng[0] is None else f"{rng[0]:.6f}", "" if rng[1] is None else f"{rng[1]:.6f}",
                    "" if ret is None else f"{ret:.3f}",
                    "" if t["first_visible_s_median"] is None else f"{t['first_visible_s_median']:.4f}",
                    "" if t["completion_s_median"] is None else f"{t['completion_s_median']:.4f}",
                    "" if t["wall_s_median"] is None else f"{t['wall_s_median']:.4f}",
                    "" if t["prompt_processing_s_server_median"] is None else f"{t['prompt_processing_s_server_median']:.4f}",
                    "" if t["max_visible_gap_s_median"] is None else f"{t['max_visible_gap_s_median']:.4f}",
                    "" if t["lab01_tx_bytes_median"] is None else int(t["lab01_tx_bytes_median"]),
                    "" if t["lab01_rx_bytes_median"] is None else int(t["lab01_rx_bytes_median"])])
    (out / "results.csv").write_text(buf.getvalue())
    (out / "claim-ledger.json").write_text(json.dumps({"schema_version": 1, "claims": claims}, indent=1, sort_keys=True) + "\n")
    (out / "claims.txt").write_text("\n".join(str(c.get("claim", "")) for c in claims) + "\n")

    xs = ["UNR-OPEN", "1000", "500", "250", "100", "50", "25", "10", "1000+5ms", "UNR-CLOSE"]
    def series_for(pfx, keyfn):
        vals = []
        for x in xs:
            cid = f"{pfx}-UNR-OPEN" if x == "UNR-OPEN" else f"{pfx}-UNR-CLOSE" if x == "UNR-CLOSE" else f"{pfx}-1000-D5" if x == "1000+5ms" else f"{pfx}-{x}"
            vals.append(keyfn(table[cid]))
        return vals
    (out / "graph-decode-curves.svg").write_text(line_chart(
        "Median decode tok/s by shaped rate (opening/closing unrestricted bracket)",
        xs, [(p, series_for(p, lambda t: t["median"])) for p, _ in MODES], "tok/s"))
    (out / "graph-retention.svg").write_text(_retention_chart(xs, retention, table))
    (out / "graph-response.svg").write_text(line_chart(
        "Median time to visible content / completion (s)",
        xs, [("DEF first_visible", series_for("DEF", lambda t: t["first_visible_s_median"])),
             ("BE first_visible", series_for("BE", lambda t: t["first_visible_s_median"])),
             ("DEF completion", series_for("DEF", lambda t: t["completion_s_median"])),
             ("BE completion", series_for("BE", lambda t: t["completion_s_median"]))], "s"))
    (out / "graph-traffic.svg").write_text(line_chart(
        "Median lab01 data-NIC bytes per 64-token request",
        xs, [("DEF lab01_rx (return)", series_for("DEF", lambda t: t["lab01_rx_bytes_median"])),
             ("BE lab01_rx (return)", series_for("BE", lambda t: t["lab01_rx_bytes_median"])),
             ("DEF lab01_tx (forward)", series_for("DEF", lambda t: t["lab01_tx_bytes_median"]))], "bytes"))
    (out / "sanitized-ledger.jsonl").write_text(
        "".join(json.dumps(sanitize_row(r), sort_keys=True) + "\n" for r in rows_raw))
    cot = M.build_cot_index(rows, claims, pilot_runs=[{"run_id": manifest["campaign_id"],
                "attempt_ids": [representative["DEF-100"]["attempt_id"], representative["BE-100"]["attempt_id"]],
                "protected_intervals": "from before Enter through completion; priming/server load logged separately and excluded from waits"}])
    cot["representative_100mbps"] = representative
    cot["pickup_list"] = [
        "Median-selected DEF-100 attempt %s: capture a fresh matched 100 Mbps default-sampling run uninterrupted from before Enter through completion (not a reenactment of a past run)." % representative["DEF-100"]["attempt_id"],
        "Median-selected BE-100 attempt %s: capture the matched backend-sampling 100 Mbps run the same way." % representative["BE-100"]["attempt_id"],
        "Capture unrestricted-opening and 10 Mbps runs for both modes if footage is reshot; keep all waits intact and reconcile against the ledger timecodes.",
        "No footage was recorded during the timed campaign; do not label reconstructions as measurements."]
    cot["reproduction"] = "python3 tools/issue358-bandwidth/analyze358.py --ledger <attempt-ledger.jsonl> --out <outdir>"
    (out / "cot-index.json").write_text(json.dumps(cot, indent=1, sort_keys=True) + "\n")
    lines = ["# Citizens of Tech evidence index (#358, generated)", "",
             "No footage recorded; pickup list (precise instructions):"] + [f"- {x}" for x in cot["pickup_list"]]
    lines += ["", f"Worksheet: {cot['worksheet']}", "", f"Reproduction: {cot['reproduction']}", "",
              "Representative median-selected 100 Mbps attempts: " + json.dumps(representative)]
    (out / "cot-index.md").write_text("\n".join(lines) + "\n")
    print(f"attempts={len(rows)} conditions={len(table)} claims={len(claims)} -> {out}")
    return 0


def _retention_chart(xs, retention, table):
    def vals(pfx):
        out = []
        for x in xs:
            if x == "UNR-OPEN": out.append(100.0)
            elif x == "UNR-CLOSE": out.append(retention[pfx]["closing_drift_pct_vs_opening"])
            elif x == "1000+5ms": out.append(retention[pfx]["latency_1000_plus5ms_retention_pct"])
            else: out.append(retention[pfx]["by_rate_mbit"].get(x))
        return out
    return line_chart("Decode retention vs same-mode unrestricted opening (%)",
                      xs, [(p, vals(p)) for p, _ in MODES], "%",
                      h_lines=[(90.0, "90%"), (95.0, "95%")])


if __name__ == "__main__":
    raise SystemExit(main())
