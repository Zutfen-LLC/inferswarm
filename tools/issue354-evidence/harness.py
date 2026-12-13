#!/usr/bin/env python3
"""InferSwarm #354 harness: orchestrate lab01 (main) + lab02 (rpc worker) from controller."""
import json, subprocess, sys, time, urllib.request, statistics, os

SSH = ["ssh","-i",os.path.expanduser("~/.ssh/id_ed25519_proxmox"),"-o","StrictHostKeyChecking=no","-o","ConnectTimeout=10"]
L1, L2 = "LAB01_MGMT_IP", "LAB02_MGMT_IP"   # lab01 main (CPU), lab02 rpc worker
# Replace LABxx_*_IP placeholders with the lab guest addresses before use.
D1, D2 = "LAB01_DATA_IP", "LAB02_DATA_IP"     # data net
EV = "evidence"  # output dir for samples-*.json
MODEL = "/home/hermes/model/Qwen4-35B-A3B-Q4_K_M.gguf"
BIN = "/home/hermes/llama-src/build/bin"
PROMPT = "What is 37 + 48? Answer with only the resulting number, nothing else."

def ssh(host, cmd, timeout=120):
    r = subprocess.run(SSH+[f"hermes@{host}", cmd], capture_output=True, text=True, timeout=timeout)
    return r.returncode, r.stdout.strip(), r.stderr.strip()

def legacy_decode_tok_s(timings):
    """Original defective formula kept only to reproduce the historical
    defect in regression tests: predicted_n / predicted_ms. Upstream
    predicted_ms spans predicted_n-1 decode steps (first token comes
    from prompt-batch logits), so this overstates decode by n/(n-1)."""
    n = timings.get("predicted_n", 0)
    ms = timings.get("predicted_ms", 0)
    return round(n / (ms / 1000.0), 3) if ms else None


def corrected_decode_tok_s(timings):
    """Primary decode metric: upstream predicted_per_second.

    Verified against (predicted_n - 1) / (predicted_ms/1000) — upstream
    n_gen_steps() = n_gen - 1 (llama.cpp b12969
    tools/server/server-common.h). Returns 0.0 for a 1-token request
    (zero decode steps), matching upstream behaviour.
    """
    if timings.get("predicted_per_second") is not None:
        return timings["predicted_per_second"]
    n = timings.get("predicted_n", 0)
    ms = timings.get("predicted_ms", 0)
    if n > 1 and ms:
        return (n - 1) / (ms / 1000.0)
    return 0.0


def _stat_faults(stat_text):
    """Extract minflt/majflt from /proc/PID/stat (fields 10 and 12,
    1-indexed; comm in field 2 may contain spaces/parens, so split
    after the final ')'). The original harness grepped stat for the
    literal names 'pgfault|pgmajfault', which never match."""
    try:
        rest = stat_text.rsplit(")", 1)[1].split()
        # rest[0] is field 3 (state); field 10 -> rest[7], field 12 -> rest[9]
        return int(rest[7]), int(rest[9])
    except Exception:
        return None, None


def counters(host):
    rc,out,_ = ssh(host, "cat /sys/class/net/eth1/statistics/rx_bytes /sys/class/net/eth1/statistics/tx_bytes; grep -E 'VmRSS|VmHWM' /proc/$(pgrep -o -f 'llama-server|ggml-rpc-server')/status 2>/dev/null; cat /proc/$(pgrep -o -f 'llama-server|ggml-rpc-server')/stat 2>/dev/null; cat /proc/pressure/memory 2>/dev/null | head -1; free -m | awk 'NR==3{print \\\"swap_used_mb=\\\" $3}'")
    return out

def shape(profile):
    """profile: (name, rate_mbit|None, delay_ms_rtt) applied symmetric inside guests on eth1 egress."""
    name, rate, delay = profile
    for h in (L1, L2):
        ssh(h, "sudo /usr/sbin/tc qdisc del dev eth1 root 2>/dev/null; true")
    if rate is None and not delay:
        return f"{name}: unshaped"
    for h in (L1, L2):
        if delay:
            cmd = f"sudo /usr/sbin/tc qdisc add dev eth1 root netem delay {delay/2}ms rate {rate}mbit"
        else:
            cmd = f"sudo /usr/sbin/tc qdisc add dev eth1 root tbf rate {rate}mbit burst {rate*10}kbit latency 100ms"
        rc,out,err = ssh(h, cmd)
        assert rc==0, (h,cmd,err)
    return f"{name}: rate={rate}Mbps delay_rtt={delay}ms"

def validate_net():
    """iperf3 lab01->lab02 and lab02->lab01 (5s each) + ping RTT, on data net."""
    ssh(L2, "pkill -x iperf3; sleep 1; nohup iperf3 -s -B LAB02_DATA_IP >/tmp/iperf-srv.log 2>&1 & sleep 1")
    res={}
    for label,cli,srv in [("l1_to_l2",L1,D2),("l2_to_l1",L2,D1)]:
        if label=="l2_to_l1":
            ssh(L1, "pkill -x iperf3; sleep 1; nohup iperf3 -s -B LAB01_DATA_IP >/tmp/iperf-srv.log 2>&1 & sleep 1")
            time.sleep(1)
        rc,out,err = ssh(cli, f"iperf3 -c {srv} -t 5 -J 2>/dev/null | python3 -c \"import sys,json; d=json.load(sys.stdin); print(d['end']['sum_sent']['bits_per_second']/1e6)\"")
        res[label+"_mbps"]=round(float(out),1) if rc==0 and out else f"ERR {err[:100]}"
    rc,out,_ = ssh(L1, f"ping -c 20 -i 0.2 -W 2 {D2} | tail -1")
    res["ping"]=out
    ssh(L1,"pkill -x iperf3; true"); ssh(L2,"pkill -x iperf3; true")
    return res

