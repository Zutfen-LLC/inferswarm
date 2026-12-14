# INFERSWARM-358 — Distributed inference bandwidth and latency characterization

Parent #356 · prerequisite #357 via #364 · roadmap #367 · successor #365.
The committed sanitized ledger reproduces all 11 generated files. The raw
private ledger remains outside Git. Historical #354/#357 evidence is unchanged.

## What the two CPU guests showed

On a single Proxmox host, backend sampling preserved more decode speed as
we narrowed the virtual link. At the 100 Mbit/s setting, default sampling
retained 62.0% of its unrestricted opening speed and backend sampling
retained 97.9%. At 50 Mbit/s the figures were 45.4% and 93.4%. Each rate
label describes a configured profile. Receiver goodput is unknown.

- **Startup can outweigh generation.** At the 10 Mbit/s setting, backend
  sampling produced 4.93 tokens/s after a 29.9 s median wait for visible
  content. The high initial return volume warrants investigation in #359.
  This test used one prompt length and cannot establish why those bytes
  crossed the link or whether shorter prompts would reduce them.
- **The 100 Mbit/s backend timings varied sharply.** A082 took 4.132 s
  to first visible content. A083 failed with a connection reset. A084
  took 71.966 s. The median of the two valid attempts was 38.049 s.
  The default median was 4.249 s across three valid attempts.
- **Latency mattered in the backend test.** At configured Gigabit, decode
  dropped 9.8% as measured RTT rose from 0.303 to 5.458 ms. The default
  delayed profile failed calibration. No cross-mode latency comparison
  is available.

These results motivate testing a physical home network in #365. They do
not predict performance on a switch, Wi-Fi, a GPU or a different model.

## Question and method in brief

Lowest configured virtual link rate retaining ≥90% (and ≥95%) of unrestricted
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

| Configured Mbit/s | Default tok/s (valid/attempted) | Backend tok/s (valid/attempted) |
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

## Calibration evidence and rate definitions

The 20 successful calibrations used five seconds of iperf3 in each
direction and 20 pings each way. They recorded zero ping loss and zero
reported TCP retransmits. Three calibration attempts failed. The collector
retained iperf3 `end.sum_sent`. All rate fields, including `achieved_*`
and verified rates in the generated artifacts, describe sender throughput.
Receiver goodput (`end.sum_received`) is unavailable in this package.

| Configured Mbit/s | Sender range across directions, Mbit/s |
|---|---|
| 1000 | 960–962 |
| 500 | 483–484 |
| 250 | 243–244 |
| 100 | 100.0–102.1 |
| 50 | 53.7–54.1 |
| 25 | 26.6–27.7 |
| 10 | 13.8–15.7 |

The discrepancy at 10 Mbit/s remains unexplained. The sender values alone
cannot establish netem overshoot. Unrestricted sender rates spanned
15.6–23.4 Gbit/s. Mean idle RTT without added delay ranged from 0.30 to
0.52 ms. With added delay the backend Gigabit profile recorded 955/957
Mbit/s sender throughput and 5.458 ms mean forward ping RTT. See
`summary.json` and the calibration rows in `sanitized-ledger.jsonl`.

## Headline comparisons (claim ledger, calibration-approved)

- 100 Mbit/s replication: BE 6.491 vs DEF 4.108 tok/s = **+58.0%** at
  the 100 Mbit/s setting (prior pilot +63.2% was calibration-invalid
  configured-rate only; the uplift roughly reproduces).
- Gigabit backend uplift: BE-1000 vs DEF-1000 = **+15.3%** pooled
  (+17.2% against restarted-only DEF-1000 median). Backend sampling still
  helps at Gigabit in this topology.
- Latency (backend only): BE-1000-D5 vs BE-1000 = **−9.8%** decode at
  matched 1000 Mbit/s. Default +5 ms: unavailable (see Limitations).
- Practicality at 25/10 Mbit/s: default decode 1.97/0.97 tok/s with
  13.6 s/31.5 s to first visible content — not interactive. Backend decode
  5.77/4.93 tok/s (87.0%/74.4% retention) but 12.8 s/29.9 s to first visible
  content — generation is usable once started; start-up is not.
- Server prompt time grew from about 1.0–1.1 s unrestricted to about
  29 s at the 10 Mbit/s setting. The server timing does not isolate
  network transfer from processing. The client stream does not directly
  identify the end of prefill.

## Network traffic (incremental, diagnostics)

Matched 1-token/64-token pairs at unrestricted (n=2 each), interface bytes:

- Default: return (worker→coordinator) **995,446 B per decode interval**
  (reproduces #354's 995,492 within 0.005%); forward 55,755 B/interval.
  1-token totals: fwd 2.54 MB, return 31.77 MB.
- Backend: return **1,068 B/interval**; forward **58,022 B/interval**.
  Return traffic fell by about 932×. Forward traffic remained similar
  across modes. The flags and traffic pattern support worker-side
  sampling. NIC counters cannot identify the tensors or establish that
  forward bytes carried sampled tokens. The server log did not identify
  the sampler location at this verbosity.
- A 64-token request typically returned about 94.5 MB by default and
  30.9 MB with backend sampling. The one-token observations include all
  initial request work. Neither their payload nor their dependence on
  prompt length is established. #359 should measure both directly.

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
  Default ran first with descending rates, backend second with ascending
  rates. Reversing the rate order leaves mode confounded with run order.
  Closing drift was −8.6% and −2.6% respectively. These observations do
  not bound variation within either block. The cause of the default
  Gigabit change remains unresolved.
- Both guests used one isolated virtual bridge. Recalibrate physical paths
  separately and collect both iperf3 sender and receiver summaries.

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

- Use the VM results as comparison points only. Measure each physical
  path and the shared uplink with both workers active. Record both ends
  of each transfer, per-hop RTT, retransmits and placement evidence.
- Repeat matched 1/64-token diagnostics by direction and sampler mode.
  Estimate incremental bytes as (B64 − B1) / 63. Measure initial traffic
  separately. Verify output placement and sampler execution independently
  where possible. Keep unresolved payload identities explicit.
- Compare the incremental cost of the second worker. Do not apply the
  observed 9.8% latency penalty as a per-hop constant.

## Reproduction

From the repository root using the committed ledger:
`python3 tools/issue358-bandwidth/analyze358.py --ledger tools/issue358-bandwidth/evidence/sanitized-ledger.jsonl --out /tmp/issue358-replay`
Tests: `python3 -m unittest tests.test_issue358_bandwidth_latency
tests.test_issue357_measurement_harness tests.test_issue354_evidence_correction`
(98 tests: 86 prior + 12 new; regeneration verified byte-identical across
repeated runs). Live collection commands are in
`tools/issue358-bandwidth/README.md` (private addressing via non-committed
config; sanitized placeholders only in this package).
