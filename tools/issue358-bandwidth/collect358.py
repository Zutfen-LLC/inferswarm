#!/usr/bin/env python3
"""#358 live collector: symmetric guest-local netem shaping (rate + optional
added RTT), bidirectional iperf3 calibration before each profile block,
streaming attempts with calibration attribution (FIX1/FIX2 invariants from
#357 measurement.py, reused unchanged).

Private guest addressing comes from a non-committed --config JSON
{lab01_mgmt, lab02_mgmt, lab01_data, lab02_data, data_iface, ssh_key}.

Plan steps (JSON list), each explicit about placement/rate/delay:
  calibration step: {"condition_label":..., "kind":"calibration",
                     "calibrate":true, "placement":"split",
                     "rate_mbit": 1000|null, "added_rtt_ms": 0|5}
  sample step:      {"condition_label":..., "kind":"sample|warmup|diagnostic",
                     "placement":"split", "rate_mbit":..., "added_rtt_ms":...,
                     "stream":true, "reps":3, "max_tokens":64}
A sample step is refused unless a calibration step for the identical
(placement, rate, added_rtt_ms) profile appears earlier in the plan AND its
live calibration succeeded before the sample reservation.
Deadline: --live-start-epoch + --live-budget-minutes (default 110):
no new attempt is started past the deadline; a running attempt finishes.
"""
import argparse, json, os, re, subprocess, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "issue357-measurement"))
import measurement as M

PROMPT = "What is 37 + 48? Answer with only the resulting number, nothing else."
ALLOWED_RTT_MS = (0, 5)


def utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


# ---------- pure shaping / parsing helpers (unit-tested) ----------
def per_direction_delay_ms(added_rtt_ms):
    if not M._finite_num(added_rtt_ms) or added_rtt_ms < 0:
        raise ValueError("added_rtt_ms must be finite >= 0")
    return added_rtt_ms / 2.0


def _num(x):
    return ("%g" % x)


def tc_add_command(iface, rate_mbit, added_rtt_ms):
    """Single matched mechanism: netem on egress. Delay is half the added
    RTT (each guest shapes its own egress direction)."""
    parts = [f"sudo /usr/sbin/tc qdisc add dev {iface} root netem"]
    if rate_mbit is not None:
        parts.append(f"rate {_num(rate_mbit)}mbit")
    d = per_direction_delay_ms(added_rtt_ms or 0)
    if d > 0:
        parts.append(f"delay {_num(d)}ms")
    return " ".join(parts)


def parse_qdisc(text):
    """Parse `tc qdisc show dev <iface>` for a netem root, else report type."""
    t = (text or "").strip()
    m = re.search(r"qdisc\s+(\S+)\s+\S+\s+root(.*)", t)
    if not m:
        return {"type": None, "present": bool(t), "raw_first_line": t.splitlines()[0] if t else ""}
    qtype, rest = m.group(1), m.group(2)
    out = {"type": qtype, "present": True}
    dm = re.search(r"delay\s+([\d.]+)(ms|us|s)\b", rest)
    if dm:
        v = float(dm.group(1))
        out["delay_ms_per_direction"] = v if dm.group(2) == "ms" else v / 1000.0 if dm.group(2) == "s" else v / 1000.0
    rm = re.search(r"rate\s+([\d.]+)([KMG])bit", rest)
    if rm:
        v = float(rm.group(1)); unit = rm.group(2)
        out["rate_mbit"] = v * (1 if unit == "M" else 1e3 if unit == "G" else 1e-3)
    lm = re.search(r"loss\s+([\d.]+)%", rest)
    if lm: out["loss_pct"] = float(lm.group(1))
    return out


