#!/usr/bin/env python3
"""Reusable InferSwarm #357 experimental measurement library (stdlib only).

Semantics frozen by tests/test_issue357_measurement_harness.py:
- Decode rate uses upstream semantics: predicted_ms spans (N-1) steps.
- Missing is null+reason, never zero. Warmups/diagnostics/failed attempts
  never pool into timed per-condition statistics. Singleton conditions have
  null median/range (F07) and are not narration-eligible.
- Monotonic intervals are single-clock only; UTC is chronology only.
- All latencies in streaming_measurements are relative to prompt_start
  (the first element of prompt_done), so load/priming stays separate.
"""
import json, re, statistics
from pathlib import Path

SCHEMA_VERSION = 1
VALID_STATUSES = {"valid", "completed", "complete", "ok", "success"}


def missing(reason):
    return {"value": None, "missing_reason": reason}


# ---------- decode timing (F01) ----------
def decode_rate(timings):
    """Corrected/cross-check/legacy decode rates for llama.cpp timings."""
    t = timings or {}
    n, ms, pps = t.get("predicted_n"), t.get("predicted_ms"), t.get("predicted_per_second")
    out = {"corrected": None, "crosscheck": None, "legacy_defective": None, "upstream": pps}
    if not isinstance(n, (int, float)) or isinstance(n, bool) or n <= 1 or not ms or ms <= 0:
        out["reason"] = "decode undefined for N<=1 or missing/invalid predicted_ms (upstream steps=N-1)"
        return out
    out["corrected"] = (n - 1) / (ms / 1000.0)
    out["crosscheck"] = out["corrected"]
    out["legacy_defective"] = n / (ms / 1000.0)  # historical defect, labeled
    if pps is not None:
        out["crosscheck_abs_err"] = abs(out["crosscheck"] - pps)
    return out


def fit_decode_slope(diag):
    """B(N)=B1+(N-1)D from 1-token and 64-token interface totals (F06)."""
    def fit(pair):
        b1, b64 = pair["one_token"], pair["sixtyfour_token"]
        d = int(b64["max_tokens"]) - int(b1["max_tokens"])  # intervals between them (63)
        tx = (b64["lab01_tx_bytes"] - b1["lab01_tx_bytes"]) / d
        rx = (b64["lab01_rx_bytes"] - b1["lab01_rx_bytes"]) / d
        return {"tx_per_interval": tx, "rx_per_interval": rx,
                "B1": {"tx": b1["lab01_tx_bytes"], "rx": b1["lab01_rx_bytes"]},
                "B64": {"tx": b64["lab01_tx_bytes"], "rx": b64["lab01_rx_bytes"]},
                "intervals": d,
                "zero_token_extrapolation": {
                    "tx": b1["lab01_tx_bytes"] - tx, "rx": b1["lab01_rx_bytes"] - rx,
                    "labeled_not_measured": True,
                    "note": "algebraic extrapolation only; NOT measured prefill traffic"}}
    res = {"default": fit(diag["default_cpu_sampled"]),
           "backend_sampled": fit(diag["backend_sampled"])}
    res["reduction_factor"] = res["default"]["rx_per_interval"] / res["backend_sampled"]["rx_per_interval"]
    return res


# ---------- campaign manifest ----------
def validate_manifest(m):
    errs = []
    if not isinstance(m, dict): return ["manifest not an object"]
    if m.get("schema_version") != SCHEMA_VERSION: errs.append("schema_version must be 1")
    if not m.get("campaign_id"): errs.append("campaign_id missing")
    w = m.get("workload") or {}
    for k in ("prompt", "prompt_sha256", "prompt_token_ids", "max_tokens", "sampling"):
        if k not in w: errs.append(f"workload.{k} missing")
    if not (m.get("model") or {}).get("sha256"): errs.append("model.sha256 missing")
    if not (m.get("build") or {}).get("llama_cpp_commit"): errs.append("build.llama_cpp_commit missing")
    conds = m.get("conditions") or []
    ids = [c.get("id") for c in conds]
    if len(ids) != len(set(ids)): errs.append("duplicate condition ids")
    if not conds: errs.append("conditions missing")
    for c in m.get("comparisons") or []:
        for side in ("numerator", "denominator"):
            if c.get(side) not in ids: errs.append(f"comparison {c.get('id')} {side}={c.get(side)} not a condition")
        if not c.get("formula"): errs.append(f"comparison {c.get('id')} formula missing")
    if not m.get("comparisons"): errs.append("comparisons missing (preregistered)")
    for k in ("repetitions_per_cell", "order", "stop_rules", "exclusions", "cache_definitions", "primary_metrics"):
        if k not in m: errs.append(f"{k} missing")
    return errs


