# #357 measurement harness and bounded pilot

Refs #357 (parent #356, accepted reference #354/#355 at c087e8f9).

## Architecture and reuse

Reuse of accepted #354 components: corrected decode timing
(`tools/issue354-evidence/harness.py` upstream `(N-1)/predicted_ms`
cross-check), numeric `/proc/<pid>/stat` fault fields, guest-local `tc`
shaping, bidirectional iperf/ping calibration outside timed runs, and the
#354 evidence itself as immutable regression fixtures.

New stdlib-only components in `tools/issue357-measurement/`:

- `measurement.py` — versioned campaign-manifest validation with
  preregistered comparisons; append-only JSONL ledger (attempt IDs reserved
  before execution, torn-line rejection, lifecycle rows collapse to the
  final row); monotonic single-clock intervals (cross-machine subtraction
  refused) with UTC chronology only; streaming first-event /
  first-visible-content / completion + inter-token gaps; corrected decode
  cross-check (undefined for N<=1); per-phase directional NIC deltas with
  reset/missing detection; process CPU ticks, RSS/HWM, PSS when
  `smaps_rollup` is readable (else explicit missing), numeric
  minflt/majflt, memory pressure, swap, guest diskstats sectors->bytes;
  cache-state classifier that never upgrades guest-cold to cold-verified;
  output checks as separate fields (exact text, expected answer, token
  agreement null without IDs, instruction adherence); deterministic
  offline analysis (per-condition median/min-max only for n>=2 per F07,
  generated claim ledger, SVG/CSV charts); sanitizer; Citizens of Tech
  index builder (pickup list, no fabricated footage).
- `collect_pilot.py` — live streaming collector used for the bounded pilot;
  diagnostics/calibration/warmups are separate ledger kinds, never pooled.
- `analyze_pilot.py` — the one documented offline regeneration command.
- `pilot-manifest.json` — frozen before timing (workload, model/build
  hashes, conditions, comparisons, repetitions, stop rules).

Designed for #358-#363 (same manifest/ledger/analysis contracts) without
implementing their sweeps or any runtime optimization.

## F01-F07 regression

`tests/test_issue357_measurement_harness.py` (38 tests) reproduces from the
accepted #355 bytes: corrected medians B0 5.9032, N0 6.5821, N0R 6.5963
(n=2 bracket), N1 6.5382, N2 4.6319, N3 6.3447, N4 2.1564, N2BS 7.4304;
legacy 64/63 defect ratio; F02 matched latency -2.959% and backend-sampling
+60.416%; F06 slopes B(N)=B1+(N-1)D (default 56,001.94 / 995,491.81 B per
interval, backend-sampled return 1,307.14 B, 761.6x) with the zero-token
intercept labeled extrapolation-only; F07 null statistics for singletons
and no degenerate ranges. Historical missing observations stay missing;
nothing is manufactured retroactively.

Mutation table (isolated copies of measurement.py, evidence in the
assignment root): decode-formula, warmup-pooling, counter-reset,
retention-denominator, first-visible-event, and missing-as-zero mutations
are each killed by a named probe; the singleton mutation is killed by the
point-estimate assertion.

## Pilot

Bounded live pilot on pm01 (VMs 170/171, 8 vCPU / 48 GiB each, isolated
vmbr3 data net, RPC bound to the data address only, guest-local shaping
only). Preflight verified: VM configs (48 GiB, 100 GB thin disks on
VM_Storage LVM), vmbr3 port-less, host available memory 236 GiB (host
swap pre-existing full, untouched), no leftover shaping/processes in
guests, binary SHA-256s equal the manifest on both guests, model
SHA-256 `f407d44e...a752` (35,173,707,360 B) verified on both guests,
guest swap 0. Access: guests accept the existing authorized key from
cloud-init config; rotation state could not be independently proven from
host observation and no credentials were changed (limitation).