def verify_qdisc(text, rate_mbit, added_rtt_ms):
    """Fail closed unless readback matches the intended profile exactly."""
    parsed = parse_qdisc(text)
    expect_delay = per_direction_delay_ms(added_rtt_ms or 0)
    if rate_mbit is None and not expect_delay:
        # Unrestricted = no operator-shaped qdisc. Debian virtio default is
        # fq_codel; pfifo_fast/noqueue/mq are also unshaped defaults.
        ok = parsed["type"] in (None, "noqueue", "pfifo_fast", "fq_codel", "mq") or not parsed["present"]
        return (bool(ok), {**parsed, "expectation": "unrestricted (no shaping qdisc)"})
    if parsed.get("type") != "netem":
        return (False, {**parsed, "expectation": f"netem rate={rate_mbit} delay_per_dir={expect_delay}ms"})
    ok = True
    if rate_mbit is not None:
        ok = ok and parsed.get("rate_mbit") is not None and abs(parsed["rate_mbit"] - rate_mbit) <= max(1.0, 0.02 * rate_mbit)
    if expect_delay > 0:
        got = parsed.get("delay_ms_per_direction")
        ok = ok and got is not None and abs(got - expect_delay) <= 0.5
    elif "delay_ms_per_direction" in parsed:
        ok = ok and parsed["delay_ms_per_direction"] <= 0.5
    return (bool(ok), {**parsed, "expectation": f"rate_mbit={rate_mbit} delay_per_dir_ms={expect_delay}"})


def parse_ping(text):
    t = text or ""
    out = {}
    m = re.search(r"(\d+) packets transmitted, (\d+) received, ([\d.]+)% packet loss", t)
    if m: out["packet_loss_pct"] = float(m.group(3)); out["received"] = int(m.group(2))
    m = re.search(r"rtt min/avg/max/mdev = ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", t)
    if m:
        out["rtt_min_ms"], out["rtt_avg_ms"], out["rtt_max_ms"], out["rtt_mdev_ms"] = [float(x) for x in m.groups()]
    if not out:
        out = {"missing_reason": "ping statistics not found in output"}
    return out


def parse_iperf_json(text):
    try:
        j = json.loads(text or "")
        sent = j["end"]["sum_sent"]
        return {"mbps": sent["bits_per_second"] / 1e6,
                "retransmits": sent.get("retransmits"),
                "seconds": sent.get("seconds")}
    except Exception as e:
        return {"error": f"iperf JSON unparseable: {type(e).__name__}: {str(e)[:120]}"}


def validate_plan(plan):
    errs = []
    calibrated = set()
    for i, step in enumerate(plan):
        if not isinstance(step, dict):
            errs.append(f"step {i} not an object"); continue
        act = str(step.get("action", ""))
        if "server" in act:
            errs.append(f"step {i}: server lifecycle is driver responsibility")
        elif act:
            errs.append(f"step {i} unknown action {act!r}")
        if not step.get("condition_label"):
            errs.append(f"step {i} missing condition_label")
        if "rate_mbit" not in step:
            errs.append(f"step {i} ({step.get('condition_label')}) missing explicit rate_mbit (null = unrestricted)")
            continue
        rate = step["rate_mbit"]
        if rate is not None and not M.is_valid_achieved_rate(rate):
            errs.append(f"step {i} rate_mbit must be positive finite or null")
        if "added_rtt_ms" not in step:
            errs.append(f"step {i} ({step.get('condition_label')}) missing explicit added_rtt_ms")
            continue
        rtt = step["added_rtt_ms"]
        if not M._finite_num(rtt) or rtt not in ALLOWED_RTT_MS:
            errs.append(f"step {i} added_rtt_ms must be one of {ALLOWED_RTT_MS} (frozen protocol), got {rtt!r}")
        if step.get("placement") != "split":
            errs.append(f"step {i} placement must be explicit 'split' for #358, got {step.get('placement')!r}")
        profile = (step.get("placement"), rate, rtt)
        if step.get("kind") == "calibration" or step.get("calibrate"):
            calibrated.add(profile)
            continue
        if profile not in calibrated:
            errs.append(f"step {i} ({step.get('condition_label')}): no prior calibration step for profile {profile} in plan")
        if step.get("kind", "sample") not in ("sample", "warmup", "diagnostic"):
            errs.append(f"step {i} unknown kind {step.get('kind')!r}")
        if type(step.get("reps", 1)) is not int or step.get("reps", 1) < 1:
            errs.append(f"step {i} reps must be positive int")
    return errs


