#!/usr/bin/env python3
"""#357 live pilot collector (bounded). Private guest addressing comes from a
non-committed --config JSON {lab01_mgmt, lab02_mgmt, lab01_data, lab02_data,
data_iface, ssh_key, model, bin_dir}. Reuses #354 guest setup (upstream
llama.cpp b12969, Qwen4 Q4_K_M), guest-local shaping only, streaming-first.

Every attempt (warmup/diagnostic/failed included) is reserved in the
append-only ledger BEFORE execution. Diagnostics run untimed-separated.
"""
import argparse, json, subprocess, sys, time, urllib.request
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import measurement as M

PROMPT = "What is 37 + 48? Answer with only the resulting number, nothing else."


def utc():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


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


def shape(guests, cfg, rate_mbit):
    for h in (cfg["lab01_mgmt"], cfg["lab02_mgmt"]):
        guests.run(h, f"sudo /usr/sbin/tc qdisc del dev {cfg['data_iface']} root 2>/dev/null; true")
    if rate_mbit:
        for h in (cfg["lab01_mgmt"], cfg["lab02_mgmt"]):
            rc, out, err, _ = guests.run(h, f"sudo /usr/sbin/tc qdisc add dev {cfg['data_iface']} root tbf rate {rate_mbit}mbit burst {rate_mbit*10}kbit latency 100ms")
            assert rc == 0, (h, err)


def calibrate(guests, cfg):
    """Bidirectional iperf3 + ping on the data net. Server side is started on
    the peer guest for each direction (pilot attempt 1 omitted this and the
    calibration correctly recorded errors instead of invented rates)."""
    res = {}
    for label, cli, srv_host, srv_ip in (("lab01_to_lab02", cfg["lab01_mgmt"], cfg["lab02_mgmt"], cfg["lab02_data"]),
                                         ("lab02_to_lab01", cfg["lab02_mgmt"], cfg["lab01_mgmt"], cfg["lab01_data"])):
        guests.run(srv_host, f"pkill -x iperf3; sleep 1; setsid nohup iperf3 -s -B {srv_ip} >/tmp/is357-iperf.log 2>&1 < /dev/null & sleep 1")
        rc, out, err, _ = guests.run(cli, f"iperf3 -c {srv_ip} -t 5 -J 2>/dev/null", timeout=60)
        try: res[label + "_mbps"] = json.loads(out)["end"]["sum_sent"]["bits_per_second"] / 1e6
        except Exception: res[label + "_error"] = (err or out)[:200]
        guests.run(srv_host, "pkill -x iperf3; true")
    rc, out, err, _ = guests.run(cfg["lab01_mgmt"], f"ping -c 20 -i 0.2 -W 2 {cfg['lab02_data']} | tail -1")
    res["ping"] = out
    return res


