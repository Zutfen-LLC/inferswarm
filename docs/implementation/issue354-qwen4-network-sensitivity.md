# Issue #354 — Qwen4-35B-A3B Q4_K_M two-node CPU network sensitivity

Status: completed bounded experiment (120-minute budget), upstream-backend
label applies (see Runtime). Evidence in `docs/implementation/issue354-evidence/`.
Issue left open; this branch is a draft PR for maintainer review. No merge intended by the author.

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
  48 GiB fixed RAM, 100 GB thin disk, virtio-scsi, no GPU/passthrough.
  Guest-local CPU flags confirmed identical on both.
- Network: separate management NIC (existing LAN bridge, SSH access) and a
  second virtio NIC on a new runtime-only, port-less bridge (host-local,
  no physical port, no route to LAN/WAN). RPC listener bound only to the
  data-net address (port 50052). Shaping applied exclusively inside guests
  on the data NIC egress (`tc tbf` for rate, `netem` for delay), never on
  shared host bridges. Unshaped data-net baseline measured by iperf3:
  22.1 Gbps lab01→lab02, 21.1 Gbps reverse, RTT 0.27 ms avg — i.e. the
  vNIC/bridge itself imposes no meaningful cap at these rates.
- Frozen workload: raw completion (no chat template), prompt
  `What is 37 + 48? Answer with only the resulting number, nothing else.`
  (20 prompt tokens), greedy (temperature 0, seed 354), `ignore_eos`,
  `cache_prompt=false`, max_tokens 64, single outstanding request,
  `-c 4096 -b 512 -ub 128`, 8 threads per guest. Load time measured
  separately (B0 local 55 s; B1 split 86 s) and excluded from inference
  timings. One warmup completion preceded timed samples for each server
  configuration. Correctness = exact generated-text equality against the
  B0 local reference (14/14 profile groups identical, including backend
  sampling and 24 GiB runs) plus the expected answer `85` as first token
  content. No divergence was observed; no numerical-equivalence claim is
  made beyond exact token-text equality for this greedy workload.

## Placement (split mode `layer`, `-ngl 20` of 40 layers)

From llama.cpp source (`src/llama-model.cpp`): the input layer (token
embedding) is always assigned to the main CPU device; transformer layers go
to devices by split; the output layer (`get_layer_buft_list(n_layer_all)`)
falls to the last device in the split. With devices = [RPC worker]:

- lab01 (main, CPU): embedding ("input layer"), layers 0–20,
  sampler (default configuration).
- lab02 (RPC worker): layers 21–39 and the output projection.
- Load buffers corroborate: lab01 CPU_Mapped ≈10.99 GiB + CPU_REPACK
  4.90 GiB; lab02 RPC0 buffer 11.40 GiB.
- Both guests show real compute: RSS ≈11.9 GiB on lab02 (its resident
  buffers) and sustained CPU during decode; traffic below is
  request-correlated (interface counters snapshotted around each request).

## What crosses the link (measured, interface counters on data NIC)

Decomposition by differencing 1-token vs 64-token requests (same prompt):

| Direction | Decode bytes/token | Prefill bytes (20 tok total) |
|---|---|---|
| lab01 → lab02 | 56,001 | 2,479,900 (123,995/tok) |
| lab02 → lab01 | 995,650 | 30,773,924 (1,538,696/tok) |

- Decode return (995,650 B) matches one FP32 logits vector
  (248,320 × 4 = 993,280 B) + 0.24% protocol overhead. The research
  hypothesis is confirmed for decode: full-vocabulary FP32 logits return
  to the main node because output projection sits on the last (RPC)
  device and sampling runs on the main CPU.
- Forward decode traffic (56,001 B/token) is ~7× a single 2048-wide FP32
  hidden vector (8,192 B); consistent with the layer-boundary hidden
  state plus Qwen4exp per-layer-embedding (PLE) inputs and RPC graph
  inputs per token. Exact per-tensor attribution of the forward and
  prefill streams was not resolved (would need RPC-level tracing);
  numbers above are interface totals, application payload dominates.
- Prefill return is large (≈31 logits-sized vectors for a 20-token
  prompt). Backend sampling does not change it (30,774,421 B measured).
  Composition unresolved; flagged as future tracing work. Prefill is
  therefore also return-traffic-heavy, which the 100/25 Mbps prefill
  collapse below confirms empirically.
- No model weights move in steady-state decode (weights are loaded to the
  owning side at startup; per-token traffic above is activations/logits,
  two orders below weight size). KV state stays with its layer devices.
- Sequential dependencies: the graph scheduler splits each token's graph
  at the device boundary, so ≥1 RPC graph-compute round trip per token is
  structural. Empirically (N3 below) the +5 ms RTT profile costs
  ≈+5.7 ms/token, i.e. ≈1 serial RTT per decode token.

## Bandwidth sensitivity (decode, median of 3, shaped symmetric in-guest)

| Profile | Validated throughput | RTT | Decode tok/s | % of N0 | Prefill tok/s |
|---|---|---|---|---|---|
| N0 unshaped | 22.1 / 21.1 Gbps | 0.27 ms | 6.687 [6.556–7.405] | 100 | 16.94 |
| N1 1000 Mbps | 960 / 960 Mbps | 0.23 ms | 6.642 [6.429–6.728] | 99.3 | 15.09 |
| N2 100 Mbps | 97.5 / 97.1 Mbps | 0.25 ms | 4.705 [4.688–4.877] | 70.4 | 5.13 |
| N4 25 Mbps | 24.7 / 24.7 Mbps | 0.28 ms | 2.191 [1.594–2.204] | 32.8 | 1.60 |