CACHE = {"cache_state_evidence": {"process_restarted": True, "warm_state_verified": True}}


def build_plan(mode):
    """Frozen #358 order. mode='default'|'backend'. See campaign manifest."""
    if mode not in ("default", "backend"):
        raise ValueError("mode must be default|backend")
    pfx = "DEF" if mode == "default" else "BE"
    plan = []
    def cal(label, rate, rtt=0):
        plan.append({"condition_label": label, "kind": "calibration", "calibrate": True,
                     "placement": "split", "rate_mbit": rate, "added_rtt_ms": rtt})
    def sample(cid, rate, rtt=0, kind="sample", reps=3, max_tokens=64):
        s = {"condition_label": cid, "kind": kind, "placement": "split",
             "rate_mbit": rate, "added_rtt_ms": rtt, "backend_sampling": mode == "backend",
             "stream": True, "reps": reps, "max_tokens": max_tokens, **CACHE}
        plan.append(s)
    cal(f"CAL-{pfx}-UNR-OPEN", None)
    sample(f"WARM-{pfx}-OPEN", None, kind="warmup", reps=1)
    sample(f"{pfx}-UNR-OPEN", None)
    # diagnostics at unrestricted (matched 1-token / 64-token pairs, x2)
    for mt in (1, 64):
        plan.append({"condition_label": f"DIAG-{pfx}-{mt}TOK", "kind": "diagnostic",
                     "placement": "split", "rate_mbit": None, "added_rtt_ms": 0,
                     "backend_sampling": mode == "backend", "stream": False,
                     "reps": 2, "max_tokens": mt, **CACHE})
    rates = [1000, 500, 250, 100, 50, 25, 10] if mode == "default" else [10, 25, 50, 100, 250, 500, 1000]
    for r in rates:
        cal(f"CAL-{pfx}-{r}", r)
        sample(f"{pfx}-{r}", r)
        if r == 1000:
            cal(f"CAL-{pfx}-1000-D5", 1000, 5)
            sample(f"{pfx}-1000-D5", 1000, 5)
    cal(f"CAL-{pfx}-UNR-CLOSE", None)
    sample(f"{pfx}-UNR-CLOSE", None)
    return plan