def completion():
    body = {"prompt": PROMPT, "max_tokens": 64, "temperature": 0, "top_p": 1, "seed": 354,
            "ignore_eos": True, "cache_prompt": False, "stream": False}
    req = urllib.request.Request(f"http://{L1}:8080/completion", data=json.dumps(body).encode(),
                                 headers={"Content-Type":"application/json"})
    # stream=False: only the completed response is observable; no
    # per-token arrival times exist, so first-observed-output latency
    # cannot be derived from this harness (historical limitation).
    # Wall interval uses time.monotonic() (original used time.time()).
    t0=time.monotonic()
    with urllib.request.urlopen(req, timeout=600) as r:
        resp = json.load(r)
    wall=time.monotonic()-t0
    t = resp.get("timings", {})
    gen = t.get("predicted_n", 64)
    n_steps = gen - 1 if gen else 0
    return {"wall_s": round(wall,3), "timings": t,
            "decode_tok_s": corrected_decode_tok_s(t) if t else None,
            "decode_tok_s_crosscheck": round(n_steps / (t.get("predicted_ms",1)/1000),6) if t and n_steps else 0.0,
            "decode_tok_s_legacy_defective": legacy_decode_tok_s(t) if t else None,
            "prompt_tok_s": round(t.get("prompt_n",0)/(t.get("prompt_ms",1)/1000),2) if t else None,
            "content": resp.get("content",""), "tokens_predicted": resp.get("tokens_predicted"),
            "truncated": resp.get("truncated"), "stopped_eos": resp.get("stopped_eos")}

def sample(profile_name, idx):
    shape_cmds=None
    c1_before = counters(L1); c2_before = counters(L2)
    t_peak1_pre = ssh(L1, "grep VmHWM /proc/$(pgrep -o -f llama-server)/status 2>/dev/null")[1]
    r = completion()
    c1_after = counters(L1); c2_after = counters(L2)
    def parse(c):
        d={}
        for line in c.splitlines():
            p=line.split()
            if len(p)==2 and p[0].isdigit(): d.setdefault("vals",[]).append(int(p[0]))
        return d
    # rx/tx are first two numbers returned
    def rx_tx(c):
        nums=[int(x) for x in c.split() if x.isdigit()]
        return (nums[0], nums[1]) if len(nums)>=2 else (None,None)
    r1x,r1t = rx_tx(c1_before); r1x2,r1t2 = rx_tx(c1_after)
    r2x,r2t = rx_tx(c2_before); r2x2,r2t2 = rx_tx(c2_after)
    gen = r["tokens_predicted"] or r["timings"].get("predicted_n") or 64
    rec = {"profile": profile_name, "idx": idx, "ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           **r,
           "lab01_eth1_rx_bytes": (r1x2-r1x) if None not in (r1x,r1x2) else None,
           "lab01_eth1_tx_bytes": (r1t2-r1t) if None not in (r1t,r1t2) else None,
           "lab02_eth1_rx_bytes": (r2x2-r2x) if None not in (r2x,r2x2) else None,
           "lab02_eth1_tx_bytes": (r2t2-r2t) if None not in (r2t,r2t2) else None,
           "counters_lab01_after": c1_after, "counters_lab02_after": c2_after}
    # NOTE: bytes_per_token_* below are whole-request interface totals
    # divided by generated tokens. They are NOT decode slopes: decode
    # slope requires differencing 1-token vs 64-token requests over
    # 63 additional intervals (see diagnostic.json / analyze_corrected.py).
    rec["bytes_per_token_lab01_tx"] = rec["lab01_eth1_tx_bytes"]//gen if rec["lab01_eth1_tx_bytes"] else None
    rec["bytes_per_token_lab01_rx"] = rec["lab01_eth1_rx_bytes"]//gen if rec["lab01_eth1_rx_bytes"] else None
    print(json.dumps(rec, indent=1)[:1500]); sys.stdout.flush()
    return rec

if __name__ == "__main__":
    cmd = sys.argv[1]
    if cmd == "shape":
        name=sys.argv[2]; rate=sys.argv[3]; delay=float(sys.argv[4])
        print(shape((name, None if rate=="none" else int(rate), delay)))
        print(json.dumps(validate_net()))
    elif cmd == "sample":
        prof=sys.argv[2]; n=int(sys.argv[3]) if len(sys.argv)>3 else 1
        recs=[sample(prof,i) for i in range(n)]
        fn=f"{EV}/samples-{prof}.json"
        with open(fn,"a") as f:
            for r in recs: f.write(json.dumps(r)+"\n")
        with open(fn) as f: allr=[json.loads(l) for l in f if l.strip()]
        same=[r for r in allr if r["profile"]==prof]
        dec=[r["decode_tok_s"] for r in same if r.get("decode_tok_s")]
        print(f"PROFILE {prof} n={len(dec)} decode_tok_s median={statistics.median(dec) if dec else None} range={dec}")
