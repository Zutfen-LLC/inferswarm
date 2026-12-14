# INFERSWARM-358 — Distributed inference bandwidth and latency characterization

Parent #356 · prerequisite #357 via #364 · roadmap #367 · successor #365.
Sanitized, self-contained research package. Raw private ledger retained
outside Git; derived artifacts here regenerate from it with one command
(below). Historical #354/#357 evidence is unchanged.

## Plain-English summary (for someone on ordinary home networking)

We ran one small CPU-only model split across two virtual machines on one
host, and then squeezed the virtual Ethernet link between them down through
the same steps a home network might impose (Gigabit, 500, 250, 100, 50, 25,
10 Mbit/s), with the sampler either on the coordinator ("default") or on the
back-end worker (`-bs`, "backend sampling"). Three findings matter most:

1. **Backend sampling is what makes a slow link survivable.** With default
   sampling every shaped rate lost decode speed; at 100 Mbit/s the worker
   returned only ~62% of unrestricted decode speed, at 25 Mbit/s ~30%, at
   10 Mbit/s ~15% (about 1 token/s). With backend sampling the same link
   held ~98% at 100 Mbit/s, ~93% at 50 Mbit/s, and still ~74% (4.9 tok/s)
   at 10 Mbit/s.
2. **But decode speed is not the whole wait.** The prompt itself has to
   cross the link before the first visible word. At 10 Mbit/s that took
   ~30 seconds in both modes, so a request felt unusable even when backend
   sampling kept generation brisk afterwards. At 100 Mbit/s first visible
   content arrived in ~4.2 s in both modes on clean attempts (backend
   median is distorted by one post-failure stall; see Limitations)
3. **A little extra latency is not free.** Adding 5 ms RTT at Gigabit cost
   backend sampling ~10% decode speed (measured ping 5.46 ms vs 0.30 ms).
   Ordinary LAN/Wi-Fi hops, VPNs or tunnels that add milliseconds will tax
   every token round-trip; the default-sampling +5 ms cell is missing
   (calibration failed closed, see Limitations), so no default-mode latency
   number is claimed.

Practical reading: on a wired home Gigabit LAN, backend sampling buys
~15% over default and loses essentially nothing vs an unshaped virtual
link. On a 100 Mbit/s link (old switch, powerline adapter having a bad
day), backend sampling is the difference between degraded and fine.
Below 50 Mbit/s, start-up (prompt transfer) dominates the wait no matter
what; keep prompts short or keep the traffic local.

## Question and method in brief

Lowest tested Ethernet bandwidth retaining ≥90% (and ≥95%) of unrestricted
distributed decode performance, independently for default and backend
sampling; plus the influence of +5 ms RTT, sampler placement, prompt
processing (prefill) and directional traffic on practical usability.

- Topology: one Proxmox host (pm01), retained guests VM 170 (coordinator:
  llama-server) and VM 171 (RPC worker: ggml-rpc-server), 8 vCPU / 48 GiB
  each, separate management NIC and an isolated data NIC/bridge between
  guests. CPU-only; no GPU; no strata01.
- Model/build: llama.cpp b12969 (`74e7f446…dc050`), Xylolabs Qwen4-35B-A3B
  Q4_K_M rev `a35c2735…`, SHA-256 `f407d44e…a752` (hash-verified in
  preflight; see evidence). Split `-sm layer -ngl 20`, `-t 8 -c 4096
  -b 512 -ub 128`, greedy seed 354, fixed 64 tokens, original arithmetic
  prompt (20 tokens), matched streaming requests. Backend mode adds `-bs`.