# ---------- live guest machinery ----------
class Guests:
    def __init__(self, cfg):
        self.cfg = cfg
        self.ssh = ["ssh", "-i", cfg["ssh_key"], "-o", "StrictHostKeyChecking=no",
                    "-o", "ConnectTimeout=10", "-o", "BatchMode=yes"]

    def run(self, host, cmd, timeout=120):
        t0 = time.monotonic()
        r = subprocess.run(self.ssh + [f"hermes@{host}", cmd], capture_output=True, text=True, timeout=timeout)
        return r.returncode, r.stdout.strip(), r.stderr.strip(), time.monotonic() - t0

    def telemetry(self, host, proc_pat):
        iface = self.cfg["data_iface"]
        cmd = (f"echo NET; cat /sys/class/net/{iface}/statistics/rx_bytes /sys/class/net/{iface}/statistics/tx_bytes; "
               f"echo STAT; cat /proc/$(pgrep -o -f '{proc_pat}')/stat 2>/dev/null; "
               f"echo STATUS; grep -E 'VmRSS|VmHWM' /proc/$(pgrep -o -f '{proc_pat}')/status 2>/dev/null; "
               f"echo SMAPS; grep -m1 '^Pss:' /proc/$(pgrep -o -f '{proc_pat}')/smaps_rollup 2>/dev/null; "
               f"echo PRESSURE; head -1 /proc/pressure/memory; "
               f"echo SWAP; free -m | awk 'NR==3{{print \"swap_used_mb=\" $3}}'; "
               f"echo DISK; grep -E ' (sda|vda|nvme[0-9]n[0-9]) ' /proc/diskstats | head -1")
        rc, out, err, dt = self.run(host, cmd, timeout=60)
        tel = {"ssh_elapsed_s": round(dt, 3), "rc": rc, "raw_present": bool(out)}
        cur, buf = None, []
        for line in out.splitlines():
            if line in ("NET", "STAT", "STATUS", "SMAPS", "PRESSURE", "SWAP", "DISK"):
                if cur: tel[cur] = "\n".join(buf)
                cur, buf = line, []
            elif cur: buf.append(line)
        if cur: tel[cur] = "\n".join(buf)
        nums = [int(x) for x in tel.get("NET", "").split() if x.isdigit()]
        tel["rx_bytes"], tel["tx_bytes"] = (nums[0], nums[1]) if len(nums) >= 2 else (None, None)
        try: tel["proc_stat"] = M.parse_proc_stat(tel.get("STAT", "")) if tel.get("STAT") else None
        except Exception: tel["proc_stat"] = None
        tel["status"] = M.parse_proc_status(tel.get("STATUS", ""), smaps_rollup=tel.get("SMAPS"))
        tel["pressure"] = M.parse_pressure(tel.get("PRESSURE", ""))
        tel["swap_used_mb"] = M.parse_swap_used_mb(tel.get("SWAP", ""))
        tel["disk_first"] = tel.get("DISK", "").splitlines()[0] if tel.get("DISK") else None
        return tel

    def qdisc_text(self, host):
        rc, out, err, _ = self.run(host, f"/usr/sbin/tc qdisc show dev {self.cfg['data_iface']}", timeout=30)
        return out

    def apply_shaping(self, rate_mbit, added_rtt_ms):
        """Shape egress on BOTH guests; verify readback on both. Fail closed."""
        iface = self.cfg["data_iface"]; checks = {}
        for role, h in (("lab01", self.cfg["lab01_mgmt"]), ("lab02", self.cfg["lab02_mgmt"])):
            self.run(h, f"sudo /usr/sbin/tc qdisc del dev {iface} root 2>/dev/null; true")
            if rate_mbit is not None or (added_rtt_ms or 0) > 0:
                rc, out, err, _ = self.run(h, tc_add_command(iface, rate_mbit, added_rtt_ms or 0), timeout=30)
                if rc != 0:
                    return False, {role: {"apply_rc": rc, "apply_err": err[:200]}}
            ok, parsed = verify_qdisc(self.qdisc_text(h), rate_mbit, added_rtt_ms or 0)
            checks[role] = {"ok": ok, "qdisc": parsed}
            if not ok:
                return False, checks
        return True, checks

    def calibrate(self):
        cfg = self.cfg; res = {}
        for label, cli, srv_host, srv_ip in (("lab01_to_lab02", cfg["lab01_mgmt"], cfg["lab02_mgmt"], cfg["lab02_data"]),
                                             ("lab02_to_lab01", cfg["lab02_mgmt"], cfg["lab01_mgmt"], cfg["lab01_data"])):
            self.run(srv_host, f"pkill -x iperf3; sleep 1; setsid nohup iperf3 -s -B {srv_ip} >/tmp/is358-iperf.log 2>&1 < /dev/null & sleep 1")
            rc, out, err, _ = self.run(cli, f"iperf3 -c {srv_ip} -t 5 -J 2>/dev/null", timeout=60)
            parsed = parse_iperf_json(out)
            if "mbps" in parsed:
                res[label + "_mbps"] = parsed["mbps"]; res[label + "_retransmits"] = parsed.get("retransmits")
            else:
                res[label + "_error"] = parsed.get("error") or (err or out)[:200]
            self.run(srv_host, "pkill -x iperf3; true")
        rc, out, err, _ = self.run(cfg["lab01_mgmt"], f"ping -c 20 -i 0.2 -W 2 {cfg['lab02_data']}")
        res["ping"] = parse_ping(out)
        rc, out, err, _ = self.run(cfg["lab02_mgmt"], f"ping -c 20 -i 0.2 -W 2 {cfg['lab01_data']}")
        res["ping_reverse"] = parse_ping(out)
        return res


