#!/usr/bin/env python3
"""Reusable InferSwarm #357 experimental measurement library (stdlib only).

Semantics frozen by tests/test_issue357_measurement_harness.py:
- Decode rate uses upstream semantics: predicted_ms spans (N-1) steps.
- Missing is null+reason, never zero. Warmups/diagnostics/failed attempts
  never pool into timed per-condition statistics. Singleton conditions have
  null median/range (F07) and are not narration-eligible.
- Monotonic intervals are single-clock only; UTC is chronology only.
- Latencies in streaming_measurements are relative to prompt_start when
  prompt_done is given, else request_start when given, else the first
  event time, so load/priming stays separate when observed.
"""
import csv, io, json, math, re, statistics
from pathlib import Path
from xml.sax.saxutils import escape as xml_escape

SCHEMA_VERSION = 1
VALID_STATUSES = {"valid", "completed", "complete", "ok", "success"}


def missing(reason):
    return {"value": None, "missing_reason": reason}


# ---------- decode timing (F01) ----------
def _finite_num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def is_valid_achieved_rate(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


def decode_rate(timings):
    """Corrected/cross-check/legacy decode rates for llama.cpp timings."""
    t = timings or {}
    n, ms, pps = t.get("predicted_n"), t.get("predicted_ms"), t.get("predicted_per_second")
    out = {"corrected": None, "crosscheck": None, "legacy_defective": None,
           "upstream": pps if _finite_num(pps) else None}
    if not _finite_num(n) or int(n) != n or n <= 1 or not _finite_num(ms) or ms <= 0:
        out["reason"] = "decode undefined for N<=1 or missing/invalid/non-finite predicted_ms (upstream steps=N-1)"
        return out
    n = int(n)
    out["corrected"] = (n - 1) / (ms / 1000.0)
    out["crosscheck"] = out["corrected"]
    out["legacy_defective"] = n / (ms / 1000.0)  # historical defect, labeled
    if _finite_num(pps):
        out["crosscheck_abs_err"] = abs(out["crosscheck"] - pps)
    else:
        out["crosscheck_abs_err"] = None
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
    if type(m.get("schema_version")) is not int or m.get("schema_version") != SCHEMA_VERSION:
        errs.append("schema_version must be int 1")
    if not m.get("campaign_id"): errs.append("campaign_id missing")
    w = m.get("workload") or {}
    if not isinstance(w, dict): errs.append("workload not an object"); w = {}
    for k in ("prompt", "prompt_sha256", "prompt_token_ids", "max_tokens", "sampling"):
        if k not in w: errs.append(f"workload.{k} missing")
    import hashlib
    if not isinstance(w.get("prompt"), str):
        errs.append("workload.prompt must be a string")
    if w.get("prompt"):
        if w.get("prompt_sha256") != hashlib.sha256(w["prompt"].encode()).hexdigest():
            errs.append("workload.prompt_sha256 does not match prompt bytes")
    else:
        errs.append("workload.prompt empty/missing")
    pt = w.get("prompt_token_ids")
    if isinstance(pt, list):
        if not pt: errs.append("prompt_token_ids empty list")
        if not all(type(x) is int for x in pt): errs.append("prompt_token_ids must be ints")
    elif isinstance(pt, dict):
        if pt.get("value") is not None and not (isinstance(pt.get("value"), list) and all(type(x) is int for x in pt["value"])):
            errs.append("prompt_token_ids marker value must be int list or null")
        if pt.get("value") is None and not pt.get("missing_reason"):
            errs.append("prompt_token_ids missing-marker requires missing_reason")
    elif pt is not None:
        errs.append("prompt_token_ids must be int list or explicit missing-marker")
    if type(w.get("max_tokens")) is not int or (w.get("max_tokens") or 0) < 1:
        errs.append("workload.max_tokens must be positive int")
    model = m.get("model") if isinstance(m.get("model"), dict) else {}
    if not isinstance(m.get("model"), dict): errs.append("model must be an object")
    if not re.fullmatch(r"[0-9a-f]{64}", str(model.get("sha256", ""))):
        errs.append("model.sha256 must be 64-hex")
    if not (m.get("build") or {}).get("llama_cpp_commit"): errs.append("build.llama_cpp_commit missing")
    conds = m.get("conditions") or []
    if not all(isinstance(c, dict) for c in conds): errs.append("conditions must be objects")
    ids = [c.get("id") for c in conds if isinstance(c, dict)]
    if len(ids) != len(set(ids)): errs.append("duplicate condition ids")
    if not conds: errs.append("conditions missing")
    for c in conds:
        if not isinstance(c, dict): continue
        if "rate_mbit" in c:
            rv = c["rate_mbit"]
            if rv is not None and not (_finite_num(rv) and rv > 0):
                errs.append(f"condition {c.get('id')} rate_mbit must be positive finite number or null")
        if "placement" in c:
            if not (isinstance(c["placement"], str) and c["placement"]):
                errs.append(f"condition {c.get('id')} placement must be a nonempty string")
    comp_ids = []
    for c in m.get("comparisons") or []:
        if not isinstance(c, dict): errs.append("comparison not an object"); continue
        comp_ids.append(c.get("id"))
        for side in ("numerator", "denominator"):
            if c.get(side) not in ids: errs.append(f"comparison {c.get('id')} {side}={c.get(side)} not a condition")
        if c.get("numerator") == c.get("denominator") and c.get("numerator") is not None:
            errs.append(f"comparison {c.get('id')} numerator == denominator")
        if not c.get("formula"): errs.append(f"comparison {c.get('id')} formula missing")
    if len(comp_ids) != len(set(comp_ids)): errs.append("duplicate comparison ids")
    if not m.get("comparisons"): errs.append("comparisons missing (preregistered)")
    reps = m.get("repetitions_per_cell")
    if type(reps) is not int or reps < 1: errs.append("repetitions_per_cell must be positive int")
    for k in ("order", "stop_rules", "exclusions", "cache_definitions", "primary_metrics"):
        if k not in m: errs.append(f"{k} missing")
    return errs


# ---------- append-only ledger ----------
class AppendOnlyLedger:
    def __init__(self, path):
        self.path = Path(path); self._ids = set()
        if self.path.exists(): self._ids = {r["attempt_id"] for r in read_ledger(self.path) if isinstance(r.get("attempt_id"), str)}

    def reserve_attempt(self, attempt_id):
        if not isinstance(attempt_id, str) or not attempt_id:
            raise ValueError("attempt_id must be a nonempty string")
        if self.path.exists():  # refresh: another live instance may have reserved since init
            self._ids |= {r["attempt_id"] for r in read_ledger(self.path) if isinstance(r.get("attempt_id"), str)}
        if attempt_id in self._ids: raise ValueError(f"duplicate attempt_id {attempt_id}")
        self._ids.add(attempt_id)
        # Persist the reservation immediately so it survives process restart.
        self.append({"attempt_id": attempt_id, "status": "reserved", "attempt_kind": "reserved"})
        return {"attempt_id": attempt_id}

    def append(self, row):
        if not isinstance(row, dict): raise ValueError("ledger row must be an object")
        if "attempt_id" in row and not isinstance(row["attempt_id"], str):
            raise ValueError("ledger attempt_id must be a string")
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
        try: obj = json.loads(line)
        except Exception as e: raise ValueError(f"torn/invalid ledger line {ln}: {e}") from e
        if not isinstance(obj, dict): raise ValueError(f"ledger line {ln} is not an object")
        rows.append(obj)
    return rows


def latest_by_attempt(rows):
    seen = {}
    order = []
    for idx, r in enumerate(rows):
        if not isinstance(r, dict):
            raise ValueError("ledger rows must be objects")
        aid = r.get("attempt_id")
        key = ("id", aid) if isinstance(aid, str) else ("row", idx)
        if key not in seen: order.append(key)
        seen[key] = r
    return [seen[k] for k in order]


# ---------- timing ----------
def interval(t_start, t_end, clock, other_clock=None):
    if other_clock is not None and other_clock != clock:
        raise ValueError("cross-machine clock subtraction forbidden")
    if not _finite_num(t_start) or not _finite_num(t_end):
        raise ValueError("interval endpoints must be finite numbers")
    if t_end < t_start: raise ValueError("negative interval on monotonic clock")
    return {"elapsed_s": t_end - t_start, "clock": clock}


def streaming_measurements(events, prompt_done=None, request_start=None):
    """events: [(monotonic_t, content_delta)] in arrival order.
    prompt_done: optional (prompt_start, prompt_end) on the SAME clock.
    Latencies are relative to prompt_start when prompt_done is given, else
    to request_start when request_start is given, else to the first event
    time. prompt_processing_s is explicit missing when prompt end is
    unobserved: the stream alone does not observe prompt end (first-token
    arrival only bounds it; use server timings.prompt_ms for prompt
    processing). Never pass (request_start, request_start) to fabricate
    zero prompt time, and never substitute completion time or first-event
    time for prompt processing time.
    first_visible = first delta with visible (non-whitespace) content."""
    ev = []
    prev = None
    for t, c in events:
        if not _finite_num(t): raise ValueError("event time must be finite")
        if not isinstance(c, str): raise ValueError("event content must be str")
        if prev is not None and t < prev: raise ValueError("events out of monotonic order")
        prev = t; ev.append((t, c or ""))
    if prompt_done is not None:
        start, pend = prompt_done
        if not _finite_num(start) or not _finite_num(pend) or pend < start:
            raise ValueError("prompt_done end before start or non-finite")
        prompt_s = round(pend - start, 6)
    elif request_start is not None:
        if not _finite_num(request_start): raise ValueError("request_start must be finite")
        start = request_start; prompt_s = None
    else:
        start = ev[0][0] if ev else 0.0; prompt_s = None
    if any(t < start for t, _ in ev): raise ValueError("event before request/prompt start")
    times = [t for t, _ in ev]
    token_times = [t for t, c in ev if c]
    visible_times = [t for t, c in ev if c.strip()]
    token_gaps = [round(b - a, 6) for a, b in zip(token_times, token_times[1:])]
    visible_gaps = [round(b - a, 6) for a, b in zip(visible_times, visible_times[1:])]
    return {
        "clock": "collector.monotonic",
        "prompt_processing_s": prompt_s if prompt_s is not None else missing(
            "prompt end not directly observable in stream; use server timings.prompt_ms"),
        "first_event_s": round(times[0] - start, 6) if times else None,
        "first_visible_s": round(visible_times[0] - start, 6) if visible_times else None,
        "first_visible": round(visible_times[0] - start, 6) if visible_times else missing("no visible (non-whitespace) content delta in stream"),
        "completion_s": round(times[-1] - start, 6) if times else None,
        "token_event_times": token_times,
        "visible_event_times": visible_times,
        "inter_token_gaps_s": token_gaps,
        "inter_visible_content_gaps_s": visible_gaps,
        "n_token_events": len(token_times),
        "n_visible_events": len(visible_times),
        "timing_limitations": [
            "token timing: SSE/stream content events may coalesce or split tokens; without token IDs or chunk boundaries these are content-event gaps, not proven per-token gaps",
            "prompt processing is not observable in-stream and prompt end is unobserved; prompt_processing_s is explicit missing in that case and is never substituted with completion time or first-event time (use server timings.prompt_ms)"]}


# ---------- telemetry parsers ----------
def parse_proc_stat(line):
    """Fields after comm (field2, may contain spaces/parens): rest[0]=field3 state,
    field10 minflt=rest[7], field12 majflt=rest[9], field14 utime=rest[11], field15 stime=rest[12]."""
    try:
        rest = line.rsplit(")", 1)[1].split()
    except Exception as e:
        raise ValueError(f"malformed /proc/stat line: {e}") from e
    def I(i):
        try: return int(rest[i])
        except Exception as e: raise ValueError(f"malformed /proc/stat field {i}: {e}") from e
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
    if not _finite_num(before) or not _finite_num(after):
        return {"delta": None, "reason": "non-finite counter value"}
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
    if ev.get("guest_cold_verified") is True and ev.get("host_cache_verified_cold") is True: return "cold_verified"
    if ev.get("guest_cold_verified") is True: return "guest_cold_host_unverified"
    if ev.get("process_restarted") is True and ev.get("warm_state_verified") is True: return "warm_reuse"
    if ev.get("process_restarted") is True: return "process_restart_host_unverified"
    if ev.get("warm_state_verified") is True: return "warm_reuse"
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
    rows = [r for r in latest_by_attempt(rows) if r.get(kind_key) != "reserved"]
    groups = {}
    for r in rows: groups.setdefault(str(_cond_of(r, cond_key)), []).append(r)
    out = {}
    for cond, rs in groups.items():
        eligible = [r for r in rs if r.get(kind_key) == "sample" and str(r.get("status", "")).lower() in VALID_STATUSES]
        contrib = [r for r in eligible if _finite_num(r.get(value_key))]
        vals = [r.get(value_key) for r in contrib]
        s = {"condition": cond, "attempted": len(rs), "valid": len(vals),
             "missing": len(eligible) - len(vals), "values": vals,
             "source_ids": [r["attempt_id"] for r in contrib],
             "attempted_ids": [r.get("attempt_id") for r in rs]}
        if len(vals) >= 2:
            s["median"] = statistics.median(vals)
            s["median_null_reason"] = None
            if min(vals) < max(vals):
                s["range"] = [min(vals), max(vals)]; s["range_null_reason"] = None
            else:
                s["range"] = None
                s["range_null_reason"] = "all replicates identical; degenerate range withheld (F07)"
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
    if not _finite_num(numerator_median) or not _finite_num(denominator_median) or denominator_median == 0:
        raise ValueError("retention requires finite numerator and nonzero finite denominator median")
    return 100.0 * numerator_median / denominator_median


def _fmt_rate(v):
    if isinstance(v, float) and v.is_integer(): return str(int(v))
    return str(v)


def _explicit_network_profile(row):
    np = row.get("network_profile")
    if isinstance(np, dict) and "placement" in np and ("rate_mbit" in np or "configured_rate_mbit" in np):
        rate = np["rate_mbit"] if "rate_mbit" in np else np["configured_rate_mbit"]
        return {"placement": np["placement"], "rate_mbit": rate}
    if "configured_rate_mbit" in row and "placement" in row:
        return {"placement": row["placement"], "rate_mbit": row["configured_rate_mbit"]}
    return None


def evaluate_calibration(rows, manifest, condition_ids):
    collapsed = latest_by_attempt(rows)
    campaign_id = manifest.get("campaign_id") if isinstance(manifest, dict) else None
    conditions = {}
    if isinstance(manifest, dict):
        for c in manifest.get("conditions") or []:
            if isinstance(c, dict) and isinstance(c.get("id"), str) and c["id"] not in conditions:
                conditions[c["id"]] = c
    reasons = []
    if not isinstance(manifest, dict):
        reasons.append("manifest unavailable: manifest is missing or not an object; calibration campaign cannot be established")
    elif not campaign_id:
        reasons.append("manifest missing campaign_id: calibration campaign cannot be established (campaign problem)")
    required_profiles = []
    unknown = False
    seen_cond_ids = []
    for cid in condition_ids or []:
        if cid in seen_cond_ids: continue
        seen_cond_ids.append(cid)
        cond = conditions.get(cid) if isinstance(cid, str) else None
        if cond is None:
            unknown = True
            reasons.append(f"unknown participating condition {cid!r}: condition not found in manifest conditions")
            continue
        rate = cond.get("rate_mbit")
        placement = cond.get("placement")
        if rate is not None and placement != "single":
            profile = {"placement": placement, "rate_mbit": rate}
            if not any(p["placement"] == placement and _finite_num(p["rate_mbit"]) and _finite_num(rate) and p["rate_mbit"] == rate
                       for p in required_profiles):
                # also dedupe non-numeric identical rates deterministically
                if not any(p["placement"] == placement and p["rate_mbit"] == rate for p in required_profiles):
                    required_profiles.append(profile)
    cal_rows = [r for r in collapsed if r.get("attempt_kind") == "calibration"]
    matched_ids = []
    verified_rates = []
    satisfied_flags = []
    for profile in required_profiles:
        pstr = f"placement={profile['placement']} rate_mbit={_fmt_rate(profile['rate_mbit'])}"
        satisfying = []
        failed_diag = []
        invalid_diag = []
        for r in cal_rows:
            explicit = _explicit_network_profile(r)
            campaign_ok = bool(campaign_id) and r.get("campaign_id") == campaign_id
            profile_ok = (explicit is not None and explicit["placement"] == profile["placement"]
                          and _finite_num(explicit["rate_mbit"]) and _finite_num(profile["rate_mbit"])
                          and explicit["rate_mbit"] == profile["rate_mbit"])
            status_val = str(r.get("status", ""))
            status_ok = status_val.lower() in VALID_STATUSES
            cal = r.get("calibration") if isinstance(r.get("calibration"), dict) else {}
            rates_ok = (is_valid_achieved_rate(cal.get("lab01_to_lab02_mbps"))
                        and is_valid_achieved_rate(cal.get("lab02_to_lab01_mbps")))
            if campaign_ok and profile_ok and status_ok and rates_ok:
                satisfying.append((r, explicit, cal))
            elif campaign_ok and profile_ok:
                aid_diag = r.get("attempt_id")
                if not status_ok:
                    failed_diag.append(f"calibration {aid_diag} for profile {pstr} in campaign {campaign_id} has failed status {status_val!r}: calibration status is not valid")
                for direction in ("lab01_to_lab02_mbps", "lab02_to_lab01_mbps"):
                    if not is_valid_achieved_rate(cal.get(direction)):
                        invalid_diag.append(f"calibration {aid_diag} for profile {pstr} in campaign {campaign_id} has missing or invalid achieved rate {direction} ({cal.get(direction)!r}): achieved rate unverified")
        satisfied_flags.append(bool(satisfying))
        if satisfying:
            ids = []
            for r, explicit, cal in satisfying:
                aid = r.get("attempt_id")
                ids.append(aid)
                if aid not in matched_ids: matched_ids.append(aid)
                verified_rates.append({"calibration_id": aid,
                                       "lab01_to_lab02_mbps": cal.get("lab01_to_lab02_mbps"),
                                       "lab02_to_lab01_mbps": cal.get("lab02_to_lab01_mbps"),
                                       "configured_rate_mbit": explicit["rate_mbit"]})
            reasons.append(f"matched calibration {', '.join(str(x) for x in ids)} for profile {pstr} in campaign {campaign_id}: achieved rates verified")
        else:
            reasons.append(f"no successful matched calibration for profile {pstr} in campaign {campaign_id}")
            campaign_cal_rows = [r for r in cal_rows if campaign_id and r.get("campaign_id") == campaign_id]
            if not campaign_cal_rows:
                reasons.append(f"missing calibration for profile {pstr} in campaign {campaign_id}: no calibration rows for the manifest campaign")
                if cal_rows:
                    reasons.append(f"calibration rows exist only for other campaign(s) (campaign mismatch) for profile {pstr}; no calibration rows for manifest campaign {campaign_id}")
            reasons.extend(failed_diag)
            reasons.extend(invalid_diag)
            if any(_explicit_network_profile(r) is None for r in campaign_cal_rows):
                reasons.append(f"calibration rows for campaign {campaign_id} lack explicit network-profile binding for profile {pstr}: explicit binding (placement and rate_mbit) is required and condition labels are not retroactively assigned")
    required = bool(required_profiles)
    if not isinstance(manifest, dict) or not campaign_id or unknown:
        eligible = False
    elif not required:
        eligible = True
        reasons = ["calibration not required: no shaped split-network condition among participating conditions"]
    else:
        eligible = all(satisfied_flags)
    return {"eligible": eligible, "required": required,
            "required_profiles": required_profiles,
            "matched_calibration_ids": matched_ids,
            "verified_rates": verified_rates,
            "reasons": reasons}


def build_claims(rows, cond_key="condition_label", value_key="decode_tok_s", metric="decode rate", units="tok/s", manifest=None):
    stats = condition_stats(rows, cond_key=cond_key, value_key=value_key)
    claims = []
    for cond in sorted(stats):
        s = stats[cond]
        if s["median"] is not None and s["range"] is not None:
            text = f"{cond} median {metric} is {s['median']:.4f} {units} (range {s['range'][0]:.4f}--{s['range'][1]:.4f}, n={s['valid']})."
        elif s["median"] is not None:
            text = f"{cond} median {metric} is {s['median']:.4f} {units} (n={s['valid']}; range withheld: {s['range_null_reason']})."
        elif s.get("point_estimate") is not None:
            text = f"{cond} singleton {metric} point estimate {s['point_estimate']:.4f} {units} (n=1, exploratory, not narration-approved)."
        else:
            text = f"{cond} has no valid {metric} samples (attempted={s['attempted']})."
        lim = s["median_null_reason"] or "small-n screen; same-host limitation applies"
        if manifest is not None:
            calib = evaluate_calibration(rows, manifest, [cond])
            approved = narration_eligible(s) and calib["eligible"]
            if not calib["eligible"] and calib["required"]:
                lim = f"{lim}; configured rate only; achieved rate unverified ({'; '.join(calib['reasons'])})"
            elif not calib["eligible"]:
                lim = f"{lim}; calibration eligibility not established ({'; '.join(calib['reasons'])})"
            elif calib["required"]:
                vparts = [f"{v.get('calibration_id')}: configured {v.get('configured_rate_mbit')} Mbit/s, achieved lab01_to_lab02_mbps={v.get('lab01_to_lab02_mbps')} Mbit/s, lab02_to_lab01_mbps={v.get('lab02_to_lab01_mbps')} Mbit/s"
                          for v in calib["verified_rates"]]
                if vparts:
                    lim = f"{lim}; configured rate matched to verified achieved rates ({'; '.join(vparts)})"
        else:
            calib = {"eligible": True, "required": False, "required_profiles": [],
                     "matched_calibration_ids": [], "verified_rates": [],
                     "reasons": ["calibration not required: no shaped split-network condition among participating conditions"]}
            approved = narration_eligible(s)
        claims.append({"claim_id": f"C-{cond}", "condition": cond, "metric": metric, "units": units,
                       "classification": "DERIVED", "claim": text, "median": s["median"],
                       "median_null_reason": s["median_null_reason"], "range": s["range"],
                       "range_null_reason": s["range_null_reason"],
                       "point_estimate": s.get("point_estimate"), "valid": s["valid"],
                       "attempted": s["attempted"], "missing": s["missing"],
                       "source_ids": s["source_ids"], "attempted_ids": s["attempted_ids"],
                       "formula": f"median of {value_key} over valid sample attempts in condition",
                       "exclusions": "warmups, diagnostics, failed and non-sample attempts excluded; retained in attempted counts",
                       "approved_for_narration": approved,
                       "limitations": lim,
                       "calibration": calib})
    return claims


def matched_claim(claim_id, label, num_stat, den_stat, metric="decode rate", units="tok/s", achieved_rate_status=None, calibration=None):
    if not _finite_num(num_stat.get("median")) or not _finite_num(den_stat.get("median")):
        out = {"claim_id": claim_id, "claim": f"{label}: unavailable (null median on one side)",
               "approved_for_narration": False, "median_null_reason": "null median on numerator or denominator"}
        if calibration is not None: out["calibration"] = calibration
        return out
    if den_stat["median"] == 0 or num_stat["median"] == 0:
        out = {"claim_id": claim_id, "claim": f"{label}: unavailable (zero median)",
               "approved_for_narration": False, "median_null_reason": "zero median; ratio undefined"}
        if calibration is not None: out["calibration"] = calibration
        return out
    pct = 100.0 * (num_stat["median"] - den_stat["median"]) / den_stat["median"]
    lims = [f"small-n medians (valid n={num_stat['valid']}/{den_stat['valid']}); ratio uncertainty not quantified (no CI)"]
    nr, dr = num_stat.get("range"), den_stat.get("range")
    if nr and dr:
        lims.append("per-condition ranges overlap" if not (nr[1] < dr[0] or dr[1] < nr[0]) else "per-condition ranges do not overlap")
    if achieved_rate_status:
        lims.append(achieved_rate_status)
    if calibration is not None:
        cal = calibration if isinstance(calibration, dict) else {"eligible": False, "required": False, "verified_rates": [], "matched_calibration_ids": [], "reasons": [str(calibration)]}
        if cal.get("eligible"):
            approved = True
            if cal.get("required"):
                vrates = cal.get("verified_rates") or []
                ids = cal.get("matched_calibration_ids") or [v.get("calibration_id") for v in vrates if isinstance(v, dict)]
                vparts = []
                for v in vrates:
                    if isinstance(v, dict):
                        vparts.append(f"{v.get('calibration_id')}: configured {v.get('configured_rate_mbit')} Mbit/s, achieved lab01_to_lab02_mbps={v.get('lab01_to_lab02_mbps')} Mbit/s, lab02_to_lab01_mbps={v.get('lab02_to_lab01_mbps')} Mbit/s")
                detail = "; ".join(vparts) if vparts else "matched calibration"
                lims.append(f"configured rate matched to verified achieved rates ({detail}); verified calibration ids: {', '.join(str(x) for x in ids)}")
            else:
                lims.append("calibration-independent comparison: no shaped split-network condition requires calibration")
        else:
            approved = False
            creasons = cal.get("reasons") or []
            suffix = f": {'; '.join(str(x) for x in creasons)}" if creasons else ""
            lims.append(f"configured rate only; achieved rate unverified{suffix}")
    else:
        approved = achieved_rate_status is None
    out = {"claim_id": claim_id, "metric": metric, "units": units, "classification": "DERIVED",
           "claim": f"{label}: {num_stat['median']:.4f} vs {den_stat['median']:.4f} {units} ({pct:+.1f}%).",
           "point_estimates": {"numerator_median": num_stat["median"], "denominator_median": den_stat["median"],
                               "pct_change": pct, "retention_pct": retention_percent(num_stat["median"], den_stat["median"])},
           "source_ids": num_stat["source_ids"] + den_stat["source_ids"],
           "valid": num_stat["valid"] + den_stat["valid"], "median": None,
           "median_null_reason": "derived comparison is a point estimate, not an observed distribution",
           "range": None, "range_null_reason": "derived comparison has no observed range",
           "approved_for_narration": approved, "limitations": "; ".join(lims),
           "formula": "pct = 100*(median_num-median_den)/median_den; retention = 100*median_num/median_den"}
    if calibration is not None: out["calibration"] = calibration
    return out


# ---------- charts (deterministic SVG) ----------
def make_svg_bar_chart(stats, metric="decode_tok_s", title="chart"):
    conds = sorted(stats)
    vals = [(c, stats[c]["median"]) for c in conds if _finite_num(stats[c].get("median")) and stats[c]["median"] > 0]
    W, H, pad = 720, 360, 60
    mx = max([v for _, v in vals], default=1.0) or 1.0
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
             f"<title>{xml_escape(str(title))}</title>", f'<text x="{pad}" y="24" font-size="16">{xml_escape(str(title))} ({xml_escape(str(metric))})</text>']
    bw = (W - 2 * pad) / max(len(vals), 1)
    for i, (c, v) in enumerate(vals):
        h = (H - 2 * pad) * v / mx
        x = pad + i * bw
        parts.append(f'<rect x="{x:.1f}" y="{H-pad-h:.1f}" width="{bw*0.6:.1f}" height="{h:.1f}" fill="#3366cc"/>')
        parts.append(f'<text x="{x:.1f}" y="{H-pad+16}" font-size="11">{xml_escape(str(c))} {v:.4f}</text>')
        r = stats[c].get("range")
        if r: parts.append(f'<text x="{x:.1f}" y="{H-pad-h-6}" font-size="10">[{r[0]:.4f},{r[1]:.4f}]</text>')
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def chart_csv(stats, metric="decode_tok_s"):
    buf = io.StringIO(); w = csv.writer(buf, lineterminator="\n")
    w.writerow(["condition", "valid", "attempted", "median", "min", "max"])
    for c in sorted(stats):
        s = stats[c]
        med = "" if s["median"] is None else f"{s['median']:.10g}"
        lo = "" if not s["range"] else f"{s['range'][0]:.10g}"
        hi = "" if not s["range"] else f"{s['range'][1]:.10g}"
        cc = ("'" + c) if str(c)[:1] in ("=", "+", "-", "@") else c
        w.writerow([cc, s["valid"], s["attempted"], med, lo, hi])
    return buf.getvalue()


# ---------- sanitizer + Citizens of Tech ----------
SECRET_PATTERNS = [
    r"(?i)\bBearer\s+\S+", r"(?i)\bBasic\s+\S+",
    r"(?i)(?:password|passwd|api[_-]?key|access[_-]?token|token|secret)\s*[:=]\s*\"?[^\s\",\}]+",
    r"(?i)\"(?:password|api[_-]?key|token|secret)\"\s*:\s*\"[^\"]*\"",
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b",
    r"\b(?:[0-9a-fA-F]{1,4}:){2,}[0-9a-fA-F:]{2,}\b",
    r"/(?:home|Users|root)/[A-Za-z0-9_.-]+(?:/[^\s\"']*)?",
    r"(?:ssh-ed25519|ssh-rsa|ecdsa-sha2-\S+)\s+[A-Za-z0-9+/=]{20,}",
    r"-----BEGIN[A-Z ]*PRIVATE KEY-----[\s\S]*?-----END[A-Z ]*PRIVATE KEY-----",
    r"-----BEGIN[A-Z ]*PRIVATE KEY-----",
    r"://[^/\s:]+:[^@\s]+@",
]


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