def completion_stream(mgmt_ip, max_tokens, stream=True):
    body = {"prompt": PROMPT, "max_tokens": max_tokens, "temperature": 0, "top_p": 1,
            "seed": 354, "ignore_eos": True, "cache_prompt": False, "stream": stream}
    req = urllib.request.Request(f"http://{mgmt_ip}:8080/completion",
                                 data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    events, content, timings, token_ids = [], "", {}, None
    t_start = time.monotonic()
    with urllib.request.urlopen(req, timeout=600) as r:
        if not stream:
            resp = json.load(r); t_end = time.monotonic()
            events = [(t_end, resp.get("content", ""))]
            content, timings = resp.get("content", ""), resp.get("timings", {}) or {}
            token_ids = resp.get("completion_token_ids")
            return {"events": events, "content": content, "timings": timings, "token_ids": token_ids,
                    "t_start": t_start, "t_prompt_done": None, "wall_s": t_end - t_start}
        for raw in r:
            line = raw.decode(errors="replace").strip()
            if not line.startswith("data:"): continue
            payload = line[5:].strip()
            if payload == "[DONE]": break
            try: chunk = json.loads(payload)
            except Exception: continue
            delta = chunk.get("content", "") or ""
            t = time.monotonic(); events.append((t, delta)); content += delta
            if chunk.get("timings"): timings = chunk["timings"]
            if chunk.get("completion_token_ids") is not None: token_ids = chunk["completion_token_ids"]
    t_end = time.monotonic()
    return {"events": events, "content": content, "timings": timings, "token_ids": token_ids,
            "t_start": t_start, "t_prompt_done": None, "wall_s": t_end - t_start}


def validate_plan(plan):
    errs = []
    for i, step in enumerate(plan):
        if not isinstance(step, dict): errs.append(f"step {i} not an object"); continue
        act = str(step.get("action", ""))
        if "server" in act: errs.append(f"step {i} action {act!r}: server lifecycle is operator-driver responsibility")
        elif act: errs.append(f"step {i} unknown action {act!r}")
        if not step.get("condition_label"): errs.append(f"step {i} missing condition_label")
        if "rate_mbit" in step:
            rv = step["rate_mbit"]
            if rv is not None and not M.is_valid_achieved_rate(rv):
                errs.append(f"step {i} rate_mbit must be positive finite number or null")
        if M.configured_delay(step) != 0:
            errs.append(f"step {i} pilot shaper supports zero added RTT only")
        if "placement" in step:
            if not (isinstance(step["placement"], str) and step["placement"]):
                errs.append(f"step {i} placement must be a nonempty string")
        if step.get("calibrate") and "rate_mbit" not in step:
            errs.append(f"step {i} calibration missing explicit rate_mbit (null = unshaped)")
        if step.get("calibrate"): continue
        if "rate_mbit" not in step: errs.append(f"step {i} ({step.get('condition_label')}) missing explicit rate_mbit (null = unshaped)")
        if not step.get("condition_label"): errs.append(f"step {i} missing condition_label")
    return errs


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True); ap.add_argument("--ledger", required=True)
    ap.add_argument("--campaign-id", required=True)
    ap.add_argument("--plan", required=True, help="JSON list of steps: {condition_label,kind,placement,rate_mbit,backend_sampling,stream,reps}")
    ap.add_argument("--deadline-minutes", type=float, default=55)
    ap.add_argument("--calibration-out")
    a = ap.parse_args()
    cfg = json.loads(Path(a.config).read_text())
    plan = json.loads(Path(a.plan).read_text())
    perrs = validate_plan(plan)
    if perrs: raise SystemExit("invalid plan (no attempts executed): " + "; ".join(perrs))
    guests = Guests(cfg); led = M.AppendOnlyLedger(a.ledger)
    pilot_start = time.monotonic()
    seq = len({r.get("attempt_id") for r in M.read_ledger(a.ledger)}) if Path(a.ledger).exists() else 0
    calib = {}
    current_rate = "unset"
    for step in plan:
        if step.get("action") == "server":
            raise SystemExit("server lifecycle steps are operator-driver responsibility; "
                             "collector refuses to silently skip them (declare placement/backend_sampling in condition)")
        delay = M.configured_delay(step)
        if step.get("calibrate"):
            if "rate_mbit" in step and step["rate_mbit"] != current_rate:
                shape(guests, cfg, step["rate_mbit"]); current_rate = step["rate_mbit"]
            seq += 1
            cid = f"{a.campaign_id}-CAL{seq:03d}"
            led.reserve_attempt(cid)
            placement = step.get("placement", "split")
            rate = step["rate_mbit"]
            row = {"attempt_id": cid,
                   "campaign_id": a.campaign_id, "attempt_kind": "calibration", "status": "valid",
                   "condition_label": step["condition_label"], "ts_start_utc": utc(),
                   "network_profile": {"placement": placement, "rate_mbit": rate, "added_rtt_ms": delay},
                   "configured_rate_mbit": rate, "placement": placement}
            cal = calibrate(guests, cfg)
            cal_ok = all(M.is_valid_achieved_rate(cal.get(k)) for k in ("lab01_to_lab02_mbps", "lab02_to_lab01_mbps"))
            row["status"] = "valid" if cal_ok else "failed"
            if not cal_ok: row["error"] = "calibration rates missing (see calibration field); not valid evidence of achieved rate"
            led.append({**row, "calibration": cal, "ts_end_utc": utc()})
            if cal_ok:
                calib.setdefault((placement, rate, delay), []).append(cid)
            continue
        if "rate_mbit" in step and step["rate_mbit"] != current_rate:
            shape(guests, cfg, step["rate_mbit"]); current_rate = step["rate_mbit"]
        for rep in range(step.get("reps", 1)):
            if time.monotonic() - pilot_start > a.deadline_minutes * 60:
                print("deadline guard: stopping new attempts", flush=True); return 2
            seq += 1
            aid = f"{a.campaign_id}-A{seq:03d}"
            base = led.reserve_attempt(aid)
            placement_val = step.get("placement")
            if placement_val is None and step.get("rate_mbit") is not None:
                placement_val = "split"  # shaped steps run on the split data net (calibration default)
            row = {**base, "campaign_id": a.campaign_id, "attempt_kind": step.get("kind", "sample"),
                   "status": "started", "ts_start_utc": utc(), "clock": "collector.monotonic",
                   "condition_label": step["condition_label"], "condition": step.get("condition", {}),
                   "configured_rate_mbit": step.get("rate_mbit"), "placement": placement_val,
                   "network_profile": {"placement": placement_val, "rate_mbit": step.get("rate_mbit"), "added_rtt_ms": delay},
                   "calibration_refs": list(calib.get((placement_val, step.get("rate_mbit"), delay), [])),
                   "stream": step.get("stream", True), "rep": rep}
            led.append(row)
            try:
                before = {"lab01": guests.telemetry(cfg["lab01_mgmt"], "llama-server"),
                          "lab02": guests.telemetry(cfg["lab02_mgmt"], "ggml-rpc-server|llama-server")}
                # safety: guest swap growth -> record and stop
                if any((before[g].get("swap_used_mb") or 0) > 0 for g in before):
                    led.append({**row, "status": "failed", "error": "guest swap in use before attempt; safety stop",
                                "telemetry_before": {g: before[g].get("swap_used_mb") for g in before}})
                    print("swap safety stop", flush=True); return 3
                t0 = time.monotonic()
                res = completion_stream(cfg["lab01_mgmt"], step.get("max_tokens", 64), stream=step.get("stream", True))
                wall = time.monotonic() - t0
                after = {"lab01": guests.telemetry(cfg["lab01_mgmt"], "llama-server"),
                         "lab02": guests.telemetry(cfg["lab02_mgmt"], "ggml-rpc-server|llama-server")}
                sm = (M.streaming_measurements(res["events"], request_start=res["t_start"])
                      if step.get("stream", True) else {
                    "wall_s_only": True, "completion_s": round(wall, 6), "first_visible": M.missing("nonstreaming bridge: no stream events by design"),
                    "first_event_s": None, "token_event_times": [], "inter_token_gaps_s": [], "inter_visible_content_gaps_s": []})
                dec = M.decode_rate(res["timings"])
                checks = M.output_checks(res["content"], expected_answer="85", reference_content=None,
                                         token_ids=res.get("token_ids"), reference_token_ids=None,
                                         instruction="only the resulting number")
                status = "valid" if (res["timings"] and res["content"]) else "failed"
                led.append({**row, "status": status, "ts_end_utc": utc(), "wall_s": round(wall, 6),
                            "streaming": sm, "timings": res["timings"], "decode": dec,
                            "decode_tok_s": dec["corrected"], "content": res["content"],
                            "content_sha256": checks["content_sha256"], "output_checks": checks,
                            "token_ids": res.get("token_ids"),
                            "telemetry_before": before, "telemetry_after": after,
                            "deltas": deltas(before, after),
                            "host_physical_storage": M.missing("host per-VM physical attribution unsupported in pilot; guest disk counters only"),
                            "cache_state": M.classify_cache(step.get("cache_state_evidence", {})),
                            "cache_state_evidence": step.get("cache_state_evidence", {})})
                print(aid, step["condition_label"], "wall", round(wall, 2), "decode", dec["corrected"], flush=True)
            except Exception as e:
                led.append({**row, "status": "failed", "error": M.sanitize_text(f"{type(e).__name__}: {e}")[:500], "ts_end_utc": utc()})
                print(aid, "FAILED", M.sanitize_text(str(e)), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