def deltas(before, after):
    out = {}
    for g in ("lab01", "lab02"):
        for f in ("rx_bytes", "tx_bytes"):
            d = M.counter_delta((before.get(g) or {}).get(f), (after.get(g) or {}).get(f))
            out[f"{g}_{f}"] = d["delta"]; out[f"{g}_{f}_reason"] = d["reason"]
        b, a = (before.get(g) or {}).get("proc_stat"), (after.get(g) or {}).get("proc_stat")
        if b and a:
            out[f"{g}_minflt_delta"] = M.counter_delta(b["minflt"], a["minflt"])["delta"]
            out[f"{g}_majflt_delta"] = M.counter_delta(b["majflt"], a["majflt"])["delta"]
            out[f"{g}_cpu_ticks_delta"] = M.counter_delta(b["utime_ticks"] + b["stime_ticks"],
                                                         a["utime_ticks"] + a["stime_ticks"])["delta"]
        else:
            out[f"{g}_minflt_delta"] = out[f"{g}_majflt_delta"] = out[f"{g}_cpu_ticks_delta"] = None
    return out


def completion_stream(mgmt_ip, max_tokens, stream=True):
    body = {"prompt": PROMPT, "max_tokens": max_tokens, "temperature": 0, "top_p": 1,
            "seed": 354, "ignore_eos": True, "cache_prompt": False, "stream": stream}
    req = urllib.request.Request(f"http://{mgmt_ip}:8080/completion",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    events, content, timings, token_ids = [], "", {}, None
    t_start = time.monotonic()
    with urllib.request.urlopen(req, timeout=900) as r:
        if not stream:
            resp = json.load(r); t_end = time.monotonic()
            events = [(t_end, resp.get("content", ""))]
            return {"events": events, "content": resp.get("content", ""),
                    "timings": resp.get("timings", {}) or {},
                    "token_ids": resp.get("completion_token_ids"),
                    "t_start": t_start, "wall_s": t_end - t_start}
        for raw in r:
            line = raw.decode(errors="replace").strip()
            if not line.startswith("data:"): continue
            payload = line[5:].strip()
            if payload == "[DONE]": break
            try: chunk = json.loads(payload)
            except Exception: continue
            delta = chunk.get("content", "") or ""
            events.append((time.monotonic(), delta)); content += delta
            if chunk.get("timings"): timings = chunk["timings"]
            if chunk.get("completion_token_ids") is not None: token_ids = chunk["completion_token_ids"]
    return {"events": events, "content": content, "timings": timings, "token_ids": token_ids,
            "t_start": t_start, "wall_s": time.monotonic() - t_start}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config"); ap.add_argument("--ledger")
    ap.add_argument("--campaign-id")
    ap.add_argument("--plan", help="JSON list of steps, or --emit-plan output")
    ap.add_argument("--live-start-epoch", type=float, default=0.0,
                    help="epoch seconds of first VM startup; 0 disables deadline")
    ap.add_argument("--live-budget-minutes", type=float, default=110.0,
                    help="no new attempt after this many minutes from live start")
    ap.add_argument("--emit-plan", choices=["default", "backend"], help="print frozen plan and exit")
    a = ap.parse_args()
    if a.emit_plan:
        print(json.dumps(build_plan(a.emit_plan), indent=1)); return 0
    if not (a.config and a.ledger and a.campaign_id and a.plan):
        ap.error("--config, --ledger, --campaign-id, --plan required (or --emit-plan)")
    cfg = json.loads(Path(a.config).read_text())
    plan = json.loads(Path(a.plan).read_text())
    perrs = validate_plan(plan)
    if perrs: raise SystemExit("invalid plan (no attempts executed): " + "; ".join(perrs))
    guests = Guests(cfg); led = M.AppendOnlyLedger(a.ledger)
    seq = len({r.get("attempt_id") for r in M.read_ledger(a.ledger)}) if Path(a.ledger).exists() else 0
    latest_cal = {}   # (placement, rate, rtt) -> calibration attempt_id (latest successful)
    current_profile = "unset"
    failed_profiles = set()

    def past_deadline():
        return a.live_start_epoch > 0 and time.time() - a.live_start_epoch > a.live_budget_minutes * 60

    for step in plan:
        if past_deadline():
            print("deadline guard: live budget exhausted, stopping new steps (preserved partial results)", flush=True)
            return 2
        delay = step["added_rtt_ms"]; rate = step["rate_mbit"]; placement = step["placement"]
        profile = (placement, rate, delay)
        is_cal = step.get("kind") == "calibration" or step.get("calibrate")
        if is_cal:
            seq += 1
            cid = f"{a.campaign_id}-CAL{seq:03d}"
            led.reserve_attempt(cid)
            ok_shape, checks = guests.apply_shaping(rate, delay)
            current_profile = profile
            row = {"attempt_id": cid, "campaign_id": a.campaign_id, "attempt_kind": "calibration",
                   "condition_label": step["condition_label"], "ts_start_utc": utc(), "exec_order": seq,
                   "network_profile": {"placement": placement, "rate_mbit": rate, "added_rtt_ms": delay},
                   "configured_rate_mbit": rate, "placement": placement, "added_rtt_ms": delay,
                   "qdisc_verification": checks}
            cal = guests.calibrate() if ok_shape else {"error": "shaping/qdisc verification failed; calibration not run"}
            cal_ok = ok_shape and all(M.is_valid_achieved_rate(cal.get(k)) for k in ("lab01_to_lab02_mbps", "lab02_to_lab01_mbps"))
            row["status"] = "valid" if cal_ok else "failed"
            if not cal_ok:
                row["error"] = "calibration failed closed (shaping, qdisc readback, or achieved rates); see calibration/qdisc_verification"
                failed_profiles.add(profile)
            led.append({**row, "calibration": cal, "ts_end_utc": utc()})
            print(cid, step["condition_label"], "cal_ok" if cal_ok else "CAL_FAILED",
                  cal.get("lab01_to_lab02_mbps"), cal.get("lab02_to_lab01_mbps"), flush=True)
            if cal_ok:
                latest_cal[profile] = cid
            continue
        if profile != current_profile:
            # Sample step without preceding calibration step in this invocation:
            # shaping state is unknown -> fail closed for every rep, retained.
            print(f"profile {profile} reached without calibration in this plan position; failing closed", flush=True)
            current_profile = profile
        cal_ref = latest_cal.get(profile)
        profile_failed = profile in failed_profiles and cal_ref is None
        for rep in range(step.get("reps", 1)):
            if past_deadline():
                print("deadline guard: stopping new attempts", flush=True); return 2
            seq += 1
            aid = f"{a.campaign_id}-A{seq:03d}"
            base = led.reserve_attempt(aid)
            row = {**base, "campaign_id": a.campaign_id, "attempt_kind": step.get("kind", "sample"),
                   "status": "started", "ts_start_utc": utc(), "exec_order": seq, "clock": "collector.monotonic",
                   "condition_label": step["condition_label"], "condition": step.get("condition", {}),
                   "configured_rate_mbit": rate, "placement": placement, "added_rtt_ms": delay,
                   "network_profile": {"placement": placement, "rate_mbit": rate, "added_rtt_ms": delay},
                   "calibration_refs": [cal_ref] if cal_ref else [],
                   "backend_sampling": step.get("backend_sampling", False),
                   "stream": step.get("stream", True), "rep": rep, "max_tokens": step.get("max_tokens", 64)}
            led.append(row)
            if profile_failed or cal_ref is None:
                led.append({**row, "status": "failed", "ts_end_utc": utc(),
                            "error": "no successful prior calibration for this profile; sample not executed (fail closed)"})
                print(aid, step["condition_label"], "SKIPPED failed-calibration", flush=True)
                continue
            try:
                before = {"lab01": guests.telemetry(cfg["lab01_mgmt"], "llama-server"),
                          "lab02": guests.telemetry(cfg["lab02_mgmt"], "ggml-rpc-server|llama-server")}
                if any((before[g].get("swap_used_mb") or 0) > 0 for g in before):
                    led.append({**row, "status": "failed", "error": "guest swap in use before attempt; safety stop",
                                "telemetry_before": {g: before[g].get("swap_used_mb") for g in before}})
                    print("swap safety stop", flush=True); return 3
                res = completion_stream(cfg["lab01_mgmt"], step.get("max_tokens", 64), stream=step.get("stream", True))
                wall = res["wall_s"]
                after = {"lab01": guests.telemetry(cfg["lab01_mgmt"], "llama-server"),
                         "lab02": guests.telemetry(cfg["lab02_mgmt"], "ggml-rpc-server|llama-server")}
                sm = (M.streaming_measurements(res["events"], request_start=res["t_start"])
                      if step.get("stream", True) else {
                    "wall_s_only": True, "completion_s": round(wall, 6),
                    "first_visible": M.missing("nonstreaming diagnostic: no stream events by design"),
                    "first_event_s": None, "token_event_times": [], "inter_token_gaps_s": [], "inter_visible_content_gaps_s": []})
                dec = M.decode_rate(res["timings"])
                checks = M.output_checks(res["content"], expected_answer="85", reference_content=None,
                                         token_ids=res.get("token_ids"), reference_token_ids=None,
                                         instruction="only the resulting number")
                t0 = res["t_start"]
                event_rows = [[round(t - t0, 6), c] for t, c in res["events"]]
                status = "valid" if (res["timings"] and res["content"]) else "failed"
                prompt_s_server = (res["timings"].get("prompt_ms") / 1000.0
                                   if M._finite_num(res["timings"].get("prompt_ms")) else None)
                led.append({**row, "status": status, "ts_end_utc": utc(), "wall_s": round(wall, 6),
                            "streaming": sm, "event_offsets": event_rows,
                            "timings": res["timings"], "decode": dec,
                            "decode_tok_s": dec["corrected"], "content": res["content"],
                            "content_sha256": checks["content_sha256"], "output_checks": checks,
                            "token_ids": res.get("token_ids"),
                            "prompt_processing_s_server": prompt_s_server,
                            "prompt_processing_source": "server timings.prompt_ms" if prompt_s_server is not None else M.missing("server timings.prompt_ms absent"),
                            "telemetry_before": before, "telemetry_after": after,
                            "deltas": deltas(before, after),
                            "host_physical_storage": M.missing("host per-VM physical attribution unsupported; guest disk counters only"),
                            "cache_state": M.classify_cache(step.get("cache_state_evidence", {})),
                            "cache_state_evidence": step.get("cache_state_evidence", {})})
                print(aid, step["condition_label"], "wall", round(wall, 2), "decode", dec["corrected"], flush=True)
            except Exception as e:
                led.append({**row, "status": "failed", "error": M.sanitize_text(f"{type(e).__name__}: {e}")[:500], "ts_end_utc": utc()})
                print(aid, "FAILED", M.sanitize_text(str(e)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