Bracket repeat N0 at end: 6.701 median — no drift. A serial-transfer model
(token time = compute 149.5 ms + 995,650 B × 8 / rate) predicts 2.14 tok/s
at 25 Mbps vs 2.19 measured, and 4.34 tok/s at 100 Mbps vs 4.71 measured
(some overlap of transfer with compute). Minimum tested rate preserving
≥90% of unrestricted decode is 1000 Mbps; model interpolation puts the
90% threshold near ≈480 Mbps (not directly measured).

## Latency sensitivity (at 1000 Mbps)

| Profile | Validated RTT | Decode tok/s | % of N0 |
|---|---|---|---|
| N0 (no added delay) | 0.27 ms | 6.687 | 100 |
| N3 (+5 ms RTT, 2.5 ms/direction) | 5.39 ms | 6.445 [6.233–6.462] | 96.4 |

+5.7 ms/token ≈ one measured RTT — latency is a minor term at LLM token
timescales (~150 ms/token compute here); bandwidth (logits serialization)
dominates until ≥1 Gbps.

## Phase 7 — one bounded optimization: backend sampling (`-bs`)

Existing upstream option relocates sampling into the graph on the output
device (lab02); only the sampled token returns.

- Decode return traffic: 995,650 → 1,307 B/token (762× reduction).
- At 100 Mbps: decode 4.705 → 7.548 tok/s median (n=3, tight range),
  i.e. 113% of the unshaped CPU-sampled baseline; prefill unchanged
  (5.15 vs 5.13 tok/s — prefill return traffic untouched by `-bs`).
- Output text identical to B0 in all backend-sampling samples.
- Caveat: one unshaped `-bs` singleton measured 5.28 tok/s (early-sample
  outlier, also seen as first-sample anomalies in other profiles);
  labeled exploratory and not used for the comparison, which rests on
  the matched N2 vs N2BS triples and the 1-vs-64-token decomposition.

## Phase 8 — 24 GiB per VM (after primary measurements)

Both guests resized 48 → 24 GiB, rebooted, workloads rerun unshaped:

- Split (2×24 GiB): decode 6.48 tok/s immediately (n=2). lab01 RSS
  11.7 GiB (HWM 21.8 GiB during load), lab02 RSS 11.9 GiB fully resident;
  swap 0 (guests have no swap), memory pressure low.
- Single VM (1×24 GiB, lab02 idle): model 35.17 GB > RAM 24 GiB yet runs
  via mmap file-backed paging: warmup 1.14 tok/s (cold page-in), then
  3.75, then 6.72 tok/s as the file cache (14.8 GiB) holds the hot
  working set; RSS 22.8 GiB, no swap, pressure avg60 ≤0.04.
- Verdict: no feasibility advantage from splitting at 24 GiB for this
  workload — a single 24 GiB VM executes the whole model. The split's
  advantage is immediate residency/stability (no cold page-in transient,
  no cache churn), not capability. Artifact size alone does not imply
  impossibility.

## Answers

1. Primarily bandwidth-sensitive (below ~1 Gbps, via serial FP32 logits
   return), compute-bound at/above 1 Gbps; latency is a distant third
   (≈1 RTT/token). Mixed only in that prefill is return-traffic-heavy at
   any rate ≤100 Mbps regardless of sampling placement.
2. ≥90% of unrestricted decode: 1000 Mbps tested (99.3%); interpolated
   threshold ≈480 Mbps. With backend sampling, 100 Mbps already exceeds
   the unshaped baseline.
3. Most promising low-bandwidth optimization: keep sampling on the output
   device (existing `-bs` backend sampling) — 762× less decode return
   traffic, zero protocol work, already upstream.
4. Capacity advantage: none established for feasibility (single 24 GiB VM
   runs the full 35.17 GB model via mmap at full steady speed after
   warmup); split residency is steadier.
5. Rebuilding physical GPU nodes: not justified by this evidence. On CPU
   the dominant term was a removable software placement (logits return),
   fixed by an existing flag. A GPU rebuild decision needs GPU-side
   output/sampling placement measurement, which this experiment does not
   provide.
6. Compelling Episode 001 observations: (a) a 35B MoE answering
   byte-identically across two cheap CPU VMs; (b) the ~1 MB/token
   "logits tax" — decode falls to 70% at 100 Mbps and 33% at 25 Mbps
   while +5 ms RTT costs only 4%; (c) one existing flag (`-bs`) cutting
   return traffic 762× and restoring full speed at 100 Mbps;
   (d) a 35 GB model running at full speed inside a 24 GiB VM via mmap.

## Limitations

- Short prompt (20 tok) and 64-token greedy decode; long-context KV
  pressure, batching/serving concurrency, and prefill-dominated workloads
  not characterized. Prefill return-traffic composition unresolved.
- Single host, single CPU type (Xeon Silver 4210R, AVX-512), two guests
  sharing one host's memory bandwidth; physical-core pinning was not
  enforced (vCPU placement at host discretion, host otherwise idle:
  load ≈3–5 on 40 threads).
- CPU tok/s numbers do not generalize to GPU backends (different compute,
  transfer overlap, and device topology); the portable findings are the
  placement/traffic structure and the sampling-placement fix.
- First-sample anomalies observed in several profiles (extra one-time
  traffic/slower first sample after server start or profile switch);
  all samples retained in evidence, medians reported, singletons labeled.

## Reproduction (outline)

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

Elapsed wall time: 66 minutes to VM power-down (budget 120). VMs were
powered off and retained unmodified (memory restored to 48 GiB) for owner
disposition; guest shaping was removed before shutdown. Raw samples,
graphs and harness: `docs/implementation/issue354-evidence/`.