Pilot clock: first VM start 2026-12-13T20:28:55Z; all VMs powered down
20:52:21Z (23.4 min elapsed, inside the 60-min cap including shutdown).
Attempt 1 (5 failures in ~1 min) exposed two harness defects — ledger
lifecycle-row reopen and a false-healthy `/health` poll — corrected and
committed (7db3016f); the defective ledger is retained in the assignment
evidence, not pooled. A later BS-phase delay was caused by leftover
100 Mbps shaping during server load; unshaping before load restored
normal startup. Raw pilot ledger (24 attempts: 12 timed streaming
samples, 4 nonstreaming bridge singletons, 3 warmups, 3 diagnostics,
2 calibrations; every attempt retained including failures):
`tools/issue357-measurement/pilot-evidence/attempt-ledger.jsonl`.

Medians (n=3 streaming per cell; independent recomputation agrees):

| condition | decode tok/s | first nonempty s* | wall s | server prompt s |
|---|---|---|---|---|
| REF1_S single unshaped | 7.9843 (7.5923-8.0952) | 1.1109 | 9.3298 | 1.109 |
| SPLIT0_S split unshaped | 6.8284 (6.4526-6.9885) | 1.4412 | 11.1195 | 1.366 |
| SPLIT100_S split 100 Mbps | 4.5821 (4.3682-4.7010) | 4.2106 | 17.7106 | 4.208 |
| SPLIT100BS_S split 100 Mbps `-bs` | 7.4761 (7.0063-7.6670) | 3.7793 | 12.2066 | 3.777 |

* ERRATUM on timing labels: pilot `first_visible_s` was computed with the
pre-correction definition (first nonempty delta, whitespace-inclusive);
generated content begins with newlines, per-token deltas were not
retained, so whitespace-corrected visible time is >= the values above
and not derivable from the pilot ledger. The corrected definition
(first non-whitespace delta) applies to future collections. Shaped
comparisons below are NOT narration-approved in the regenerated ledger
because achieved rates are unverified (configured rates only).