- Shaping: guest-local `tc netem rate <R>mbit delay <RTT/2>ms` on data-NIC
  egress in BOTH guests (same mechanism every shaped profile; delay
  omitted at zero added RTT). Bidirectional iperf3 + ping + qdisc-readback
  verification before every profile block, outside timed inference;
  samples reference the latest successful calibration for the identical
  (placement, rate, added-RTT) profile, completed before reservation
  (#357 FIX1/FIX2 invariants preserved; reused `measurement.py` unchanged).
- Frozen plan: default block descending 1000→10, backend block ascending
  10→1000 (mode switch needs a server restart; reversed order
  counterbalances fast-to-slow bias), +5 ms cell immediately after its
  matched 1000 zero-delay cell, unrestricted opening/closing brackets
  (never pooled), one warmup per server lifecycle, matched 1-token/64-token
  diagnostic pairs ×2 per mode at unrestricted. Target 3 valid samples per
  primary cell; all attempts retained.
- Live budget: 120 min from first VM startup (02:35:04Z) through shutdown;
  collection stopped at 70.8 min, VMs verified stopped at 71.2 min.
- Protocol commit `f8a13d68`; collector implementation at collection
  `b9f76bf` (one live fix, see Limitations; analyzer sanitizer fix after
  collection does not affect measurements).

## Primary results (median decode tok/s; n = valid/attempted)

| Profile | Default (cfg→achieved Mbit/s) | BE (cfg→achieved) |
|---|---|---|
| Unrestricted open | 6.627 (3/6*) | 6.630 (3/3) |
| 1000 | 5.851 (6/6*) | 6.746 (3/3) |
| 500 | 5.808 (3/3) | 6.620 (3/3) |
| 250 | 5.278 (3/3) | 6.780 (3/3) |
| 100 | 4.108 (3/3) | 6.491 (2/3) |
| 50 | 3.005 (2/3) | 6.196 (3/3) |
| 25 | 1.966 (3/3) | 5.769 (3/3) |
| 10 | 0.972 (3/3) | 4.935 (3/3) |
| 1000 +5 ms | missing (0/3, cal failed) | 6.084 (3/3) |
| Unrestricted close | 6.057 (3/3) | 6.456 (3/3) |

* DEF-UNR-OPEN attempted=6 includes 3 fail-closed skips from the aborted
first invocation; DEF-1000 valid=6 pools 3 aborted-invocation samples with
3 restarted-invocation samples (restarted-only median 5.754 tok/s,
retention 86.8% vs pooled 88.3% — conclusion unchanged). Full per-condition
table: `results.csv` / `summary.json`.

Retention vs same-mode unrestricted opening (decode):

- Default: 1000: 88.3% · 500: 87.6% · 250: 79.6% · 100: 62.0% ·
  50: 45.4% · 25: 29.7% · 10: 14.7%. Closing drift −8.6%.
- Backend: 1000: 101.7% · 500: 99.8% · 250: 102.3% · 100: 97.9% ·
  50: 93.4% · 25: 87.0% · 10: 74.4%. Closing drift −2.6%.

**Lowest tested rate retaining ≥90%: backend 50 Mbit/s (93.4%);
default: none** (even shaped Gigabit retained only ~88%).
**Lowest ≥95%: backend 100 Mbit/s (97.9%); default: none.**
Selections are among tested rates only — no interpolation. Default
1000-vs-500 retention is nearly flat (88.3 vs 87.6) before falling;
backend 250 (102.3%) slightly exceeds 1000 (101.7%) — nonmonotonic cells
are within small-n spread and are shown, not smoothed.

## Calibration evidence (achieved vs configured)

All profiles calibrated bidirectionally before collection (iperf3 5 s each
direction + ping 20×2; 0% loss and 0 retransmits on every successful
calibration). Achieved (both directions, Mbit/s): 1000→960–962;
500→483–484; 250→243–244; 100→100.0–102.1; 50→53.7–54.1; 25→26.6–27.7;
10→13.8–15.7 (**netem overshoot at 10 Mbit/s is material: the "10" cells
ran at ~14–16 Mbit/s achieved** — read their retention with that caveat);
unrestricted→15.6–23.4 Gbit/s (virtual bridge). Idle RTT at zero added
delay: 0.30–0.52 ms avg. +5 ms profile (backend): achieved 955/957 Mbit/s,
ping avg 5.458 ms (added ≈5.15 ms over the 0.30 ms zero-delay baseline at
the same rate — target met as measured, not assumed). Per-calibration rows
with qdisc readbacks: `summary.json` → `calibrations`; raw rows in
`sanitized-ledger.jsonl` (attempt_kind=calibration).

## Headline comparisons (claim ledger, calibration-approved)

- 100 Mbit/s replication: BE 6.491 vs DEF 4.108 tok/s = **+58.0%** at
  verified achieved ~100 Mbit/s (prior pilot +63.2% was calibration-invalid
  configured-rate only; the uplift roughly reproduces).
- Gigabit backend uplift: BE-1000 vs DEF-1000 = **+15.3%** pooled
  (+17.2% against restarted-only DEF-1000 median). Backend sampling still
  helps at Gigabit in this topology.
- Latency (backend only): BE-1000-D5 vs BE-1000 = **−9.8%** decode at
  matched 1000 Mbit/s. Default +5 ms: unavailable (see Limitations).
- Practicality at 25/10 Mbit/s: default decode 1.97/0.97 tok/s with
  13.6 s/31.5 s to first visible content — not interactive. Backend decode
  5.77/4.93 tok/s (≥87%/74% retention) but 12.8 s/29.9 s to first visible
  content — generation is usable once started; start-up is not.
- Prefill vs decode: server prompt-processing median grows from ~1.0–1.1 s
  unrestricted to ~29 s at configured 10 Mbit/s in both modes (prompt
  traffic ~31–32 MB return fixed cost crosses the shaped link). At low
  rates the wait is prompt-dominated; at ≥250 Mbit/s decode dominates the
  remaining time. (Server `timings.prompt_ms`; in-stream prompt end is
  not observable and is explicit-missing by design.)

## Network traffic (incremental, diagnostics)

Matched 1-token/64-token pairs at unrestricted (n=2 each), interface bytes:

- Default: return (worker→coordinator) **995,446 B per decode interval**
  (reproduces #354's 995,492 within 0.005%); forward 55,755 B/interval.
  1-token totals: fwd 2.54 MB, return 31.77 MB.
- Backend: return **1,068 B/interval**; forward **58,022 B/interval**.
  Backend sampling moves the per-token logits traffic from the return
  direction to a ~58 KB sampled-token forward message — a ~932× reduction
  in return bytes per interval (and the observable signature confirming
  sampler placement on the worker; the server log itself prints no sampler
  line at this verbosity).
- Per-64-token-request totals are rate-independent (default return
  ~94.5 MB, backend return ~30.9 MB at every rate), confirming shaping
  changes speed, not volume. Total request bytes ≠ incremental decode
  bytes; the slope above is the incremental figure. A naive
  bandwidth/bytes-per-token ceiling overpredicts observed low-rate decode
  (synchronous per-token round-trips serialize both directions), so #359
  should not reuse it uncritically.

## Output correctness

All 58 valid samples produced byte-identical content across every rate and
mode (expected answer "85" present in the opening tokens; the remainder is
model continuation under forced 64 tokens / ignore_eos, so the strict
instruction-adherence checker marks "partial" — answer present, exact-text
adherence separate). Token IDs were not available from the streaming
responses (explicit missing reason on every row; token agreement
unverified, exact-text agreement across conditions is the available
check). Decode cross-checked as 1000×(N−1)/predicted_ms (N=64 here);
independently recomputed from raw timings with identical results.

## Limitations and missing data (read before narrating)

- **DEF-1000-D5 missing**: its calibration failed closed on a transient
  ssh timeout applying shaping (CAL028); the 3 samples were retained as
  skipped/failed, never executed. No default-mode latency claim is made.
- **Aborted first invocation** (fq_codel default qdisc initially rejected
  as "shaped"): 3 DEF-1000 valid samples pooled with the restarted triple
  (disclosed above); DEF-UNR-OPEN attempted count includes 3 fail-closed
  skips. No samples were deleted or retroactively reclassified.
- **Two connection-reset failures** (DEF-50 A045, BE-100 A083), each
  followed by an attempt with normal decode/prompt times but a ~70 s
  first-visible stall (DEF-50 A046: 77.2 s; BE-100 A084: 72.0 s). Their
  cell first-visible/completion medians (n=2) are dominated by this
  post-failure stall; decode medians are unaffected. Per-attempt rows are
  in the ledger.
- **Boot anomaly**: both guests booted with a wedged virtio TX path
  (RX healthy, TX ~silent; no kernel errors). Guest-local link bounce
  remediated before collection; recorded in the private infra log.
  Root cause undetermined.
- Small n (target 3/cell; two cells n=2 valid). Ratios carry no CI.
  Opening/closing drift (−8.6% default, −2.6% backend) bounds run-to-run
  drift; default-mode shaping penalties near Gigabit (~12%) exceed drift
  but the mechanism (netem pacing vs virtual-link artifact) is unresolved.
- Shaping is guest-egress netem on one isolated virtual bridge — not
  physical NIC/switch/Ethernet behaviour, and at configured 10 Mbit/s the
  achieved rate overshot to ~14–16 Mbit/s. Do not transfer thresholds to
  physical links, GPUs or larger models without recalibration (#365).
- SSE delivery times are collector receipt times, not physical display
  timing or guaranteed per-token timing; content-event gaps may coalesce
  or split tokens. Host per-VM physical storage attribution unsupported
  (guest counters only). Guest swap stayed 0 before every attempt;
  host swap was pre-full (7/7 GiB) before startup and unchanged in kind.

## Citizens of Tech handoff

No footage was recorded — nothing is fabricated. Pickup list
(`cot-index.md`): capture fresh matched 100 Mbit/s runs (representative
median-selected attempts DEF-100 = …A042, 4.108 tok/s; BE-100 = …A082,
6.418 tok/s) uninterrupted from before Enter through completion, waits
intact, priming/server-load logged separately; optionally unrestricted and
10 Mbit/s pairs for both modes.

Viewer reproduction exercise (worked example): pick median-selected
DEF-100 attempt A042 — ledger first-visible 4.19 s, completion 19.20 s,
server prompt processing 3.86 s, decode 4.108 tok/s. Stopwatch from Enter:
first visible content should appear at ≈4.2 s (the 3.9 s prompt processing precedes it; the
answer "85" is in the first tokens), completion at ≈19.2 s, with visible
stalls up to ~0.5 s between content events. Matched BE-100 A082:
first-visible 4.13 s, completion 13.70 s, decode 6.418 tok/s — same start,
~5.5 s sooner finish. If your timings differ by more than ~1 s on
equivalent hardware, check achieved link rate and sampler placement first.

## #365 handoff (Qwen3.8-Flash-Next heterogeneous study)

- Defensible Gigabit assumptions: backend sampling at ~960 Mbit/s achieved
  retained ≥100% of its own unrestricted opening here and beat default by
  ~15%; default sampling lost ~12% merely from shaped-Gigabit netem —
  recalibrate the physical path and do not assume shaped-virtual equals
  physical.
- Sampler placement: `-bs` effect is observable as the return-traffic
  collapse (~995 KB → ~1 KB per decode interval). Verify placement by
  traffic signature + flags, not log lines (none printed at this verbosity).
- Instrumentation: reuse collect358/analyze358 shape — per-profile
  bidirectional calibration with prior-reference attribution, qdisc
  readback, achieved-rate reporting (watch low-rate netem overshoot),
  1/64-token diagnostics per mode, server prompt_ms separate from
  first-visible, explicit missing reasons, fail-closed on calibration.
- Latency sensitivity: +5 ms RTT at Gigabit cost backend decode ~10%
  (one mode measured; default-mode cell missing). Budget RTT explicitly
  for strata01→worker paths.
- Traffic hypotheses to revalidate: B(N)=B1+(N−1)D per direction/mode with
  D from diagnostics; fixed prompt return ~31–32 MB (default) / ~30.8 MB
  (backend) for this 20-token prompt dominates low-rate start-up.
- Unknowns for Qwen3.8: everything model-specific — per-token byte volumes
  for a different architecture/placement, GPU coordinator RTT coupling,
  whether output projection stays local, and physical-Gigabit contention
  with two workers sharing an uplink. Treat VM curves as reference only.

## Reproduction

Offline (from the raw private ledger):
`python3 tools/issue358-bandwidth/analyze358.py --ledger <attempt-ledger.jsonl> --out <outdir>`
Tests: `python3 -m unittest tests.test_issue358_bandwidth_latency
tests.test_issue357_measurement_harness tests.test_issue354_evidence_correction`
(98 tests: 86 prior + 12 new; regeneration verified byte-identical across
repeated runs). Live collection commands are in
`tools/issue358-bandwidth/README.md` (private addressing via non-committed
config; sanitized placeholders only in this package).