# ---------- append-only ledger ----------
class AppendOnlyLedger:
    def __init__(self, path):
        self.path = Path(path); self._ids = set()
        if self.path.exists(): self._ids = {r["attempt_id"] for r in read_ledger(self.path)}

    def reserve_attempt(self, attempt_id):
        if attempt_id in self._ids: raise ValueError(f"duplicate attempt_id {attempt_id}")
        self._ids.add(attempt_id)
        return {"attempt_id": attempt_id}

    def append(self, row):
        line = json.dumps(row, sort_keys=True) + "\n"
        with open(self.path, "a") as f:
            f.write(line); f.flush()
            import os; os.fsync(f.fileno())
        return row


def read_ledger(path):
    """Rows may repeat an attempt_id as lifecycle updates (started -> final);
    the LAST row per attempt_id is authoritative (see latest_by_attempt).
    Torn/invalid lines are still rejected."""
    rows = []
    for ln, line in enumerate(Path(path).read_text().splitlines(), 1):
        if not line.strip(): continue
        try: rows.append(json.loads(line))
        except Exception as e: raise ValueError(f"torn/invalid ledger line {ln}: {e}") from e
    return rows


def latest_by_attempt(rows):
    seen = {}
    order = []
    for r in rows:
        aid = r.get("attempt_id")
        if aid is None:
            order.append(r); continue
        if aid not in seen: order.append(aid)
        seen[aid] = r
    return [seen[x] if isinstance(x, str) else x for x in order]


# ---------- timing ----------
def interval(t_start, t_end, clock, other_clock=None):
    if other_clock is not None and other_clock != clock:
        raise ValueError("cross-machine clock subtraction forbidden")
    if t_end < t_start: raise ValueError("negative interval on monotonic clock")
    return {"elapsed_s": t_end - t_start, "clock": clock}


def streaming_measurements(events, prompt_done):
    """events: [(monotonic_t, content_delta)]. prompt_done=(prompt_start, prompt_end).
    Latencies measured from prompt_start; first_visible = first nonempty delta."""
    start, pend = prompt_done
    times = [t for t, _ in events]
    token_times = [t for t, c in events if c]
    gaps = [round(b - a, 6) for a, b in zip(token_times, token_times[1:])]
    return {
        "clock": "collector.monotonic",
        "prompt_processing_s": round(pend - start, 6),
        "first_event_s": round(times[0] - start, 6) if times else None,
        "first_visible_s": round(token_times[0] - start, 6) if token_times else None,
        "first_visible": round(token_times[0] - start, 6) if token_times else missing("no nonempty content delta in stream"),
        "completion_s": round(times[-1] - start, 6) if times else None,
        "token_event_times": token_times,
        "inter_token_gaps_s": gaps,
        "n_token_events": len(token_times)}


# ---------- telemetry parsers ----------
def parse_proc_stat(line):
    """Fields after comm (field2, may contain spaces/parens): rest[0]=field3 state,
    field10 minflt=rest[7], field12 majflt=rest[9], field14 utime=rest[11], field15 stime=rest[12]."""
    rest = line.rsplit(")", 1)[1].split()
    def I(i): return int(rest[i])
    return {"state": rest[0], "minflt": I(7), "majflt": I(9), "utime_ticks": I(11), "stime_ticks": I(12)}