Matched claims (generated in `pilot-evidence/claim-ledger.json`):
backend sampling at a configured 100 Mbps improves median decode by +63.2%
(4.5821 -> 7.4761 tok/s; #354 measured +60.42%); Configured-100 Mbps retains 67.1%
of unshaped split decode; unshaped split retains 85.5% of single-VM
decode. Nonstreaming bridge singletons (exploratory, not narration
approved): REF1_NS 7.3470, SPLIT0_NS 7.2971, SPLIT100_NS 4.5601,
SPLIT100BS_NS 6.5182 tok/s — server decode timings agree with streaming
arms within singleton noise, while first-visible exists only in
streaming arms (by design). All 20 valid 64-token rows are
byte-identical (one distinct content SHA-256); expected answer `85`
present in all, instruction adherence `partial` (leading newlines before
the answer, as in #354); token IDs were not exposed by this server
build, so token agreement is null/unverified.

Diagnostic pair (untimed, separate): CPU-sampled slopes from the pilot's
own 1-token/64-token pair are 56,283 B (forward) and 995,620 B (return)
per additional decode interval, corroborating #354's 56,002 / 995,492.
The BS 64-token diagnostic was not run (time guard); BS per-request
return totals are in the ledger.

Timing validation (per-attempt, not just medians): first_visible minus
server `prompt_ms` is +0.002..0.003 s for most attempts, with retained
first-repetition outliers A002 +0.344 s, A008 +0.527 s, A015 +0.066 s and
A020 +3.067 s (first timed BS attempt after relaunch; its warmup A019 was
28.7 s wall). Medians therefore agree with server prompt times, but
individual first attempts can lag by over a second — visible in the
ledger, excluded from no condition. ERRATUM: the ledger's
`streaming.prompt_processing_s` field equals completion time (the pilot
collector set prompt_done only on the final chunk) and is INVALID;
prompt processing in this report is server `timings.prompt_ms`. The
collector now records prompt processing as explicit missing in-stream.
Completeion count: 20 valid 64-token rows share one content SHA-256
(16 timed samples + 3 warmups + 1 diagnostic); 16 are timed samples.
Calibration: ping RTT 0.264 ms (unshaped) / 0.253 ms (100 Mbps) was
measured; bidirectional iperf rates are MISSING for this pilot — the
collector omitted the iperf server side (attempt-1 defect, fixed in
code afterward); no rates were invented. Shaping was verified by qdisc
state and by the decode degradation matching #354.

Instrumentation overhead: telemetry SSH reads flank each timed interval
and do not overlap the client wall measurement; measured duration is
median 0.243 s/read (88 reads, ~0.97 s/attempt across 4 reads, outside
the timed interval). Streaming-vs-nonstreaming wall differences are within
singleton noise and are not claimed as an overhead figure.

Storage attribution: guest diskstats deltas were recorded per attempt
(e.g. SPLIT0_S lab01 reads unchanged across timed samples after load;
writes ~1.7 MB/sample). Host physical attribution remains unsupported
(no per-VM host counter was available), recorded as explicit missing —
guest counters only, exactly the #360 prerequisite gap. RSS/PSS were
captured (e.g. split lab01 RSS ~14.0 GB, PSS ~14.0 GB, HWM ~22.3 GB);
minflt/majflt numeric deltas, CPU ticks, pressure (all zero) and swap
(0 throughout) were recorded per attempt.

Final state: shaping removed (guest qdisc back to default fq_codel),
servers stopped, guests synced, both VMs powered down (`qm list`
stopped), disks and model files retained. No shared bridges, host
caches, unrelated guests, runtime pins or resident models were touched.

## Citizens of Tech evidence

See `tools/issue357-measurement/cot-index.md` (filled from the pilot
ledger): representative run IDs chosen by measured medians, claim
provenance, timing diagrams (SVG), reproduction commands, public-safe
prompt, viewer worksheet, and an explicit pickup list where footage was
not captured. No fabricated footage or publication.

## Independent review corrections

Two independent reviews at 6db668ad returned NO-GO; all material findings
are fixed in-tree (see TestReviewProbes): manifest-driven one-command
regeneration (comparisons now read from pilot-manifest.json, IDs
K-BS100/K-SPLIT0-REF/K-100-UNSHAPED), prompt_processing_s explicit-missing
semantics + whitespace-visible definition, NaN/bool/non-finite guards,
deep manifest validation, persisted ledger reservations and non-object
row rejection, sanitizer strengthening (+ applied to collector errors),
SVG escaping / CSV quoting, zero-median and degenerate-range handling,
distinct-attempt counting, collector-applied shaping with loud refusal
of server-lifecycle steps, CPU-tick reset detection, and conditional
valid/calibration status. Raw pilot ledger bytes are unchanged; derived
artifacts were regenerated. Re-review at the corrected head is recorded
in the PR.

## FIX1 corrections (calibration eligibility + streaming gaps)

Two offline corrections landed additively on this branch after the pilot;
no new collection, no VM work, and no historical bytes were changed.

F01 — calibration evidence now fails closed. Previously the analyzer
initialized its rate status to "verified" and only downgraded it when it
happened to encounter an incomplete calibration row, so deleting every
calibration row made K-BS100 and K-100-UNSHAPED wrongly narration-approved,
and one profile's calibration could satisfy another. Now requirements are
derived from the manifest conditions participating in each claim: a shaped
split-network condition (placement split, rate_mbit set) requires a
successful calibration row for the same campaign carrying an explicit
network-profile binding (`network_profile`/`configured_rate_mbit`/
`placement`) that matches the required profile, with finite, positive,
non-bool achieved rates in both directions (`lab01_to_lab02_mbps`,
`lab02_to_lab01_mbps`). Missing, failed, incomplete, wrong-campaign,
wrong-profile, implicit-label-only, or invalid-rate (bool/zero/negative/
NaN/inf) evidence blocks narration approval for exactly the affected
claims, with per-profile reasons in each claim's `calibration` field and
in `summary.json`; numerical estimates are preserved. Configured rate is
distinguished from verified achieved rate in generated limitations.
Single/unshaped comparisons are calibration-independent and keep their
approval (K-SPLIT0-REF). The collector now persists `configured_rate_mbit`,
`placement`, `network_profile` and `calibration_refs` on future sample
rows and applies the same strict rate validation to calibration rows.
Historical pilot rows carry none of those bindings and their calibration
rows contain no achieved rates, so nothing was retroactively assigned:
in the regenerated pilot ledger K-BS100 and K-100-UNSHAPED (and the
per-condition SPLIT100 claims) are not narration-approved, K-SPLIT0-REF
is, and all four published medians (REF1_S 7.9843, SPLIT0_S 6.8284,
SPLIT100_S 4.5821, SPLIT100BS_S 7.4761 tok/s) and all three matched point
estimates (+63.159% backend sampling at configured 100 Mbps, 67.103%
retention at configured 100 Mbps, -14.477% unshaped split vs single) are
unchanged.

F02 — token-event gaps are separated from visible-content gaps.
`inter_token_gaps_s` previously spanned only visible (non-whitespace)
events, so `streaming_measurements([(1.0,"a"),(1.5," "),(2.0,"b")],
request_start=0)` returned `[1.0]` instead of the content-event gaps
`[0.5, 0.5]`. It is now computed from nonempty content-event times
(whitespace-bearing events included, empty metadata-only events
excluded), visible-content gaps are reported separately as
`inter_visible_content_gaps_s`, and `first_visible_s` remains the first
non-whitespace content event. The stale docstring that advised passing
`(request_start, request_start)` for unknown prompt end is corrected:
prompt end is not observable in-stream, `prompt_processing_s` stays
explicit missing, and completion time is never substituted for it. The
collector likewise no longer derives a prompt-done timestamp from the
final chunk. These gaps remain SSE/stream content-event gaps, not proven
per-token gaps, because the pilot stream exposed no token IDs or chunk
boundaries; no historical timestamps were manufactured or rewritten (the
pilot ledger's per-token deltas were never retained, per the erratum
above).

Regression coverage: `TestFix1CalibrationEligibility` (absent, unrelated
profile, wrong campaign, failed-with-values, one missing direction,
invalid numeric values, partial and full coverage, implicit-label
non-assignment, per-condition gating, and the pilot-without-calibration
reproduction with unchanged medians) and `TestFix1StreamingGaps`
(whitespace between visible events, leading newlines, consecutive
whitespace, whitespace-only stream, empty metadata events, single event,
ordinary visible stream). RED at 041a5f15, GREEN after the correction.

## FIX2 — calibration attribution

FIX1 checked whether a matching calibration existed anywhere in the ledger.
At `fe5a1350`, removing the pilot calibration rows and appending a successful
100 Mbps calibration after collection approved both shaped comparisons even
though no sample referenced it. `TestCalibrationAttribution` reproduces this
case and the early-reservation/late-completion variant.

Approval now requires a prior successful reference for every contributing
shaped sample on either side. The analyzer uses the statistic's `source_ids`
and the raw ledger order, comparing final calibration result to first sample
entry. Sample and calibration must match the manifest campaign and explicit
profile, including configured added RTT (`added_rtt_ms`, zero if omitted in
rate-only v1). A 1000 Mbps calibration at zero delay cannot cover +5 ms.
The existing pilot collector only shapes rate, so it rejects nonzero delay
before collection. This correction adds no live delay shaping.

Historical samples have no references. The derived diagnostics identify the
uncovered samples; the original observations, estimates and historical
approval decisions are unchanged.

## Limitations

Same-host CPU contention and emulated networking; host swap was fully
used before the pilot (pre-existing, untouched) while guest swap stayed
zero; host physical storage attribution unsupported (guest counters
only); token IDs recorded only when the server exposes them; PSS may be
missing where smaps_rollup is unreadable; access-rotation state is
reported from host/guest observation, not independently proven. For the
historical pilot specifically, achieved bidirectional rates remain
unverified (no explicit calibration binding or rates exist in its rows,
and none was retroactively assigned), and its streaming gaps are
content-event gaps only, since per-token deltas were not retained.
