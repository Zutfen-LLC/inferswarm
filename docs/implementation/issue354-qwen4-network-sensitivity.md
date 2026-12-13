# Issue #354 — Qwen4-35B-A3B Q4_K_M two-node CPU network sensitivity

Status: completed bounded experiment (120-minute budget), upstream-backend
label applies (see Runtime). Evidence in `tools/issue354-evidence/`.
Issue left open; this branch is a draft PR for maintainer review. No merge intended by the author.

## Correction notice (offline, INFERSWARM-354-EVIDENCE-FIX1)

This report was corrected by offline analysis only. The original experiment
was not rerun: no VM startup, provisioning, inference, runtime or network
change, or model download was performed for the correction. Original
per-sample source observations (`samples-*.json`) are preserved
byte-for-byte (verified against the retained evidence checksums and the
committed `SHA256SUMS` manifest); every derived value, graph, table, model
estimate, and claim below was regenerated from those raw records plus the
recovered diagnostic/calibration records described under
[Evidence provenance](#evidence-provenance). Superseded original values
remain in git history and in the claim ledger (`C-PAYLOAD-ORIGINAL`,
`U-*` claims) as history, not as current truth.

Corrections in substance:

- **Decode timing (F01).** The original harness computed
  `decode_tok_s = predicted_n / predicted_ms`. Upstream llama.cpp b12969
  defines `predicted_ms` over `predicted_n - 1` decode steps (the first
  token comes from prompt-batch logits; `n_gen_steps() = n_gen - 1` in
  `tools/server/server-common.h`, emitted as `predicted_per_second` in
  `tools/server/server-common.cpp`). The legacy formula overstates decode
  by exactly 64/63 for these 64-token requests. All decode rates below use
  upstream `predicted_per_second`, independently cross-checked as
  `(predicted_n - 1) / (predicted_ms/1000)` for every one of the 32 samples
  (maximum absolute discrepancy below 1e-12 tok/s). Raw `timings` fields
  are preserved unchanged in every sample; the harness now records the
  corrected primary metric, the (n−1) cross-check, and the legacy value
  under an explicitly defective name for regression proof.
- **Matched controls (F02).** Latency is compared N3 vs **N1** (equal
  configured 1000 Mbps), not vs unshaped N0. Backend sampling is compared
  **N2BS vs N2** at 100 Mbps. Unrestricted comparisons are reported
  separately and never described as recovery of unrestricted
  backend-sampled throughput.
- **Payload provenance (F03).** The 1-token diagnostic pairs were not saved
  as files during the original run. They were recovered verbatim from
  contemporaneous session tool output and committed, sanitized and
  labeled, in `diagnostic.json`. One published slope (995,650 B/token) is
  not exactly reproducible from its own recovered pair (correct value
  995,491.81 B/token, difference 0.016%); see below.
- **Memory/correctness (F04).** MEM24WARM is included explicitly; 24 GiB
  results are reported chronologically per configuration. Unsupported
  steady-state/residency claims are withdrawn.
- **Episode evidence (F05).** `attempt-ledger.jsonl` (36 attempts: 32
  samples + 4 diagnostics, stable IDs `I354-A001…`), `claim-ledger.json`,
  `chart-data.json`, `campaign-manifest.json`, `network-calibration.json`,
  deterministic regeneration scripts, and a sanitized `SHA256SUMS` manifest
  accompany this report. Historical instrumentation gaps are audited
  explicitly and not retroactively filled.
- **Diagnostic intercept semantics (F06).** N generated tokens contain
  N−1 subsequent decode intervals. Traffic is now expressed as
  `B(N) = B1 + (N−1)·D` with `D = (B64 − B1)/63` per additional decode
  interval (valid values preserved: default return D 995,491.81 B,
  backend-sampled return D 1,307.14 B, 761.6× reduction). B1 is the
  observed one-token request total. The former prefill-intercept
  attribution (B1−D) is retained only as a clearly labeled mathematical
  extrapolation to zero generated tokens; it is not an independent
  measurement of prefill traffic, and no claim that isolated prefill
  traffic is identical under both sampling modes is made. Measured
  prompt-processing throughput (`prompt_per_second`) is reported
  separately from inferred traffic composition.
- **Claim-ledger statistical integrity (F07).** Every numerical claim
  is generated from retained observations by `analyze_corrected.py`;
  hardcoded narrative values were removed. Median/range appear only
  for genuine per-condition distributions; derived comparisons are
  point estimates with explicit per-condition statistics; inapplicable
  pooled statistics are null with a stated reason. In particular the
  24 GiB results are per-configuration chronologies with warmups kept
  separate (no pooled median across the six-attempt chronological
  comparison), and no point estimate is duplicated as an observed
  range. Regression tests (including a source-mutation regeneration
  test) guard these properties; F01–F05 corrections are unchanged.

## Question

Can two CPU-only VMs run the same Qwen4-35B-A3B Q4_K_M request correctly, and
does reducing bandwidth or adding round-trip delay materially change prefill
or decode? Which tensors actually cross the link, and where do embedding,
final layers, output projection and sampling live?

## Setup (frozen before timing)

- InferSwarm main at dispatch: `1b44cc0e98a1147fb7532068316501c5fbe47037` (unchanged at completion).
- Historical context inspected: #301/#304 CPU/RPC material in `docs/implementation/`
  (GPU-oriented paths); #57 boundary evidence. No reusable CPU-RPC runner was
  adopted; the stock upstream llama.cpp RPC path was used directly.
- Runtime: upstream llama.cpp `b12969`, commit
  `74e7f44650e264c311e777cd894e24f9847dc050`, built CPU-only + RPC
  (`GGML_RPC=ON`, `GGML_NATIVE=ON`, RDMA off) inside each guest.
  Binary SHA-256 (identical on both guests): llama-server
  `7d9bc975261b05d8e3c7f318aa5ebcdf91627a684f71f6bbe20d003864c81d78`,
  ggml-rpc-server `eafae0868fb76ed5b273723db02123496f986437f5242fff1c827331f295052b`,
  llama-cli `d86c8feb03c4a2d4eba5041e5b8a7ce042e0d3d8ec846be272bc7368923643b3`.
  This revision is used because the pinned InferSwarm runtime predates Qwen4
  support; the model README requires b12969+ (`qwen4exp` arch, `--ple`).
  InferSwarm runtime pins were not modified.
- Model: `Xylolabs/Qwen4-35B-A3B-GGUF` revision
  `a35c2735aae6bc52f038dd1cbc33aa417c596224`,
  `Qwen4-35B-A3B-Q4_K_M.gguf`, 35,173,707,360 bytes, SHA-256
  `f407d44ed39ee70442c97ca9b37d7f6594427562114ac562631562214367a752`
  (matches published MANIFEST; verified on both guests after a single
  download on the worker guest and a host-local copy to the main guest).
  GGUF geometry read from header: arch `qwen4exp`, 40 blocks,
  embedding_length 2048, 256 experts, context_length 1048576, n_vocab 248320
  (server log). Text-only execution; no mmproj, no MTP/speculative decoding.
- Host: existing Proxmox host, 2× Intel Xeon Silver 4210R (40 threads total),
  377 GiB RAM class. Two temporary Debian 13 guests on the same host:
  8 vCPU (`cpu: host`, AVX-512F/BW/CD/DQ/VL + VNNI visible in guest),
  48 GiB fixed RAM (24 GiB in phase 8), 100 GB thin disk, virtio-scsi, no GPU/passthrough.
  Guest-local CPU flags confirmed identical on both.
- Network: separate management NIC (existing LAN bridge, SSH access) and a
  second virtio NIC on a new runtime-only, port-less bridge (host-local,
  no physical port, no route to LAN/WAN). RPC listener bound only to the
  data-net address (port 50052). Shaping applied exclusively inside guests
  on the data NIC egress (`tc tbf` for rate-only profiles, `netem` for the
  delay profile), never on shared host bridges. Per-profile achieved
  bidirectional rates and ping RTTs are in `network-calibration.json`
  (recovered from contemporaneous validation output; not saved as files
  during the original run). Unshaped data-net baseline: 22.1/21.1 Gbps and
  RTT 0.27 ms avg (N0 validation) — i.e. the vNIC/bridge itself imposes no
  meaningful cap at these rates.
- Frozen workload: raw completion (no chat template), prompt
  `What is 37 + 48? Answer with only the resulting number, nothing else.`
  (20 prompt tokens), greedy (temperature 0, seed 354), `ignore_eos`,
  `cache_prompt=false`, max_tokens 64, single outstanding request,
  `stream=false`, `-c 4096 -b 512 -ub 128`, 8 threads per guest. Load time
  measured separately (B0 local 55 s; B1 split 86 s) and excluded from
  inference timings. One warmup completion preceded timed samples for each
  server configuration. Correctness: exact generated-text equality (see
  [Memory and correctness](#memory-and-correctness)).

## Placement (split mode `layer`, `-ngl 20` of 40 layers)

Pinned upstream source (`src/llama-model.cpp`, `get_layer_buft_list` /
`dev_output = get_layer_buft_list(n_layer_all)`): the input layer (token
embedding) is always assigned to the main CPU device; transformer layers go
to devices by split; the output layer falls to the last device in the split.
With devices = [RPC worker]:

- lab01 (main, CPU): embedding ("input layer"), layers 0–20,
  sampler (default configuration).
- lab02 (RPC worker): layers 21–39 and the output projection.
- Load buffers corroborate: lab01 CPU_Mapped ≈10.99 GiB + CPU_REPACK
  4.90 GiB; lab02 RPC0 buffer 11.40 GiB.
- Backend sampling (`-bs`, `common/arg.cpp`; samplers registered into the
  context graph in `common/common.cpp`; greedy argmax graph in
  `src/llama-sampler.cpp`) relocates sampling into the graph on the output
  device, so only the sampled result need return.

Tensor-identity wording follows #354's prohibition: interface-counter
volume alone does not identify a tensor. Placement above is source-derived;
traffic sizes below are measured; their combination supports, but does not
by itself prove, which tensors cross the link (claim `C-PLACEMENT`,
classification INFERRED).

## Evidence provenance

| Artifact | Origin | Label |
|---|---|---|
| `samples-*.json` (32 attempts, 15 profiles) | Retained evidence files, SHA256SUMS verified; committed byte-for-byte unchanged | MEASURED source |
| `diagnostic.json` (1-token and 64-token pairs, CPU-sampled and `-bs`) | Recovered verbatim from contemporaneous session terminal output (message ids recorded in file); not present in retained evidence files | MEASURED totals, recovered; reconstruction labeled |
| `network-calibration.json` (iperf3 + ping per shaped profile) | Recovered from contemporaneous `validate_net` session output (message ids recorded); phase-8/BS0 entries null (not recorded) | MEASURED, recovered; gaps null |
| `campaign-manifest.json` | Post-hoc reconstruction from retained logs + session output + issue text; no original manifest file existed | Reconstructed, sources per field |
| `attempt-ledger.jsonl`, `summary-corrected.json`, `claim-ledger.json`, `chart-data.json`, graphs | Deterministically regenerated offline by `analyze_corrected.py` / `make_graphs_corrected.py` | DERIVED / ESTIMATED per claim ledger |
| `SHA256SUMS` | Sanitized manifest over committed evidence files (regenerated; excludes itself) | Integrity record |

Diagnostic selection: exactly one 1-vs-64 pair per sampling mode exists in
the recovered record, so there was no set of diagnostic replicates to
cherry-pick from. Each diagnostic 64-token total also agrees with the
steady-state 64-token sample totals for the same mode (CPU-sampled lab01 rx
94,485,558 vs steady ≈94.48M; backend-sampled lab01 rx 30,858,078 within the
N2BS steady range 30,853,038–30,853,806 plus first-request variation), which
corroborates — but does not replace — the single-pair slope.

## What crosses the link (interface counters; slopes from diagnostic pairs)

Model: `B(N) = B1 + (N − 1) × D`, where `D = (B64 − B1) / 63` is the
traffic per additional decode interval — N generated tokens contain
N−1 subsequent decode intervals, and the 1-token request already
contains prompt processing and first-token production. B1 is the
observed one-token request total, including prompt processing,
first-token production, request overhead and any other unresolved
fixed traffic. The quantity `B1 − D` is the algebraic extrapolation
of this line to zero generated tokens: a mathematical extrapolation
only, not an independent measurement of prefill traffic, with no
independently established phase attribution. It is retained below
only under that label. All figures are data-NIC interface counters
(Ethernet/IP/TCP/RPC overhead included), not application payload
alone. Forward direction is lab01→lab02; return is lab02→lab01.

| Mode | Direction | B1 observed 1-token total (B) | D per additional decode interval (B) | Zero-token extrapolated intercept B1−D (B) |
|---|---|---|---|---|
| CPU-sampled (default) | lab01 → lab02 | 2,535,901 | 56,001.94 | 2,479,899.06 |
| CPU-sampled (default) | lab02 → lab01 | 31,769,574 | 995,491.81 | 30,774,082.19 |
| Backend-sampled (`-bs`) | lab01 → lab02 | 2,568,993 | 58,195.35 | 2,510,797.65 |
| Backend-sampled (`-bs`) | lab02 → lab01 | 30,775,728 | 1,307.14 | 30,774,420.86 |

Reconstruction check: `B1 + (64 − 1)·D` reproduces each observed
64-token total, and `B1 + (1 − 1)·D = B1` is the observed one-token
total (regression-tested for both modes and directions).

- Return-slope reduction: 995,491.81 / 1,307.14 = **761.6× (≈762×)**.
- One FP32 vocab vector is 248,320 × 4 = 993,280 B. The CPU-sampled return
  slope exceeds it by 2,211.81 B (0.223%) — consistent with one
  full-vocabulary FP32 logits-sized transfer per decode step plus overhead,
  with output projection on the worker and CPU-side sampling by default
  (source placement, claim `C-PLACEMENT`). This is an inference supported
  by source + size agreement, not a counter-volume identification.
- Superseded original arithmetic: the original report published a return
  D of 995,650 B per additional decode interval and a zero-token
  extrapolated intercept of 30,773,924 B. From the recovered pair those
  are (94,485,558 − 31,769,574)/63 = 995,491.81 B and
  31,769,574 − 995,491.81 = 30,774,082.19 B. The published pair is off by
  158.19 B (0.016%) — likely a mental-arithmetic slip in the original
  analysis. Conclusions are unaffected; narration must use the corrected
  derived values.
- Forward decode traffic (56,002 B/token CPU-sampled; 58,195 B/token
  backend-sampled) is ~7× a single 2048-wide FP32 hidden vector (8,192 B).
  Exact per-tensor attribution of the forward and prefill streams was not
  resolved (would need RPC-level tracing); numbers above are interface
  totals. Note the forward slope is slightly *higher* under `-bs` in this
  single diagnostic pair; treat the difference as single-pair variation,
  not a `-bs` forward-traffic effect.
- The observed one-token return total B1 is large (≈31 logits-sized
  vectors) in both modes (31,769,574 B CPU-sampled; 30,775,728 B
  backend-sampled). Its composition — prompt processing, first-token
  production, request overhead, and any other fixed traffic — is
  unresolved, and no claim that isolated prefill
  traffic is identical under both sampling modes is made: the extrapolated intercepts being numerically
  close does not establish that. Separately, measured prompt-processing
  throughput (`prompt_per_second`) collapses at 100/25 Mbps (below),
  which is a throughput measurement, not an inferred traffic
  composition.
- No model weights move in steady-state decode (weights load to the owning
  side at startup). KV state stays with its layer devices.
- First-request traffic anomalies (retained, mechanism unresolved):
  `WARMUP` lab01 tx 169,379,952 B vs ≈6.1M steady; first recorded samples
  after a server (re)load show lab01 rx ≈31.8M B above steady in three
  cases (N0 first recorded sample 126,325,990 vs ≈94.48M; MEM24B1 first
  126,324,064 vs 94,477,162; BS0 62,690,926 vs ≈30.85M backend-sampled
  steady) — roughly one one-token-request-sized extra transfer on the first
  request after load. N4's first sample (after no-bs relaunch + 25 Mbps
  shaping) shows lab01 tx 178,689,821 B, prompt_ms 56,934 ms vs ≈12,430 ms
  subsequently. All anomalous samples are retained in the ledger and in
  medians; none was excluded.

## Corrected decode results (upstream predicted_per_second)

Denominator discipline follows #354: retention percentages use the opening
unrestricted split median (N0); the closing bracket repeat (N0R) is shown
separately to expose drift and is never pooled into the baseline. Warmups
and singletons are never pooled into timed profiles.

| Profile | Condition | n | Decode tok/s median [range] | % of N0 | Prompt tok/s median | Wall s median |
|---|---|---|---|---|---|---|
| B0 | single-VM local, 48 GiB | 3 | 5.9032 [5.4699–5.9275] | — | 13.2751 | 12.781 |
| N0 | split unshaped (opening) | 3 | 6.5821 [6.4532–7.2895] | 100 | 16.9394 | 11.124 |
| N0R | split unshaped (closing bracket) | 2 | 6.5963 [6.3398–6.8529] | 100.216 | 16.7570 | 10.790 |
| N1 | split 1000 Mbps tbf | 3 | 6.5382 [6.3286–6.6227] | 99.333 | 15.0925 | 10.957 |
| N2 | split 100 Mbps tbf | 3 | 4.6319 [4.6147–4.8006] | 70.372 | 5.1333 | 17.520 |
| N4 | split 25 Mbps tbf | 3 | 2.1564 [1.5696–2.1691] | 32.762 | 1.6043 | 52.478 |
| N2BS | split 100 Mbps tbf, `-bs` | 3 | 7.4304 [7.3049–7.4337] | (112.887)* | 5.1469 | 12.453 |
| BS0 | split unshaped, `-bs` singleton | 1 | 5.1940 | 78.904* | 4.3452 | 17.094 |
| WARMUP | split first after load | 1 | 6.3485 | — | 10.4132 | 11.861 |
| WARMUPBS | `-bs` first after relaunch | 1 | 6.1476 | — | 6.3398 | 13.420 |

\* Cross-condition percentages vs CPU-sampled N0 are reported separately
(see [Phase 7](#phase-7--one-bounded-optimization-backend-sampling-bs));
they are not a recovery claim. Full-precision medians, per-attempt values,
IDs, and ranges are in `summary-corrected.json` / `attempt-ledger.jsonl`.

Measured prompt-processing throughput (upstream `prompt_per_second`,
median): unshaped/shaped-1Gbps ≈15–17 tok/s, 100 Mbps ≈5.13 tok/s,
25 Mbps ≈1.60 tok/s. Backend sampling does not materially change
measured prompt-processing throughput at 100 Mbps (N2 5.1333 vs N2BS
5.1469 tok/s). That is a throughput measurement reported separately
from inferred traffic composition; it does not establish identical
isolated prefill traffic under both sampling modes. Prompt processing
here is server `prompt_ms` over 20 prompt tokens; it is not
first-observed-output latency (streaming was off).

### Bandwidth model

Serial-transfer model `token_time = c + B × 8 / achieved_rate`, least-squares
fit on the N4/N2/N1 medians at achieved mean rates (24.7, 97.3, 960.4 Mbps):
**c = 140.07 ms, B = 994,966 B**. Fitted B agrees with the diagnostic return
slope (995,492 B) within 0.06%. Residuals (measured vs predicted):
N1 −3.00%, N2 +2.77%, N4 −0.30% (some transfer/compute overlap is absorbed
into c).

- *Tested* rates at/above 90% of N0 (≥5.9239 tok/s): 1000 Mbps configured
  (960.4 Mbps achieved, 99.333% of N0). 100 Mbps (70.372%) and 25 Mbps
  (32.762%) are below.
- *Estimated* 90% threshold (interpolation of the fitted model):
  **≈277 Mbps**. This is a model interpolation between tested 100 and
  1000 Mbps, not a tested rate. Sensitivity: fixing B at the diagnostic
  slope with c taken from the N0 token time gives ≈472 Mbps; the range
  reflects model-form uncertainty, and narration must present 277 Mbps as
  estimated with that caveat (claim `C-BW-MODEL`).

## Latency sensitivity (matched control: N1 vs N3 at 1000 Mbps)

| Profile | qdisc | Achieved Mbps (L1→L2 / L2→L1) | Measured RTT avg | Decode tok/s median |
|---|---|---|---|---|
| N1 | tbf 1000mbit, no added delay | 960.4 / 960.4 | 0.225 ms | 6.5382 [6.3286–6.6227] |
| N3 | netem delay 2.5 ms/dir, rate 1000mbit | 956.8 / 955.4 | 5.390 ms | 6.3447 [6.1355–6.3608] |

Matched decode penalty: **2.959%**. Median token-time difference:
**4.664 ms** (157.612 − 152.948 ms/token). Measured RTT difference is
5.165 ms. The token-time difference is of round-trip scale, but the qdisc
implementations differ (tbf vs netem), achieved rates differ slightly, and
no RPC tracing exists — so no exact serial RPC dependency count is claimed
(original "≈1 serial RTT/token" wording is withdrawn as an exact claim;
claim `U-SERIAL-COUNT`). Bandwidth (logits serialization) remains the
dominant term until ≥1 Gbps in this dataset.

## Phase 7 — one bounded optimization: backend sampling (`-bs`)

Existing upstream option relocates sampling into the graph on the output
device (lab02); only the sampled token returns.

- Decode return traffic: 995,491.81 → 1,307.14 B/token (761.6× reduction,
  single diagnostic pair per mode).
- Matched 100 Mbps (N2BS vs N2, both tbf): decode **4.6319 → 7.4304 tok/s
  (+60.416%)**; median wall time **17.520 → 12.453 s (−28.921%)**; prefill
  essentially unchanged (5.1333 vs 5.1469 tok/s).
- Separate unrestricted reporting: N2BS (112.887% of CPU-sampled N0) must
  not be narrated as recovery of unrestricted backend-sampled throughput.
  The only unrestricted `-bs` observation is the BS0 singleton at
  5.1940 tok/s (78.904% of N0), a first-request-anomaly profile retained as
  exploratory (claim `U-BS-RECOVERY`). No unrestricted `-bs` triple exists.
- Output text identical to B0 reference in all `-bs` samples (see
  correctness below).

## Phase 8 — 24 GiB per VM (chronological; configurations never pooled)

Both guests resized 48 → 24 GiB, rebooted, workloads rerun unshaped.
Warmup/singleton attempts are listed explicitly, not silently excluded and
not counted as steady-state timed samples:

| Configuration | Attempt (chronological) | Decode tok/s | Prompt tok/s | Wall s |
|---|---|---|---|---|
| Split 2×24 GiB | MEM24WARM (warmup, singleton, first after reload) | 2.2391 | 1.4405 | 42.233 |
| Split 2×24 GiB | MEM24B1 #1 | 6.3841 | 17.8958 | 11.099 |
| Split 2×24 GiB | MEM24B1 #2 | 6.3742 | 19.5061 | 10.914 |
| Single-VM 24 GiB | MEM24B0WARM (warmup, singleton, first request) | 1.1191 | 1.1126 | 74.322 |
| Single-VM 24 GiB | MEM24B0 #1 | 3.6907 | 2.2584 | 26.132 |
| Single-VM 24 GiB | MEM24B0 #2 | 6.6147 | 11.8591 | 11.320 |

What this establishes (measured feasibility only): both configurations
executed the frozen workload inside 24 GiB guests. The split's first
request was *not* full-speed (MEM24WARM 2.2391 tok/s), contradicting the
original "immediately at full speed" wording, which is withdrawn — as are
claims of absent cache churn, sustained single-VM steady state, and proven
residency stability (`U-MEM24-STEADY`). The single-VM model file
(35.17 GB) exceeds guest RAM, so its execution necessarily involves
file-backed mappings / guest page cache; per-attempt VmRSS/VmHWM, memory
pressure, and swap_used_mb=0 are recorded in the ledger, but guest cache,
file-backed mappings, and possible host caching cannot be separated in
this data. Only two post-warmup samples per configuration exist; no
sustained-duration conclusion is drawn. Artifact size alone does not imply
infeasibility — that narrow point stands.

## Memory and correctness

- All **32** committed 64-token contents (15 profile groups including
  reference B0×3 and warmups WARMUP/WARMUPBS/MEM24WARM/MEM24B0WARM) are
  byte-identical to one another (175 chars each).
- Stripped content begins with `85`, then continues with additional
  generated material (further arithmetic prompts/answers). Three distinct
  checks must not be conflated: (a) arithmetic-answer presence — yes, `85`
  is the first non-whitespace content; (b) instruction adherence
  ("only the resulting number, nothing else") — **not** established, the
  output continues past the answer; (c) exact output agreement — yes,
  byte-identical content text across all 32 samples for this greedy
  workload. Token-ID equivalence is **unverified**: no token IDs were
  recorded (`U-TOKENID`).
- Profile counts reconcile explicitly in the ledger: B0 3, WARMUP 1, N0 3,
  N1 3, N2 3, N3 3, N0R 2, WARMUPBS 1, BS0 1, N2BS 3, N4 3, MEM24WARM 1,
  MEM24B1 2, MEM24B0WARM 1, MEM24B0 2 = 32, plus 4 diagnostic completions
  (36 ledger attempts). The original "14/14 profile groups" wording
  undercounted the warmup-inclusive groups (15).

## Episode 001 evidence audit (historical gaps, not retroactively filled)

Derived from the original harness (`tools/issue354-evidence/harness.py`,
corrected copy committed) and retained records:

- **Harness clocks.** Original `completion()` used `time.time()` (wall
  clock) for `wall_s`; server-side `prompt_ms`/`predicted_ms` use upstream
  internal timers. Wall medians above are controller wall-clock including
  HTTP overhead. The corrected harness uses `time.monotonic()` for future
  runs; historical `wall_s` values are preserved as recorded. Guest
  monotonic clocks were never recorded; no cross-guest clock subtraction
  was performed.
- **Nonstreaming.** `stream=false`: first-observed-output/TTFT does not
  exist in the data (`U-FIRSTOUTPUT`). Prompt tok/s is prompt-processing
  rate only.
- **Page faults.** The original harness grepped `/proc/PID/stat` for
  literal `pgfault|pgmajfault`; stat fields are unnamed numerics
  (10=minflt, 12=majflt), so no fault values exist in any sample
  (`U-CPU-FAULTS`). Corrected harness parses stat fields numerically for
  future runs. CPU utilization per attempt was never snapshotted.
- **Memory.** VmRSS/VmHWM, `/proc/pressure/memory` "some" line, and
  swap_used_mb *were* captured after each attempt and are parsed into the
  ledger. Guests had no swap configured (swap_used_mb=0 throughout).
- **Bandwidth/RTT.** Per-profile validation (iperf3 both directions +
  ping) was run before each shaped profile and recovered into
  `network-calibration.json`. BS0/WARMUP/WARMUPBS and all phase-8 profiles
  have null calibration (not recorded) — null, not zero.
- **Order.** Planned order and actual order (from sample timestamps and
  launch records) are in `campaign-manifest.json`. Deviations: N0 sampled
  once before its re-validation; the harness appended a second N0 batch
  restarting `idx` at 0 (duplicate source idx values 0,0,1 — ledger
  assigns stable IDs and per-profile ordinals by timestamp, preserving
  source idx verbatim); BS0 singleton preceded the `-bs` diagnostic pair;
  N4 needed a no-bs relaunch. Slow/anomalous samples (N4 first, BS0,
  first-request traffic) are all retained.
- **Instrumentation overhead.** Counter snapshots over SSH bracket each
  request in the harness `sample()` path; the diagnostic scripts used
  leaner counter reads. Overhead was not separately measured — recorded
  as a limitation, not estimated after the fact. Link calibration traffic
  (iperf3/ping) was kept outside timed inference windows by running
  `validate_net` before sampling, but no idle-traffic baseline was taken
  inside sample windows.
- **Missing records.** No contemporaneous manifest, append-only event log,
  or per-attempt ledger was saved originally; reconstructed artifacts are
  labeled as such. Original launch/build/setup logs were retained as files
  (checksummed) but are not all committed to this repo because they contain
  guest IP/MAC/IPv6/SSH-key material; sanitized substance (identities,
  digests, geometry, topology roles) is in `campaign-manifest.json`.
  Sanitized committed files were scanned for addresses/keys/MACs before
  commit (see validation in the correction summary on #354).

## Answers

1. Primarily bandwidth-sensitive below ~1 Gbps (via serial FP32
   logits-sized return under CPU sampling), compute-bound at/above
   1 Gbps in this dataset; added RTT is a minor term (matched penalty
   2.959% for +5 ms RTT at 1000 Mbps). Measured prompt-processing
   throughput collapses at ≤100 Mbps regardless of sampling placement.
2. ≥90% of unrestricted (N0) decode: 1000 Mbps configured is the lowest
   *tested* rate meeting it (99.333%); model-*estimated* threshold
   ≈277 Mbps (interpolation, sensitivity ≈472 Mbps under an alternative
   fixed-slope parameterization). With backend sampling, the matched
   100 Mbps decode median exceeds the CPU-sampled unrestricted median in
   this dataset — stated separately, not as unrestricted `-bs` recovery.
3. Most promising low-bandwidth optimization: keep sampling on the output
   device (existing `-bs` backend sampling) — 761.6× less decode return
   traffic in the diagnostic pair, +60.416% matched decode at 100 Mbps,
   zero protocol work, already upstream.
4. Capacity advantage at 24 GiB: none established for feasibility (both
   split and single-VM executed the workload), and no steady-state/
   residency-stability advantage is established either (withdrawn claims).
   Warmup behavior differs by configuration (see chronology); sustained
   behavior was not characterized.
5. Rebuilding physical GPU nodes: not justified by this evidence. On CPU
   the dominant term was a removable software placement (logits-sized
   return under CPU sampling), fixed by an existing flag. A GPU rebuild
   decision needs GPU-side output/sampling placement measurement, which
   this experiment does not provide.
6. Compelling Episode 001 observations: (a) a 35B MoE answering
   byte-identically (content text) across two cheap CPU VMs; (b) the
   ~1 MB/token return slope — CPU-sampled decode falls to 70.372% at
   100 Mbps and 32.762% at 25 Mbps while matched +5 ms RTT costs 2.959%;
   (c) one existing flag (`-bs`) cutting return slope 761.6× in the
   diagnostic pair and improving matched 100 Mbps decode by 60.416%;
   (d) a 35.17 GB model file executing inside a 24 GiB single VM (after a
   slow warmup) via file-backed execution.

## Limitations

- Short prompt (20 tok) and 64-token greedy decode; long-context KV
  pressure, batching/serving concurrency, and prefill-dominated workloads
  not characterized. Composition of the one-token request total (B1)
  unresolved.
- Single host, single CPU type (Xeon Silver 4210R, AVX-512), two guests
  sharing one host's memory bandwidth; physical-core pinning was not
  enforced (vCPU placement at host discretion, host otherwise idle:
  load ≈3–5 on 40 threads). Same-host CPU contention and emulated
  networking are limitations for any physical-LAN extrapolation.
- Diagnostic D values rest on a single pair per mode (n=1 pair);
  forward and prompt-phase tensor composition unresolved; no RPC-level
  tracing. The zero-token extrapolated intercept is not a measurement.
- CPU tok/s numbers do not generalize to GPU backends (different compute,
  transfer overlap, and device topology); the portable findings are the
  placement/traffic structure and the sampling-placement fix.
- First-request anomalies observed in several profiles (extra one-time
  traffic/slower first sample after server start or profile switch);
  all samples retained, medians reported, singletons labeled.
- Historical instrumentation gaps (streaming/TTFT, CPU per attempt, page
  faults, token IDs, guest monotonic clocks, phase-8 calibration) remain
  gaps; see audit above and claim ledger `U-*` entries.

## Reproduction (offline regeneration)

```sh
# from this directory (tools/issue354-evidence/), stdlib-only analysis:
python3 analyze_corrected.py        # ledger, summaries, claims, chart data
python3 make_graphs_corrected.py    # graph-bandwidth.svg, graph-rtt.svg
magick -density 150 graph-bandwidth.svg graph-bandwidth.png
magick -density 150 graph-rtt.svg graph-rtt.png
python3 -m unittest tests.test_issue354_evidence_correction  # from repo root
```

Original experiment outline (historical; not rerun by the correction):

```sh
# guests: Debian 13, 8 vCPU host-CPU, 48 GiB, two virtio NICs
#   (management + isolated data bridge, RPC bound to data IP only)
git clone --depth 1 --branch b12969 https://github.com/ggml-org/llama.cpp.git
cmake -B build -DCMAKE_BUILD_TYPE=Release -DGGML_RPC=ON -DGGML_RPC_RDMA=OFF \
  -DGGML_NATIVE=ON -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_CURL=OFF
cmake --build build -j8 --target llama-server llama-cli ggml-rpc-server
# download model once (pin revision above), copy host-locally to peer guest
# lab02: ggml-rpc-server -H <data-ip> -p 50052 -t 8
# lab01: llama-server -m model.gguf --rpc <data-ip>:50052 -sm layer -ngl 20 \
#          -t 8 -c 4096 -b 512 -ub 128 --host <mgmt-ip> --port 8080 --jinja
# shape in guests: tc qdisc add dev <data-nic> root tbf rate 100mbit ...
#                  tc qdisc add dev <data-nic> root netem delay 2.5ms rate 1000mbit
# validate: iperf3 + ping between guests on data net; then sample completions
```

Elapsed wall time (original experiment): 66 minutes to VM power-down
(budget 120). VMs were powered off and retained unmodified (memory restored
to 48 GiB) for owner disposition; guest shaping was removed before shutdown.
Raw samples (unchanged), corrected derived artifacts, ledgers, graphs, and
harness: `tools/issue354-evidence/`.