def parse_proc_status(text, smaps_rollup=None):
    out = {"rss_bytes": None, "hwm_bytes": None, "pss_bytes": None, "missing": []}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[0] == "VmRSS:": out["rss_bytes"] = int(parts[1]) * 1024
        if len(parts) >= 2 and parts[0] == "VmHWM:": out["hwm_bytes"] = int(parts[1]) * 1024
    if smaps_rollup:
        for line in smaps_rollup.splitlines():
            if line.startswith("Pss:"): out["pss_bytes"] = int(line.split()[1]) * 1024
    if out["pss_bytes"] is None: out["missing"].append("pss: no smaps rollup Pss line")
    if out["rss_bytes"] is None: out["missing"].append("rss: VmRSS absent")
    return out


def parse_pressure(text):
    out = {}
    for line in (text or "").splitlines():
        parts = line.split()
        if len(parts) < 2: continue
        kv = {}
        for p in parts[1:]:
            if "=" in p:
                k, v = p.split("=", 1); kv[k] = float(v)
        if kv:
            out[parts[0]] = kv
            if "total" in kv: out[f"{parts[0]}_total_us"] = kv["total"]
    return out


def parse_swap_used_mb(text):
    m = re.search(r"swap_used_mb=(\d+)", text or "")
    return int(m.group(1)) if m else None


def counter_delta(before, after):
    if before is None or after is None:
        return {"delta": None, "reason": "missing counter value (before or after absent)"}
    if after < before:
        return {"delta": None, "reason": "counter reset/decrease detected; delta not computed"}
    return {"delta": after - before, "reason": None}


def parse_diskstats(line, device=None):
    p = line.split()
    if device and (len(p) < 3 or p[2] != device): return None
    return {"device": p[2], "reads_completed": int(p[3]), "sectors_read": int(p[5]),
            "read_bytes": int(p[5]) * 512, "writes_completed": int(p[7]), "sectors_written": int(p[9]),
            "written_bytes": int(p[9]) * 512,
            # io_ticks is field 13 overall (index 12); keep raw for latency derivation by caller
            "io_ticks_ms": int(p[12]) if len(p) > 12 else None}


def classify_cache(ev):
    ev = ev or {}
    if ev.get("guest_cold_verified") and ev.get("host_cache_verified_cold"): return "cold_verified"
    if ev.get("guest_cold_verified"): return "guest_cold_host_unverified"
    if ev.get("process_restarted") and ev.get("warm_state_verified"): return "warm_reuse"
    if ev.get("process_restarted"): return "process_restart_host_unverified"
    if ev.get("warm_state_verified"): return "warm_reuse"
    return "unknown"


def output_checks(content, expected_answer=None, reference_content=None, token_ids=None,
                  reference_token_ids=None, instruction=None):
    c = content or ""
    exact = None if reference_content is None else (c == reference_content)
    present = None if expected_answer is None else (expected_answer in c)
    if token_ids is None or reference_token_ids is None:
        tok, tok_reason = None, "reason: token IDs unavailable on one or both sides; agreement unverified"
    else:
        tok, tok_reason = (list(token_ids) == list(reference_token_ids)), None
    if expected_answer is None: adh = None
    elif c == expected_answer: adh = "adherent"
    elif c.strip() == expected_answer: adh = "partial"  # answer only, but stray whitespace/content framing
    elif present: adh = "partial"
    else: adh = "not_adherent"
    return {"exact_text_match": exact, "expected_answer_present": present,
            "token_agreement": tok, "token_agreement_detail": tok_reason,
            "instruction_adherence": adh, "instruction": instruction,
            "content_sha256": __import__("hashlib").sha256(c.encode()).hexdigest()}


# ---------- deterministic analysis ----------
def _cond_of(row, cond_key):
    v = row.get(cond_key) if cond_key else None
    return v or row.get("condition_label") or row.get("profile") or row.get("condition_id") or row.get("condition") or "unknown"


def condition_stats(rows, value_key="decode_tok_s", kind_key="attempt_kind", cond_key="condition_label"):
    rows = latest_by_attempt(rows)  # started/final lifecycle rows collapse to the final row
    groups = {}
    for r in rows: groups.setdefault(str(_cond_of(r, cond_key)), []).append(r)
    out = {}
    for cond, rs in groups.items():
        eligible = [r for r in rs if r.get(kind_key) == "sample" and str(r.get("status", "")).lower() in VALID_STATUSES]
        vals = [r.get(value_key) for r in eligible if isinstance(r.get(value_key), (int, float)) and not isinstance(r.get(value_key), bool)]
        s = {"condition": cond, "attempted": len(rs), "valid": len(vals),
             "missing": len(eligible) - len(vals), "values": vals,
             "source_ids": [r["attempt_id"] for r in eligible if isinstance(r.get(value_key), (int, float))],
             "attempted_ids": [r.get("attempt_id") for r in rs]}
        if len(vals) >= 2:
            s["median"] = statistics.median(vals); s["range"] = [min(vals), max(vals)]
            s["median_null_reason"] = None; s["range_null_reason"] = None
        elif len(vals) == 1:
            s["median"] = None; s["range"] = None
            s["median_null_reason"] = "singleton (n=1): median/range withheld per F07; point value in values[]"
            s["range_null_reason"] = s["median_null_reason"]
            s["point_estimate"] = vals[0]
        else:
            s["median"] = None; s["range"] = None; s["point_estimate"] = None
            s["median_null_reason"] = "no valid samples"; s["range_null_reason"] = "no valid samples"
        out[cond] = s
    return out


def narration_eligible(stat):
    return stat.get("valid", 0) >= 2 and stat.get("median") is not None


def retention_percent(numerator_median, denominator_median):
    if numerator_median is None or denominator_median in (None, 0):
        raise ValueError("retention requires non-null nonzero denominator median")
    return 100.0 * numerator_median / denominator_median


def build_claims(rows, cond_key="condition_label", value_key="decode_tok_s", metric="decode rate", units="tok/s"):
    stats = condition_stats(rows, cond_key=cond_key, value_key=value_key)
    claims = []
    for cond in sorted(stats):
        s = stats[cond]
        if s["median"] is not None:
            text = f"{cond} median {metric} is {s['median']:.4f} {units} (range {s['range'][0]:.4f}--{s['range'][1]:.4f}, n={s['valid']})."
        elif s.get("point_estimate") is not None:
            text = f"{cond} singleton {metric} point estimate {s['point_estimate']:.4f} {units} (n=1, exploratory, not narration-approved)."
        else:
            text = f"{cond} has no valid {metric} samples (attempted={s['attempted']})."
        claims.append({"claim_id": f"C-{cond}", "condition": cond, "metric": metric, "units": units,
                       "classification": "DERIVED", "claim": text, "median": s["median"],
                       "median_null_reason": s["median_null_reason"], "range": s["range"],
                       "range_null_reason": s["range_null_reason"],
                       "point_estimate": s.get("point_estimate"), "valid": s["valid"],
                       "attempted": s["attempted"], "missing": s["missing"],
                       "source_ids": s["source_ids"], "attempted_ids": s["attempted_ids"],
                       "formula": f"median of {value_key} over valid sample attempts in condition",
                       "exclusions": "warmups, diagnostics, failed and non-sample attempts excluded; retained in attempted counts",
                       "approved_for_narration": narration_eligible(s),
                       "limitations": s["median_null_reason"] or "small-n screen; same-host limitation applies"})
    return claims


def matched_claim(claim_id, label, num_stat, den_stat, metric="decode rate", units="tok/s"):
    if num_stat["median"] is None or den_stat["median"] is None:
        return {"claim_id": claim_id, "claim": f"{label}: unavailable (null median on one side)",
                "approved_for_narration": False, "median_null_reason": "null median on numerator or denominator"}
    pct = 100.0 * (num_stat["median"] - den_stat["median"]) / den_stat["median"]
    return {"claim_id": claim_id, "metric": metric, "units": units, "classification": "DERIVED",
            "claim": f"{label}: {num_stat['median']:.4f} vs {den_stat['median']:.4f} {units} ({pct:+.3f}%).",
            "point_estimates": {"numerator_median": num_stat["median"], "denominator_median": den_stat["median"],
                                "pct_change": pct, "retention_pct": retention_percent(num_stat["median"], den_stat["median"])},
            "source_ids": num_stat["source_ids"] + den_stat["source_ids"],
            "valid": num_stat["valid"] + den_stat["valid"], "median": None,
            "median_null_reason": "derived comparison is a point estimate, not an observed distribution",
            "range": None, "range_null_reason": "derived comparison has no observed range",
            "approved_for_narration": True,
            "formula": "pct = 100*(median_num-median_den)/median_den; retention = 100*median_num/median_den"}


# ---------- charts (deterministic SVG) ----------
def make_svg_bar_chart(stats, metric="decode_tok_s", title="chart"):
    conds = sorted(stats)
    vals = [(c, stats[c]["median"]) for c in conds if stats[c].get("median") is not None]
    W, H, pad = 720, 360, 60
    mx = max([v for _, v in vals], default=1.0) or 1.0
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
             f"<title>{title}</title>", f'<text x="{pad}" y="24" font-size="16">{title} ({metric})</text>']
    bw = (W - 2 * pad) / max(len(vals), 1)
    for i, (c, v) in enumerate(vals):
        h = (H - 2 * pad) * v / mx
        x = pad + i * bw
        parts.append(f'<rect x="{x:.1f}" y="{H-pad-h:.1f}" width="{bw*0.6:.1f}" height="{h:.1f}" fill="#3366cc"/>')
        parts.append(f'<text x="{x:.1f}" y="{H-pad+16}" font-size="11">{c} {v:.4f}</text>')
        r = stats[c].get("range")
        if r: parts.append(f'<text x="{x:.1f}" y="{H-pad-h-6}" font-size="10">[{r[0]:.4f},{r[1]:.4f}]</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def chart_csv(stats, metric="decode_tok_s"):
    lines = ["condition,valid,attempted,median,min,max"]
    for c in sorted(stats):
        s = stats[c]
        med = "" if s["median"] is None else f"{s['median']:.10g}"
        lo = "" if not s["range"] else f"{s['range'][0]:.10g}"
        hi = "" if not s["range"] else f"{s['range'][1]:.10g}"
        lines.append(f"{c},{s['valid']},{s['attempted']},{med},{lo},{hi}")
    return "\n".join(lines) + "\n"


# ---------- sanitizer + Citizens of Tech ----------
SECRET_PATTERNS = [r"\b\d{1,3}(?:\.\d{1,3}){3}\b", r"/home/(?:hermes|zutfen)/[^\s\"']*",
                   r"ssh-ed25519\s+\S+", r"(?:key|token|password)\s*=\s*\S+"]


def sanitize_text(text):
    out = text or ""
    for pat in SECRET_PATTERNS: out = re.sub(pat, "[REDACTED]", out)
    return out


def build_cot_index(rows, claims, pilot_runs=None, footage=None):
    runs = pilot_runs or []
    demos = []
    for r in runs:
        demos.append({"run_id": r.get("run_id"), "attempt_ids": r.get("attempt_ids"),
                      "footage_status": "unavailable_pickup_listed" if not footage else footage.get(r.get("run_id"), {}).get("status", "unavailable_pickup_listed"),
                      "protected_intervals": r.get("protected_intervals"),
                      "note": "No fabricated footage; see pickup_list for required captures."})
    return {"schema_version": 1, "claims": claims, "demonstrations": demos,
            "pickup_list": ["Capture single-VM reference run uninterrupted from before Enter through completion with counters visible.",
                            "Capture split unrestricted and 100 Mbps runs at matched conditions; keep waits intact, log priming separately.",
                            "Capture backend-sampled 100 Mbps run; reconcile visible waits with attempt ledger timecodes."],
            "worksheet": "For each run: record stopwatch time to first visible content and to completion; compare with ledger first_visible_s/completion_s; note condition, run ID and any stall >2s.",
            "reproduction": "python3 tools/issue357-measurement/analyze_pilot.py --ledger <attempt-ledger.jsonl> --out <outdir>"}
