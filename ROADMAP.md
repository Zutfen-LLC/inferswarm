# InferSwarm Roadmap

This roadmap tracks **evidence-gated research and implementation**, not feature
shipping. Results follow [BENCHMARKING.md](BENCHMARKING.md): if an experiment
fails, the roadmap changes rather than the thresholds or the numbers.

## Documentation authority

Repository precedence is:

> **[ADRs](docs/adr/README.md) decide; the
> [Fabric Doctrine](docs/architecture/fabric-doctrine.md) specifies;
> `ARCHITECTURE.md` explains; `ROADMAP.md` sequences.**

[ADR 0008](docs/adr/0008-canonical-fabric-doctrine.md) and the completed
resource/residency/planner Wayfinder (#37, decisions #38-#46) define the
architecture this roadmap must implement.

The current posture is **doctrine-shaped, API-unfrozen**. Each gate should
implement only enough internal structure to prove its question; no gate is an
excuse to invent the final planner, strategy plugin API, control plane, wire
protocol, or telemetry schema prematurely.

---

## Commodity hardware research queue

With [#357](https://github.com/Zutfen-LLC/inferswarm/issues/357) accepted, run these experiments in order.

1. [#358](https://github.com/Zutfen-LLC/inferswarm/issues/358) measures Qwen4 sampling across bandwidth and latency profiles on two CPU guests.
2. [#365](https://github.com/Zutfen-LLC/inferswarm/issues/365) follows immediately. Test Qwen3.8-Flash-Next Q4 on a 64 GiB host-memory budget with one RTX 3090 and zero, one or two 48 GiB CPU guests over physical Gigabit Ethernet. Both guests share one physical host. Compare usable capacity, paging, first visible response and sustained generation against local controls. Record what each additional worker contributes.
3. Resume [#359](https://github.com/Zutfen-LLC/inferswarm/issues/359) and the remaining [#356](https://github.com/Zutfen-LLC/inferswarm/issues/356) Qwen4 studies after the Q4 pilot reports results or a blocker.

Use the pilot to decide whether to run [#366](https://github.com/Zutfen-LLC/inferswarm/issues/366). Compare the same second physical worker with its RTX 3060 12 GB disabled and enabled. This follow-up does not block #359.

Keep the two model series separate. Prepare reproducible community evidence including placement, prompts, commands, timings, failures and limits. This sequence sets research priority only. Service downtime, hardware execution, publication and runtime qualification remain separate decisions.

### PCIe bandwidth and placement research

This track leaves the #358 → #365 → #359 order unchanged.

- [#368](https://github.com/Zutfen-LLC/inferswarm/issues/368) measures how narrower PCIe links affect the same GPU and layer placement. Compare resident execution with repeated weight transfers. Then test an actual mining motherboard with 4–8 GB cards on x1 risers. Measure shared uplink contention as cards are added. Report which larger models become usable, the wait for first output and sustained generation speed against single-card plus RAM controls.
- [#369](https://github.com/Zutfen-LLC/inferswarm/issues/369) uses measured PCIe and Ethernet paths to rank legal placements offline. Account for local residency, per-device memory overhead, transfer frequency, host staging and shared bottlenecks. Explain when the planner should use a small card for resident layers, assign another role or leave it idle. Validate predictions on held-out runs before proposing runtime adoption.

Keep hardware execution and cache-only donation [#306](https://github.com/Zutfen-LLC/inferswarm/issues/306) separate. Nominal lane speed alone establishes neither usable capacity nor inference performance.

## Completed foundation

### Phase 0 — baseline and routing evidence — COMPLETE

Phase 0 established the reproducible single-GPU baseline, correctness reference,
and initial Qwen3.6 routing/cache-pressure evidence.

Primary records include:

- [`docs/benchmarks/results/phase0/`](docs/benchmarks/results/phase0/)
- [`docs/investigations/p0i-qwen36-routing-residency.md`](docs/investigations/p0i-qwen36-routing-residency.md)

Phase 0 remains historical evidence; its first-strategy terminology does not
constrain the current resource ontology.

### Phase 1 — two-GPU local candidate — COMPLETE / canonical `NO-GO`

Canonical Phase 1 proved resident remote expert execution correct but was
materially slower than the matched baseline. The immutable verdict for that
**exact tested candidate** is:

`NO-GO`

This is not a blanket rejection of distributed inference, multi-GPU execution,
or remote resident state.

Canonical report:

- [`docs/benchmarks/results/phase1/phase1-go-no-go-report.md`](docs/benchmarks/results/phase1/phase1-go-no-go-report.md)

### Phase1R — local architecture search D1-D7 — COMPLETE

Phase1R investigated why Phase 1 failed and whether a backend-fast-path local
resident architecture could still be useful.

Canonical handoff:

- [`docs/implementation/phase1r-architecture-search-handoff.md`](docs/implementation/phase1r-architecture-search-handoff.md)

Durable evidence includes:

- leaving the current FreeToken/CUDA captured path was catastrophically
  expensive on the tested stack;
- graph-compatible resident remote execution can be performance-positive;
- topology, physical work, transport volume, fan-in, and placement materially
  affect service cost;
- a healthy Gen3 x16 RTX 3060 was performance-positive on the tested path;
- the available Gen2 x1 RTX 3060 was capacity-positive but throughput-negative
  on that tested path;
- this is hardware/topology/runtime-specific evidence, not a universal PCIe
  cutoff or a permanent device class.

Issue #35 remains an independent hardware-causality retest opportunity and does
not block the successor roadmap.

### N0 — selective model-block loading — COMPLETE

Issue #31 completed with:

`N0_SELECTIVE_BLOCK_PASS`

N0 proved, on the pinned Qwen3.6 proving ground:

- checkpoint selection before materialization;
- loading only assigned block state instead of the full model/expert bank;
- bounded block-scoped loading/staging;
- exact isolated-block correctness for prefill/decode fixtures;
- explicit block-local KV/recurrent ownership and complete/disjoint state
  coverage for the frozen split.

N0 **did not** prove that final accelerator-resident state releases all
equivalent persistent CPU backing. The retained `expert_bank_final_host_bytes`
exposed that separate requirement when the next experiment was attempted.

The aborted N1 partial run is non-canonical evidence.

### Resource/residency/planner Wayfinder — COMPLETE

Issue #37 and decisions #38-#46 resolved the foundational doctrine before
further implementation:

- canonical Swarm/Coordinator/Node/Compute Unit/Memory Resource/Link graph;
- Logical State Units, Materializations, residency/staging/cache/replica and
  mutable authority;
- correctness/feasibility-first planning and plan-relative roles;
- measured evidence, baselines, degradation, and quarantine;
- generic planner / Model Execution Strategy boundary;
- immutable Execution Plan epochs, seamless scale-up, and degraded recovery;
- Adaptive Demand Profiles;
- measured distribution-granularity selection;
- documentation/roadmap handoff.

The normative synthesis is
[`docs/architecture/fabric-doctrine.md`](docs/architecture/fabric-doctrine.md).

### Documentation synchronization — issue #47 — COMPLETE

Issue #47 synchronized ADR 0008 and the Fabric Doctrine into the top-level
architecture/roadmap hierarchy, ADR forward/supersession notes, and current
repository guidance. Historical measurements remain unchanged except for
explicit forward scope notes where needed.

### Retired N1-N3 sequence — HISTORICAL SCAFFOLDING

Issues #32-#34 and
[`docs/implementation/distributed-node-poc.md`](docs/implementation/distributed-node-poc.md)
record the earlier coarse-block sequence. They are preserved for reasoning and
provenance but are **not** the active roadmap.

In particular, no work should resume merely by reopening N1, N2, or N3
verbatim. Successor experiments must satisfy the doctrine/evidence gates below.

---

## Completed post-Wayfinder runtime gates

### Runtime Gate R0 — accelerator residency without implicit host mirrors — issue #48 — COMPLETE

Accepted result:

`P48_ACCELERATOR_RESIDENCY_PASS`

Starting from the valid N0 selective-loader substrate, R0 proved that retaining
the tested accelerator materialization does not inherently require retaining an
equivalent persistent host-RAM materialization after bounded staging has
completed.

The accepted evidence established final accelerator-native correctness,
component/materialization accounting, released live host source-bank
materializations, repeated resident execution without lazy rematerialization,
and `unexplained_persistent_host_mirror_bytes == 0` for the proven path.

R0 deliberately did **not** establish OS-level physical host-page reclamation;
that stronger capacity property was later resolved by issue #53.

### R1 — doctrine-shaped frozen-plan realization — issue #50 — COMPLETE

Accepted result:

`R1_FROZEN_PLAN_REALIZATION_PASS`

R1 proved that one explicitly frozen, versioned doctrine-shaped plan can drive
validation, realization, observed-state reconciliation, authority accounting,
staging release, and execution without introducing a generalized optimizer or
freezing public planner/strategy APIs.

The accepted frozen plan preserved correctness, clean intended-vs-observed
reconciliation, backend-fast-path compatibility, zero unplanned persistent
model-state bytes, and zero unexplained persistent host-mirror bytes.

### R2 — local heterogeneous/split execution — issue #51 — COMPLETE

Accepted result:

`R2_LOCAL_SPLIT_EXECUTION_PASS`

R2 proved one nontrivial doctrine-shaped local plan across two independently
identified Compute Units using the frozen contiguous `[0,19) / [19,40)` Qwen3.6
candidate. Under the methodology frozen by issue #52, the split was byte-exact
to the canonical matched reference for W1-W4 generated sequences and selected
logits, with explicit/disjoint state ownership and mutable authority, an exact
measured activation boundary, captured backend-native execution on both sides,
zero steady-state model-state movement, clean reconciliation, and zero
unexplained persistent host model-mirror bytes.

The matched placement evidence remains separate from the architectural pass:
this exact measured two-GPU placement is `PERFORMANCE_NEGATIVE` for decode
throughput (median split/baseline ratio about `0.9122`) while the resident split
showed dramatically lower TTFT. This is candidate/topology evidence, not a
universal device or PCIe rule.

Canonical FreeToken R2 implementation/evidence merged as PR #17, merge commit
`8627f441c880398389042ce8c0a604f6c4321dfa`.

### Pre-R3 host-staging retention and physical reclamation — issue #53 — COMPLETE

Accepted result:

`HOST_STAGING_RECLAMATION_PASS`

Issue #53 resolved the capacity-accounting ambiguity left visible after R2. The
retained pages were anonymous mmap HostBank allocations pinned with
`cudaHostRegister` and held past their useful lifetime by a process-lifetime
retention owner. The accepted RELEASE path physically reclaimed `99.974%`
combined of the known Block A/B staging bytes while both workers and accelerator
banks remained alive; W2/W4 remained byte-exact, and host fetch/source access,
rematerialization, model-state movement, fallback, and graph recapture remained
zero.

This establishes a critical planner-accounting distinction:

- logical source/materialization release;
- intentionally retained host cache/materialization;
- physically available/reclaimed host capacity;

are separate facts.

The current RETAIN path is **not** a proven live-evictable post-finalization
cache and there is no proven post-finalization rematerialization API. Until that
lifecycle is separately demonstrated, `reclaimable_host_cache_bytes` is a
plan-time/lifecycle-policy opportunity, not an on-demand runtime-eviction
capability.

Canonical FreeToken host-reclamation work merged as PR #18, merge commit
`2fc64ae7c79bdc494a52468da329ddafd0adb8ba`.

### R3 — minimum automatic planning — issue #55 — COMPLETE

Accepted result:

`R3_MINIMUM_AUTOMATIC_PLANNING_PASS`

R3 proved the minimum doctrine-shaped automatic-planning seam:

> **strategy constrains; planner chooses.**

Using multiple legal local candidates, a generic planner independently applied
technical feasibility, hard operator policy/integrity eligibility, evidence
applicability, objective ranking, and deterministic tie-breaking without
branching on Qwen/MoE/backend nouns. It selected the evidence-backed
single-resource candidate for warm decode throughput and the resident two-GPU
split for warm TTFT, while preserving technically feasible but lower-ranked
alternatives and explaining unused/excluded resources.

The planner decision and its inputs were frozen and hashed before heavyweight
realization. Selected candidates compiled through the existing strategy/runtime
seam and executed correctly under the accepted reference methodology; R3 did
not become a production scheduler or freeze a public planner/strategy API.

Accepted FreeToken R3 PR #19 merged as
`2ac72d547b2a24a3672d1b83268865db5490084d`. The accepted implementation
producer was `f2ea03738a0162f1f26c57a90e548e2d22119a3b`; the retained evidence head
was `c4b78bc993c549d055a8695e78537ff52bc7033e`.

### R4 — measured multi-node boundary primitive — issue #57 — COMPLETE

Accepted results:

`R4_MULTI_NODE_BOUNDARY_PASS`

`R4_1GBE_PRIMITIVE_CAPACITY_VIABLE`

R4 moved the accepted R2/R3 contiguous `[0,19) / [19,40)` Qwen split from
same-host transport to two physical Nodes (`inferswarm01` and `inferswarm03`)
over one persistent research-internal ordinary-TCP connection. It preserved
byte-exact generated-token correctness and frozen selected-logit identity,
strategy-semantic boundary checksums, backend-native resident execution,
disjoint state ownership/authority, clean reconciliation, #53 RELEASE, and zero
steady-state model-state movement/fallback/recapture/source fetches.

The canonical link was mechanically verified as negotiated 1000 Mb/s full
duplex, MTU 1500, direct LAN. Corrected accepted capacity evidence compares the
actual clean-arm workload wire demand—not socket-buffer timing or transport
microbenchmark capability—against the frozen 80% path margin. Peak measured
application demand was about `2.947 Mb/s` A→B and `0.0769 Mb/s` B→A versus a
`747.12 Mb/s` applicable limit derived from the lower measured sustainable TCP
direction (`933.9 Mb/s`), with zero retransmits.

Canonical provenance:

- accepted R4 physical producer:
  `e97f60b7b0120a72a7cf9926cf6a5c558782c9b2`;
- accepted corrected evidence:
  `d5735c6b5075e835e7e8118922c44a7b0cf7439b`;
- preservation branch head:
  `b2d72a36e79624028e74a2e7256f03546d4b8b5b`.

The earlier R4 evidence head `9a26fd2` is invalidated and retained only as
historical ancestry. FreeToken PR #20 is evidence-bearing but was not a sane
direct merge surface against the then-current upstream-tracking `main`; issue
#59 resolved that integration problem without rewriting accepted R4 history.

R4 establishes a measured viable **primitive capacity result** for this exact
boundary/context. It does not establish production serving, concurrency,
elasticity, failover, a permanent contiguous-block strategy, or a public wire
protocol.

---

## Current correctness-qualification sequence

R0-R5B, the pre-R3 host-capacity prerequisite, Pre-R6 integration (#64), and
external-Coordinator separation (#67) are accepted. FreeToken PR #24 merged
normally into protected `inferswarm-research` as
`84ebd2b7ae56c60292f7b9c7ca256f41f64d8b11`, preserving the final physical
producer `2bcf33f6d6e5dc9fc5c13e37e7110833cbad0fcd` and retained evidence head
`603a63bf44728814d3182191dcd87e21229e5370` in ancestry.

Historical R6 / issue #65 executed from the accepted line and remains
permanently `R6_DENSE_ARCHITECTURE_FALSIFICATION_FAIL`. Issue #71 localized the
first single-versus-distributed difference to legal backend execution on
different devices. Its accepted classification is `BACKEND_EXECUTION_LOCAL`.
The exact state and transport proofs remained intact. The localization did not
set a tolerance and did not convert R6 into a pass.

ADR 0010 / issue #72 defines the three-layer heterogeneous correctness contract:
exact integrity, qualified numerical execution equivalence, and
strategy-declared semantic output correctness. Issues #74, #77, and #79 are
complete: they froze the first prospective Gemma numerical methodology, repaired
the stress-selection semantics without changing the pre-registered margin
definition, and completed the versioned calibration/threshold/unseal tooling.

Issue #76 remains the stopped v1 qualification attempt at
`PHASE0_REFERENCE_COMPLETE / STRESS_SELECTION_BLOCKED`. Issue #81 is also
complete and remains a valid terminal `CALIBRATION_SEMANTIC_FAIL`: all 584
Phase-D cases completed on both arms with exact case identity and zero NaN/Inf,
but the strict exact-token semantic profile changed at least one greedy token in
236/576 statistical cases and 4/8 stress cases. Threshold derivation never
started, and the retained sealed holdout was never opened. PR #82 merged the
immutable #81 evidence record at
`46a5d6da6ed63722c2d43dc49edfbac6c91fd915`.

Issue #83 is complete: the semantic contract for heterogeneous greedy
decoding was accepted at
`d60b8f6c4490c91312e8d073b4ac55794bf68841` (PR #85). It prospectively
defines semantic correctness — canonical-prefix numerical replay separated
from free-running behavior, decision stability near argmax ties, the
mandatory full-vocabulary `E_full` envelope, the supplemental decision-local
`E_D` bound with fail-closed `DECISION_LOCAL_BOUND_EXCEEDED` /
`DECISION_DOMAIN_ESCAPE` gates, and preservation of the strict exact-token /
`BIT_EXACT_REQUIRED` profile.

Issue #86 is complete. It prospectively froze the first Gemma v3
implementation of the #83 decision-stability contract: fresh c86/p86/h86
corpora, `reference-top-1024-with-cutoff-ties/1`, the supplemental `E_D`, the
16-family simultaneous statistical design, frozen `ARGMAX_FIRST_MAX` semantics,
CPU-only derivation/evaluation/unseal-preflight tooling, and a fresh sealed v3
holdout. PR #87 was accepted at methodology head
`a8ec98a9fb9b673c93de5100d784ea772395efdb`.

Issue #88 is complete with immutable terminal verdict:

`V3_HOLDOUT_FAIL`

The physical campaign passed exact integrity and the new decision-stability
semantic layer throughout: 4672/4672 calibration decisions and 192/192 holdout
decisions were `SEMANTIC_PASS`, with zero `DECISION_DOMAIN_ESCAPE`, zero
`DECISION_LOCAL_BOUND_EXCEEDED`, and zero NaN/Inf. One mandatory inherited
numerical envelope nevertheless exceeded its frozen holdout limit:
`h86-03-05-01` `final-normalized-hidden-state:rms-difference` observed
`2.6800369574218053` versus limit `2.6131138414325275` (+2.56%). Under ADR 0010
and the frozen v3 conjunction, matching semantic output cannot waive that
numerical failure.

Accepted provenance:

- InferSwarm evidence PR #89 merged as
  `dc00dd933fcbdcaddffc0c9fd4fd25baf5b70da5`;
- FreeToken physical producer PR #30 merged to `inferswarm-research` as
  `5e44be50cd9ed322366a01cd5d80d958950d1ac5`;
- physical producer `560bb7e833ad4ca9386eb87799bb0aafb82b3e59`.

Issue #90 diagnosed the post-v3 numerical-envelope failure from retained
#88 evidence; its record and successor recommendation live in the
issue-#90 section below.

Issue #93 resolves the S5 doctrine question with
`NUMERICAL_CORE_TWO_TIER_DOCTRINE_ACCEPTED`: future comparators must declare a
conjunctive acceptance-bearing numerical core and mandatory retained telemetry
before physical calibration. The first Gemma family classification retains the
full-vocabulary FP32 consumer-logit family (including `E_full`) in the core and
keeps `E_D`, exact integrity, finite output, and semantic stability
acceptance-bearing; internal checkpoint families remain telemetry under the
prospective doctrine. This neither reinterprets issue #88's immutable
`V3_HOLDOUT_FAIL` nor sets v4 thresholds, samples, corpora, or a holdout. The
next gate is a prospective successor methodology freeze.

Issue #95 was accepted at `e12a6e3d5589044bace0c9555c0d364fb57a6229` with
`GEMMA_V4_PREDICTION_ALIGNED_METHODOLOGY_FROZEN`: 24 cells × 79 public
statistical cases (1896 total), a separate 48-case reference-only stress pool,
a fresh sealed one-per-cell holdout, and a direct `1/80` per-core-family /
`4/80` Bonferroni prediction statement matching the zero-core-exceedance
holdout rule. It binds ADR 0011's four acceptance-bearing scalar families
(three FP32 consumer-logit metrics plus `E_D`) separately from twelve retained
telemetry identities.

Issue #97 executed to a terminal verdict. Physical calibration (Phase A,
producer `57dfcb72…`) passed completely; the h95 holdout was unsealed once
under explicit maintainer Phase B authorization (producer `c60a4b70…`) and
produced the terminal result `V4_HOLDOUT_CORE_FAIL`: the frozen
`fp32-consumer-logits:p99-absolute-error` limit was exceeded by a single
holdout case (16.765625 vs 16.640625, +0.75%) with the semantic layer passing
192/192 and zero integrity failures. Historical #88 `V3_HOLDOUT_FAIL` remains
immutable and is not reinterpreted by this result. Full record:
`docs/qualification/gemma4-12b-it-v4-campaign-97/b/`.

Issue #105 diagnosed the #97 terminal failure from retained evidence
(raw FP32 rows for the failing case committed in-repo, producer-bound;
all 15 envelopes reproduced byte-exact through the frozen reducer).
Classification `V4_CORE_DIAGNOSIS_MIXED`: the physical phenomenon is an
ordinary heavy-tail single-case draw (no prospective applicability split;
failing cell ranks 14th of 24), but two design-level contributors made
the tail terminal — the p99 order-statistic knife edge (fails iff >1% of
the vocabulary exceeds the limit; the +0.125 exceedance is one BF16
lattice step) and a genuine assumption gap in the frozen prediction
theorem: its 4/80 = 5% Bonferroni statement is exact only under full
cross-cell exchangeability (24/1920 = 1/80 per family), while the
methodology assumes only within-cell exchangeability, under which the
correct distribution-free bound is vacuous (24/80 per family; 96/80
familywise) and the observed non-max-cell failure path was left
unbounded. Named next gate: a
statistical-contract and metric doctrine review before any v5 freeze.
Record: `docs/qualification/gemma4-12b-it-post-v4-core-diagnosis/`.

Issue #108 completed that review with
`POST_V4_STATISTICAL_METRIC_DOCTRINE_ACCEPTED`. A successor must state a
prospective campaign or marginal coverage claim with assumptions that establish
it. Pooled order-statistic prediction is allowed only for an IID frozen mixture
population. A target that requires named-cell coverage must use named-stratum
accounting. The next Gemma comparator keeps full-vocabulary FP32 consumer-logit
max-absolute and RMS gates plus `E_D` acceptance-bearing, moves p99 to mandatory
telemetry, and covers all eight canonical decisions. No v5 parameters or
physical work occurred. Record:
`docs/qualification/post-v4-statistical-metric-doctrine/`.

Issue #109 completed the prospective v5 methodology freeze with
`GEMMA_V5_CORRECTED_QUALIFICATION_METHODOLOGY_FROZEN`, instantiating #108's doctrine rather
than redefining it: `MIXTURE_POPULATION_EXCHANGEABILITY` /
`POOLED_ORDER_STATISTIC_PREDICTION` / `ZERO_EXCEEDANCE_CAMPAIGN_MIXTURE`,
validated directly against the unchanged, accepted #108
`statistical-contract.json`. A frozen 24-component (`content_class` ×
`length_regime`) mixture population, uniform weight `1/24`, is drawn IID per
case (component chosen by a SHA-256-seeded RNG keyed on the draw index) for
both arms: 1416 calibration cases (`c109-*`) from a public seed and a fresh
24-case sealed holdout (`h109-*`) from an independent secret seed — the same
generator and weights for both is what establishes their joint
exchangeability, not a shared fixed cell count (the flaw #105/#108 found in
the v1/v3/v4 balanced design). For `N=1416`/`H=24`, a calibration maximum has
strict-exceedance probability `H/(N+H)=1/60`; with the three #108-accepted
acceptance-bearing families (`fp32-consumer-logits:max-absolute-difference`,
`fp32-consumer-logits:rms-difference`, `decision_local_E_D`; p99 moved to
telemetry) the Bonferroni familywise bound is `3/60=1/20=5%`, matching v4's
95% confidence through a doctrine-compliant construction. The unchanged v4
canonical-prefix semantic gate (decision-domain construction, argmax
tie-break, `E_D` reducer) is re-exported byte-identical, not redefined. The
fresh holdout was generated once, immediately CMS-sealed
(AES-256-CBC/RSA-3072, `-binary` byte-exact round-trip verified), and its
plaintext discarded; it has never been a repository artifact. Holdout
**custody is honestly incomplete** — only one verified local custodian
exists (`holdout_state: SEALED_CUSTODY_INCOMPLETE`, `unseal_authorized:
false`) — and both the threshold deriver and the unseal preflight fail
closed against the real committed custody record until a second
independently verified custodian is established; this is an outstanding
manual action, not a placeholder. No physical execution, threshold
derivation from physical evidence, or holdout decryption occurred. The next
gate is issue #110, physical v5 execution (after custody completion).
Record: `docs/qualification/gemma4-12b-it-v5/`.

Issue #110's pre-execution phase completed the custody handoff:
`SECOND_INDEPENDENT_CUSTODY_VERIFIED` (canonical hosts `inferswarm01` and
`hermes`, distinct local storage boundaries, matching private-key /
normalized-seed / public-DER identities, `decrypt_performed: false`,
`private_material_in_repository: false`; an additional copy on
`inferswarm00` is recorded but not relied upon for the correctness-bearing
two-custodian proof) followed by `PRE_EXECUTION_CUSTODY_HANDOFF_TOOLING_REPAIR`.
The repair is additive only: the accepted #109 threshold deriver required the
custody record to hash to the accepted incomplete baseline while also
requiring two verified custodians — an unsatisfiable conjunction once
custody completes. The frozen deriver is retained byte-identical; a
deterministic builder generates `scripts/issue110_v5_thresholds.py` from it
with exactly one substitution (the custody-record hash constant replaced by
the #110 effective completed custody record's SHA-256), mechanically proven
by tests (one-line source diff, function-bytecode and constant identity).
The historical #109 custody record is retained unmodified and the effective
record reuses the frozen v5 custody schema with
`SEALED_NOT_CONSUMED`/`unseal_authorized: false`. No physical qualification
has begun: no model execution, no CUDA, no calibration, no stress or
candidate execution, and no holdout decrypt occurred. Record:
`docs/qualification/gemma4-12b-it-v5-campaign-110/`.

Issue #110 then executed to the terminal verdict `V5_QUALIFICATION_PASS`
(accepted merge `546ff9d`): after maintainer unseal authorization, the
single-use h109 holdout was consumed exactly once and produced 24/24
reference and 24/24 candidate teacher-forced passes with 192/192 semantic
identities and zero invalid attempts, within the frozen #109 limits
(adjudication SHA-256
`f024f8b3394686ff098459b657ce6dba62d7f190972663e3929ef4a574ab7a70`).
Issue #115 subsequently retained a hash-bound two-copy durable raw-evidence
archive, expunged ~729 GiB of node-local campaign scratch, and completed the
audited cleanup (accepted merge `d37bd30`). The correctness-qualification
lane therefore no longer blocks a successor dense full-integration attempt.
Records: `docs/qualification/gemma4-12b-it-v5-campaign-110/` and its
`cleanup/` area.

Issue #99 is complete on the orthogonal distribution lane: the minimum
plan-driven model artifact acquisition proof required by ADR 0009 terminated
`PLAN_DRIVEN_ARTIFACT_ACQUISITION_PASS` (see its section under the successor
evidence gates). It does not touch the #97 physical qualification lane.

Issue [#59](https://github.com/Zutfen-LLC/inferswarm/issues/59) is complete. It
established the durable FreeToken `inferswarm-research` implementation line
without rewriting accepted R4 history.

### R5A — static end-to-end multi-node serving — issue #60 — COMPLETE

Issue [#60](https://github.com/Zutfen-LLC/inferswarm/issues/60) is complete with
accepted result:

`R5A_STATIC_MULTI_NODE_SERVING_PASS`

Canonical FreeToken provenance:

- physical implementation producer:
  `60ea7bd9841a636a26bfe7f140dba04b0a562f03`;
- accepted evidence head: `136fc6385afaa0864e289746484b211f3a1fcdd8`;
- merged protected `inferswarm-research` head:
  `d9f45a9ef7b5f89800f96c54397202a7d43beb52`.

R5A proved that the pieces established separately by R0-R4 operate as one
static serving path:

```text
normal host-runtime request
  -> strategy legal candidates
  -> generic planner + current evidence/policy
  -> frozen Execution Plan
  -> multi-Node realization
  -> backend-native distributed execution
  -> correct response
```

Unlike R4, applicable network performance evidence existed. The generic
evidence/applicability rules ingested or rejected that evidence honestly, and
the planner did not hard-code a network preference simply because R5A was a
network-serving test.

Accepted retained evidence includes, under matched controls and a frozen
objective/methodology:

- request-level correctness and session isolation;
- planner candidates, evidence applicability, ranking, selected plan, and
  explanations for unused/excluded/lower-ranked resources;
- TTFT;
- prefill wall/throughput;
- decode tok/s and inter-token latency;
- complete request wall time;
- network application bytes/contribution;
- realization/startup cost;
- RAM/VRAM/materialization and staging-release accounting;
- paging/swap evidence;
- capture/replay/fallback/recapture/source-fetch invariants;
- a bounded multi-request/session concurrency arm.

R5A is **static serving**. It did not claim live plan changes, failover, or
resource joins/leaves. Its accepted context-specific median TTFT measurements
were approximately `373.6 ms` for the same-Node resident plan, `1877.5 ms` for
the two-Node resident plan, and `2630.6 ms` for the source-backed control. These
historical benchmark claims remain scoped to their frozen context.

That prerequisite unblocked R5B; R5A itself made no live
elasticity/recovery claim.

---

## Successor evidence gates

The names below describe intended sequence and questions. Concrete methodology
should be frozen only when predecessor evidence makes it knowable.

### R5B — plan epochs, scale-up/down, and recovery — issue #62 — COMPLETE

Issue [#62](https://github.com/Zutfen-LLC/inferswarm/issues/62) is complete with
accepted result:

`R5B_PLAN_EPOCH_RECOVERY_PASS`

Canonical FreeToken provenance:

- physical implementation producer:
  `7dd945a67c04198ec2d9afe782a39c90e8141f5e`;
- accepted evidence head: `b6f674b5bf0f76b9b40bd2f79e36cfc18cb6f7e6`;
- merged protected `inferswarm-research` head:
  `00ccd01fede8d2ad21ee83104f3b998c89ff9d1f`.

Exercise the execution-plan epoch and failure semantics already decided by #43
through a real serving path.

#### Scale up

Add a beneficial resource/Node while serving, characterize it, prepare a better
replacement epoch while the current epoch remains valid, and activate it at a
strategy-safe boundary when the measured benefit and policy justify the switch.

#### Scale down

Remove a required resource/Node and prove InferSwarm searches the surviving
trusted graph for the best correct feasible recovery plan—even when it must use
slower/smaller GPUs, CPU/RAM, caches/replicas, or a different legal granularity.

Service should fail only when no feasible plan exists or required authoritative
mutable state cannot be safely recovered under the declared state contract.

#### Scale back up

Return/add useful resources and demonstrate a later optimization epoch where
expected benefit warrants it.

Transparent zero-downtime failover is not a universal acceptance criterion;
correct epoch ownership, authority continuity, truthful recovery semantics, and
late-work rejection are.

R5B satisfied the resource/planner/epoch prerequisite under real changes. Its
accepted evidence remains immutable.

### Pre-R6 integration refresh — issue #64 — COMPLETE

Issue [#64](https://github.com/Zutfen-LLC/inferswarm/issues/64) refreshed the
durable FreeToken `inferswarm-research` line with the explicitly integrated
and requalified upstream target. Accepted disposition:
`PRE_R6_INTEGRATION_REQUALIFICATION_PASS` at accepted research head
`8cfcda4c44065ceba4230dc548a12696093d5177`.

### Pre-R6 external Coordinator separation — issue #67 — COMPLETE

Issue [#67](https://github.com/Zutfen-LLC/inferswarm/issues/67) proved the
Coordinator is a replaceable control-plane role rather than an implicit
compute-host role: ordinary request ingress, session identity, generic
planning, frozen Execution Plan authority, epoch coordination, and
committed-output accounting physically executed on the CPU-only VM
`inferswarm00` (no NVIDIA driver, CUDA, torch, triton, native execution
extensions, or model weights), while all model materialization and
correctness-bearing inference executed on `inferswarm01`/`inferswarm03`
over a bounded research-internal realization wire.

Accepted disposition: `EXTERNAL_COORDINATOR_SEPARATION_PASS`.

Canonical FreeToken provenance:

- final physical implementation producer:
  `2bcf33f6d6e5dc9fc5c13e37e7110833cbad0fcd`;
- accepted retained evidence head:
  `603a63bf44728814d3182191dcd87e21229e5370`;
- normal merge of FreeToken PR #24 into protected `inferswarm-research`:
  `84ebd2b7ae56c60292f7b9c7ca256f41f64d8b11`.

Evidence is retained in FreeToken `docs/inferswarm_external_coordinator/`.
The earlier physical producers `df8a429e9110…` and `84e531971d6c…` remain in
history as explicitly superseded evidence and are not the canonical gate proof.

### R6 — architecture falsification with Gemma 4 12B — issue #65 — FAILED

Historical R6 ran on its frozen FreeToken ancestry and produced
`R6_DENSE_ARCHITECTURE_FALSIFICATION_FAIL`. This result is permanent.

Before declaring a public Model Execution Strategy/planner interface stable,
validate the doctrine against a model architecture materially different from
the first Qwen sparse proving ground.

A dense model is especially useful because it removes expert sparsity as an
easy decomposition assumption.

The purpose is not necessarily to beat the Qwen benchmark. It is to ask:

- can the strategy expose legal opaque units without changing the generic
  resource ontology?
- can the planner reason without expert/router assumptions?
- do state/residency/authority semantics remain sufficient?
- does granularity remain a measured strategy choice?
- which internal interfaces were accidental first-model artifacts?

Revise internal APIs freely if the falsification test exposes a better seam;
change doctrine only if a foundational invariant itself is disproven.

Issue #71 later localized the observed numerical difference as
`BACKEND_EXECUTION_LOCAL`. It preserved byte-exact model state, inputs, and
transport. This diagnosis does not relax the historical R6 comparator.

### Heterogeneous correctness contract — issue #72 / ADR 0010 — COMPLETE

ADR 0010 defines correctness as the conjunction of exact integrity, qualified
numerical equivalence, and strategy-declared semantic output. The Model
Execution Strategy owns the comparator and semantic contract. The generic
planner consumes applicable qualification evidence before performance ranking.

### First numerical-equivalence methodology freeze — issue #74 — COMPLETE

Issue #74 prospectively froze the first Gemma/FreeToken qualification method:
576 balanced calibration prompts, reference-only stress selection, 15 numerical
envelopes, distribution-free threshold derivation, a sealed 24-case holdout,
evidence schemas, and invalid-run rules. Historical v1 artifacts remain
immutable.

### Methodology-v2 and executable tooling — issues #77 / #79 — COMPLETE

Issue #77 prospectively repaired the stress-pool eligibility semantics after the
stopped #76 attempt without changing the pre-registered min-over-8 margin
definition. Issue #79 then bound the v2 `p76-*` stress artifacts to versioned
calibration-summary, threshold-freeze, and holdout-unseal tooling while
preserving the unchanged 576-case `c74-*` statistical corpus and threshold math.

### Qualification execution — issues #76 / #81 — COMPLETE / FAILED

Issue #76 stopped before candidate execution because its v1 selector could not
handle genuine zero-margin ties. Issue #81 completed the v2 physical campaign
through full calibration and stopped correctly at `CALIBRATION_SEMANTIC_FAIL`:
236/576 statistical cases and 4/8 selected stress cases changed at least one
greedy token under the strict exact-token profile. Exact integrity passed,
NaN/Inf remained zero, thresholds were never derived, and the retained holdout
remains sealed.

### Heterogeneous greedy semantic contract — issue #83 — COMPLETE

Issue #83 accepted the prospective decision-stability semantic contract at
`d60b8f6c4490c91312e8d073b4ac55794bf68841` (PR #85). It separates
canonical-prefix numerical replay from free-running post-branch behavior,
preserves the mandatory full-vocabulary `E_full` numerical envelope, adds the
supplemental decision-local `E_D`/domain-containment/stability theorem, freezes
deterministic argmax/tie semantics, and preserves strict exact-token /
`BIT_EXACT_REQUIRED` as a separate stronger profile.

#81 remains `CALIBRATION_SEMANTIC_FAIL`; #83 did not reinterpret it.

### Gemma v3 methodology and physical qualification — issues #86 / #88 — COMPLETE / FAILED

Issue #86 froze the first executable Gemma v3 decision-stability methodology
before physical execution. Issue #88 then executed it end to end under the
frozen topology and terminated honestly with:

`V3_HOLDOUT_FAIL`

The semantic objective itself passed everywhere, including the fresh holdout,
but one mandatory `final-normalized-hidden-state:rms-difference` envelope
exceeded its frozen limit by 2.56%. Evidence PR #89 and FreeToken producer PR
#30 are merged; the failure is immutable and does not authorize threshold
tuning or rerun.

### Post-v3 numerical-envelope diagnosis — issue #90 — COMPLETE — accepted

Issue #90 is complete and **maintainer-accepted**. Terminal classification:
`V3_ENVELOPE_DIAGNOSIS_ORDINARY_TAIL`.

Acceptance record: PR #92, merged as
[`b3562c48c45d97375a815ff68cc8d7bc28802906`](https://github.com/Zutfen-LLC/inferswarm/commit/b3562c48c45d97375a815ff68cc8d7bc28802906)
("accept post-v3 envelope diagnosis"), after maintainer statistical
corrections.

Accepting the *diagnosis* changes nothing about the *verdict* it diagnoses.
Issue #88 remains permanently `V3_HOLDOUT_FAIL`, and the `h86-*` observations
remain permanently diagnostic-only. An accepted ordinary-tail explanation is
not a waiver, a tolerance, or grounds for a rerun.

Delivered via branch `issue-90-post-v3-diagnosis`: fail-closed CPU-only
diagnosis tool `scripts/issue90_post_v3_diagnosis.py` (hash-pinned to the
accepted #88/#86 evidence bytes), diagnostic record
`docs/qualification/gemma4-12b-it-post-v3-envelope-diagnosis/`
(DIAGNOSIS.md + machine-readable diagnosis-record.json), and a 17-test
CI-wired suite with hash-drift/missing-evidence negative controls.

Findings (all machine-derived from retained evidence):

- The failing observation exceeds all 584 retained calibration case values
  but only by +2.56% over the max — a smooth continuation of a multi-cell
  heavy tail (log-normal QQ R2 0.986; top-10 spans 10 cells / 5 classes).
- No pre-observable applicability split survives: leave-one-cell-out never
  rescues the limit; the failing case's own cell max ranks 12/576; token
  count correlates only 0.23. Stratified envelopes rejected for v4.
- Propagation: on the holdout arm (incl. the failing case) the spike was
  attenuated to zero downstream effect (192/192 SEMANTIC_PASS, no E_D
  breach, no domain escape); the family co-moves with E_full/E_D
  (Spearman 0.78-0.89) without any downstream breach in 584 calibration
  cases — an early-warning metric, not a demonstrated independent
  correctness path.
- Statistical audit: the v3 construction TARGETED, never GUARANTEED, zero
  holdout exceedances. Per family, P(>=1 of 24 exceeds the
  statistical-maximum limit) = 24/600 = 4.00% under pure exchangeability
  (21.4% at the stated 99% coverage; 4.00%-47.96% across 16 families;
  Bonferroni confidence 1 - 0.05/16 = 99.6875%). The acceptance rule was
  stricter than the statistical statement it was built on.

Recommended next gate: a successor methodology freeze adopting (S1) a
prospective one-sided prediction bound whose claim and acceptance rule
coincide (n >= 2700 for zero-of-24 at Bonferroni confidence, or an
explicit <=k-of-m beta-binomial rule) and (S6) two-tier
qualification-core + all-15-family telemetry, with the S5 doctrine
question (is the normalized hidden-state family still
acceptance-bearing?) settled BEFORE the freeze. No threshold values
proposed; h86-* observations permanently ineligible as future
calibration/holdout evidence.

No v4 methodology, threshold, fresh holdout, or physical campaign was
frozen from this gate. #88's `V3_HOLDOUT_FAIL` verdict is unchanged.


### Plan-driven model artifact acquisition — issue #99 — COMPLETE

Issue [#99](https://github.com/Zutfen-LLC/inferswarm/issues/99) implemented
and proved the minimum end-to-end plan-driven artifact acquisition path
required by ADR 0009 and the Model Artifact Distribution supplement. Terminal
disposition:

`PLAN_DRIVEN_ARTIFACT_ACQUISITION_PASS`

Proven on a compact CPU-only safetensors-format fixture (no accelerators, no
model runtime, isolated temporary paths): a frozen plan derives each
participant's required immutable artifacts through a model-independent core
with all model-specific LSU→range knowledge at the strategy adapter boundary;
the canonical participant begins with an empty durable cache and no local
model repository, acquires only its required byte ranges from the one
authorized loopback HTTP Source via Range requests, verifies exact
digest/provenance before publication into a content-addressed cache, stages
allow-list-planned Materializations, executes the chained two-partition
workload exactly against the operator oracle, and reconciles through the
CPU-only Coordinator (zero bulk bytes observed). A second participant reuses
verified cache hits for shared state; a restart arm reacquires nothing; a
recovery replica resumes a controlled interrupted transfer from an
identity-bound partial; ten fail-closed negative controls (corrupt bytes,
wrong provenance, missing artifact, unauthorized source, foreign partial,
unverified promotion, incomplete coverage, whole-model injection, unplanned
staging fetch, structural absence of any complete-repository feasibility
gate) all fail closed.

Mechanically retained zero invariants:

```text
unrelated_model_bytes_acquired_for_realization == 0
unexplained_full_model_dependency == 0
```

Implementation and evidence: `scripts/issue99_artifact_core.py`,
`scripts/issue99_mini_model.py`, `scripts/issue99_proof.py`, tests
`tests/test_issue99_artifact_core.py` / `tests/test_issue99_proof.py`, and the
retained record under
`docs/implementation/plan-driven-artifact-acquisition-99/`. Internal schemas,
digests, cache layout, and source descriptors remain unfrozen; no public
CAS/manifest or peer protocol was introduced, and no physical FreeToken
integration is claimed. The #97 physical qualification lane was not touched.

### Plan-driven artifact orchestration — issue #101 — COMPLETE

Issue [#101](https://github.com/Zutfen-LLC/inferswarm/issues/101) extended the
accepted #99 acquisition core to multiple participants. Terminal disposition:

`PLAN_DRIVEN_ARTIFACT_ORCHESTRATION_PASS`

Proven on a CPU-only three-Node fixture across two frozen plan epochs: verified
Node inventory, deterministic source selection, exact acquisition
authorization, peer publication, and replacement-plan deltas. Node C first
acquires from Nodes A and B and the origin; A then acquires newly published
state from C; C later acquires newly published state from A. The independent
execution references match in both epochs, and participant IDs are deliberately
distinct from Node IDs so the two are not conflated.

Implementation and evidence: `scripts/issue101_*.py`, tests
`tests/test_issue101_orchestration.py` / `tests/test_issue101_proof.py`, and the
retained record under
[`docs/implementation/plan-driven-artifact-orchestration-101/`](docs/implementation/plan-driven-artifact-orchestration-101/README.md).
No public CAS/manifest or peer protocol was frozen.

### Artifact-locality transition planning — issue #103 — COMPLETE

Issue [#103](https://github.com/Zutfen-LLC/inferswarm/issues/103) answered
whether already-acquired artifact locality may influence planning. Terminal
disposition:

`ARTIFACT_LOCALITY_TRANSITION_PLANNING_PASS`

Locality is **ranking evidence**, not a technical feasibility rule and not an
unconditional candidate preference. The canonical two-arm CPU campaign changes
only verified local inventory between arms — the legal candidate set,
technical feasibility, and the path/execution evidence stay byte-identical —
and the transition winner changes while the execution winner does not. The
planner keeps technical feasibility, policy eligibility, and integrity
eligibility separate, excludes a candidate before ranking work when a gate
fails, and leaves a feasible candidate `FEASIBLE_UNRANKED` when its ranking
evidence is missing, inapplicable, invalid, or ambiguous.

Implementation and evidence: `scripts/issue103_*.py`, tests
`tests/test_issue103_planner.py`, and the retained record under
[`docs/implementation/artifact-locality-transition-planning-103/`](docs/implementation/artifact-locality-transition-planning-103/README.md).

### R6 successor full integration attempt

Historical issue #65 remains permanently
`R6_DENSE_ARCHITECTURE_FALSIFICATION_FAIL` and is never reinterpreted. A new
successor attempt became admissible only through later correctness doctrine
(#108/#109) and terminal V5 qualification evidence (#110) plus the #115
cleanup — not by revisiting the failed campaign.

#### Current architecture-integration frontier

<!-- project-status:frontier:start -->
**[Issue #280 — AMD-only Vulkan same-request pooling (candidate-B-only result STOP; authorization spent)](https://github.com/Zutfen-LLC/inferswarm/issues/280)**

Issue #268 is accepted as R8K_QWEN_CUDA_ORDINARY_OPERATOR_PATH_PASS on exact reviewed head 438c09ff1f3fb0e161f0bbf6d8389554ab8a1515, merged as 4c6df96cd03e50fbb990256507eb859769536aad (https://github.com/Zutfen-LLC/inferswarm/issues/268#issuecomment-5979357776), and Issue #255 remains accepted as MVP_DISTRIBUTED_INFERENCE_PASS (https://github.com/Zutfen-LLC/inferswarm/issues/255#issuecomment-5974171991). Both are bounded to the homogeneous NVIDIA/CUDA two-host topology inferswarm01 RTX 3060 plus inferswarm04 RTX 3090, the exact Qwen3.8-Flash-Next-UD-IQ1_S release and llama.cpp b29c606e28a01b1bc8c1351026a0fa6e616bf6c4 lineage, fixed placement, and verified participant-local backing; they establish no capacity or speed advantage over the recorded single-host comparison. The Issue #188 roadmap priority of 2026-10-06 is AMD-only Vulkan same-request pooling: Issue #280 first, Issue #281 queued behind an accepted #280 result and an explicit CONTINUE decision, and Issue #279 (CUDA capacity/value proposal) open at lower priority as planning only. Issue #280 asks whether the two dies of one V340L can hold useful parts of one model and both execute one request through Vulkan. Its single-use candidate-B-only physical experiment terminated STOP: the cold request proved the same-request two-die mechanism, the warm request failed attribution admission, and the cold synchronized-copy share exceeded its frozen 20% screen. The result is bounded to one V340L, one small model that fits a single die, and one frozen placement; it is not a verdict on dual-die Vulkan execution in general.

- **Issue #280 candidate-B-only physical result observation:** [`STOP`](https://github.com/Zutfen-LLC/inferswarm/issues/280#issuecomment-6073758406).
- **Maintainer acceptance:** pending maintainer acceptance.
- **Recorded execution authorization:** blocked — Issue #280 has no unspent physical authorization; Issue #281 lacks a separately approved plan and physical execution authority, and Issue #279 remains planning-only. The single-use candidate-B-only authorization (https://github.com/Zutfen-LLC/inferswarm/issues/280#issuecomment-6073673930) was consumed by exactly one launch and two requests and is spent; the earlier 2-launch/4-request authorization (comment 6060425902) and the eight-launch/sixteen-request campaign authority were spent before it. Living status is informational and grants no further execution authority: an observed result, a merge, or green CI never authorizes a rerun, retry, relaunch, R1 repeat, or successor, each of which requires a new explicit maintainer decision. [Authority](https://github.com/Zutfen-LLC/inferswarm/issues/280).

- Issue #280 candidate-B-only result (comment 6073758406) executed authorization 6073673930 on accepted main c2f0396cbff20ac0c5c7ddda3412ffad43a6db26 with exactly one launch and two requests, B-cold then B-warm, a 10.479 s physical phase, and no R1 repeat, retry, replacement, or extra request. B-cold established the same-request two-die mechanism on the frozen placement (blocks 0–18 on die A; blocks 19–35 plus the tied output role on die B): die A weights 877,856,768 B (45.63%), KV 79,691,776 B, 445 completed commands; die B weights 1,046,089,728 B (54.37%), KV 71,303,168 B, 393 completed commands; forty graphs admitted; logical boundaries of 573,440 B and two host-staging legs totaling 1,146,880 B, which are logical and staging bytes rather than measured PCIe wire traffic. B-warm failed attribution admission (timeline completion identity does not match recorded event/value) and is not an admissible hardware result. Both responses passed the deterministic task rubric. B-cold synchronized copy time was 23.05% of request wall against the frozen 20% screen. Terminal STOP: the mechanism is proven for the cold request only, warm attribution failed, and no successor work is authorized.
- Issue #280 remains open and no maintainer disposition of the candidate-B-only STOP is recorded, so acceptance is pending and nothing is inferred from the result, the merged PR #296 engineering, or green CI. The result is bounded: one V340L on inferswarm05, Qwen2.5-3B-Instruct-Q4_K_M (which fits a single die, so this is a mechanism result and not a capacity result), the pinned llama.cpp b29c606e28a01b1bc8c1351026a0fa6e616bf6c4 Vulkan build with the PR #286 successor overlay, and one frozen placement. Custody is append-only: candidate-B-only evidence is retained at controller /home/zutfen/is280b-6073673930-evidence/ and host inferswarm05:/home/hermes/is280b-6073673930/ (TERMINAL.json, MANIFEST.sha256) and is not imported into this repository; the earlier r3 evidence at /home/zutfen/is280r3-evidence/ and inferswarm05:~/is280r3-physical/ is unchanged.
- Issue #289 and the merged PR #290 launcher and PR #296 kernel-verified serving-process identity mode are CPU and loopback engineering, not physical evidence; PR #296 does not change the pinned llama.cpp executable. The accepted PR #286 successor source identity and the frozen model, prompts, observer, thresholds, and STOP limits are unchanged.
- Issue #281 (V340L, RX 5600 XT and healthy RX580 Vulkan pooling) is queued behind an accepted #280 result and an explicit CONTINUE decision; neither exists, because the latest #280 result is STOP with acceptance pending. #281 has no recorded plan, plan approval, budget, or execution authorization, its first deliverable would be a concise plan, and no hardware relocation or purchase is assumed. One V340L result cannot establish multi-card scaling or justify a purchase.
- Issue #188 is roadmap authority and not an execution ticket. Its priority order is: #280, then #281 when queued, then #279 (CUDA capacity/value proposal, open and planning only). Mixed NVIDIA/AMD work is deferred, #239/R8-J remains blocked with its frozen contract and sealed holdout unchanged, and #244 is closed not-planned. No CUDA implementation or physical work is assigned.
- Research direction, not an authorization: the open capability question is a model or workload that is demonstrably infeasible under a declared single-resource envelope and is correctly executable when additional heterogeneous resources are added. It is a separate claim from GPU-residency expansion, where the single-resource comparison can still complete, and from performance. Issues #279 and #281 are the existing gates where this question would be scoped; this status creates no new prerequisite issue, experiment, or authority.
- The separately accepted #264 bounded pilot remains limited to its path-transition scope: four fresh-process units observed SUBGROUP/subgroup/32x1x1 to LARGE/hybrid/128x1x1 at output.weight, with both arms screening-variable; numerical root cause and H2/H3/H5 theorem closure remain open. Acceptance authority: https://github.com/Zutfen-LLC/inferswarm/issues/264#issuecomment-5969219338.
- The #250 predecessor remains accepted as the ARM_A_STOPS_LADDER localized boundary only; observation https://github.com/Zutfen-LLC/inferswarm/pull/251#issuecomment-5904093750 and acceptance https://github.com/Zutfen-LLC/inferswarm/issues/250#issuecomment-5904094070 remain preserved. This was not established as root cause.
- Issue #264's sole live minimal experimental selector is subgroup32→large128 hybrid for the output.weight MMV q4_K*f32 route; dimensions/types and frozen comparator identity are scoped to that candidate only. The cooperative-matrix candidate is dead; do not revive it.
- Four fresh-process units at the frozen execution head observed the actual path transition at all 10 output events per unit. BASE and candidate both differ across their two full-row digests and are screening-variable; matching candidate response tokens do not establish numerical stability or causality.
- The bounded pilot stopped at two units per arm; no third units or retry. Controller preservation verified the accepted #262 150-file inventory unchanged and 69 new retained files byte-identical across remote and local roots. The pure report's preservation field remains external-pending by design.
- Issue #266 is COMPLETED (closed completed), and PR #256 is MERGED to main as 442e2a02ce89e7fb42bceff1f7a47c8789c17733 (https://github.com/Zutfen-LLC/inferswarm/pull/256); the aggregate #254/#258/#260/#262/#264 stack is historical R8-I3C authority, not a pending review frontier. The bounded #264 result is accepted, and PR #265 merged into the aggregate producer branch as b3b28825d860b01b40f7b5697d5a50266ecaeb39 after exact-head review and Final CPU Validation on 28120bb57bfa9b8997d3d616c24e59a70f96a9af (run 37122285620). Those historical receipts are not validation receipts for the current #255 head. A source/CI/subagent PASS or additive report head grants no new physical authority. No automerge, R8-J, dead-control, or broad-matrix work is authorized.
- The completed #258 prospective theorem (merged PR #259) keeps historical A3 terminal-capability separate from hypothesis coverage: closure remains impossible, required_arms is empty, and A5 remains observationally capable but nonterminal. #260/#262/#264 use distinct instrumented source identities; their path observations do not reopen historical theorem closure.
- Issue #241 remains accepted as R8I3_COMPARATOR_V2_BLOCKED; #244 and #239 remain blocked on their Vulkan/comparator path. Issue #255's accepted capability is limited to its bounded tested homogeneous NVIDIA/CUDA two-host MVP; it establishes no numerical equivalence, mixed-vendor readiness, production readiness, or new R8-J/Vulkan execution authority. The #255 observation asserts the MVP_DISTRIBUTED_INFERENCE_PASS terminal only within that accepted scope.
<!-- project-status:frontier:end -->

The retained implementation and preflight evidence is under
[`r6-successor-dense-full-integration-117/`](docs/implementation/r6-successor-dense-full-integration-117/README.md).
The earlier #118 `ISSUE117_IMPLEMENTATION_FREEZE_BLOCKED` record remains
historical truth. The #119/#120 provenance recoveries and #121 accepted physical
preflight are additive records; they do not rewrite that result.

Issue #130 delivered the repository's deterministic finalization tooling
(pending maintainer acceptance) on this lane: one fail-closed command
(`scripts/finalize_repository.py --write` / `--check`) runs every declared
generator once in a mechanically proven topological order, rejects dependency
cycles and post-manifest writes, and proves a second pass is a byte no-op.
The authority/integrity split (records a reducer consumes are read-only
primary inputs; `producer-hashes.json` and retention manifests are terminal
indexes written last) removes the circular pinning that previously made the
Issue #117 chain require manual re-audit cascades after routine maintenance.

---

## Deferred validation targets

### GLM-5.3-Flash — issue #13

GLM-5.3-Flash remains a valuable **large heterogeneous-capacity** validation
target, not an assumption baked into the substrate.

Resume its investigation after the model-strategy and heterogeneous-capacity
foundation is strong enough to evaluate the exact pinned model honestly.

The investigation should census its real state/architecture and evaluate any
strategy authorized by the doctrine—coarse stages, local sparse placement,
mixed accelerator/RAM residency, caches/replicas, or combinations—rather than
forcing Qwen or ADR 0007 semantics onto it.

### Heterogeneous vendors

AMD/ROCm, Intel XPU/Arc, CPU-native paths, and future accelerators remain
long-term product goals.

Near-term Qwen/NVIDIA/FreeToken-specific code is acceptable when isolated
inside a research strategy/backend implementation. Vendor abstraction should be
extracted when real evidence identifies the stable seam, not invented ahead of
proof.

#### Portable accelerator backend hypothesis

InferSwarm should explicitly evaluate Vulkan as a common portable accelerator
execution substrate across NVIDIA, AMD, Intel, and other Vulkan-capable
hardware. The architectural hypothesis is that a portable Vulkan path may
provide sufficient inference performance—particularly for decode and
strategy-specific distributed workloads—to serve as a default execution
substrate, while vendor-native CUDA, HIP/ROCm, SYCL, or other backends remain
optional performance optimizations beneath the same backend-independent
resource/planner semantics.

This is **not yet a decision that Vulkan is the preferred backend**. Promotion
of Vulkan to a preferred/default backend policy requires matched InferSwarm
correctness and performance evidence, including native-versus-Vulkan comparison
on at least NVIDIA and AMD hardware and cross-vendor execution where practical.
The comparison should measure workload-relevant decode and prefill behavior,
materialization/representation cost, memory use, correctness/equivalence, and
mixed-device operation rather than relying on generic GEMM results alone.

The generic resource graph and planner must not encode CUDA, ROCm, Vulkan,
SYCL, or another execution API as hardware identity. Backend availability,
representation support, correctness qualification, and measured economics are
capabilities/evidence associated with a resource and execution strategy. A
future ADR may establish a portable baseline backend policy only after this
evidence identifies the stable execution seam and demonstrates that the
simplicity/coverage benefit is worth any measured performance cost.

### Adaptive Demand Profiles

Demand-profile learning from model-wide, profile/Swarm history, and live
structural demand is doctrine-approved. It did not block the completed R0-R5B
gates and does not block the current issue #117 integration gate.

Introduce it only when a strategy exposes a meaningful demand signal and there
are enough legal placement alternatives for adaptation to matter. It should be
possible without persistent raw prompt/response retention.

### Cache/promotion and progressive materialization

The doctrine permits executing against valid caches, streaming/progressive
promotion, and prepared materializations where strategy/backend semantics allow
it. Concrete policies should be introduced only when measured economics justify
them.

Issue #53 does not establish the current RETAIN source banks as a live-evictable
post-finalization cache; do not use that unproven lifecycle as planner capacity.

### Future NVMe/CXL/storage roles

Do not block future backing/storage resources, but do not predefine an intrinsic
NVMe tier or assume it belongs on the latency-critical hot path.

### Local topology follow-up — issue #35

The Gen3 x8 third-GPU retest remains useful hardware-causality evidence. Its
result can refine applicable resource/path evidence but does not define a
universal link-class policy or block the current issue #117 integration gate.

---

## Evidence and issue discipline

- InferSwarm issues are canonical for experiment questions, gates, and
  acceptance criteria.
- FreeToken carries focused implementation experiments and links back to the
  corresponding InferSwarm issue.
- Exact tested commits/model revisions/hardware/topology/runtime geometry are
  frozen with retained results.
- Every numeric claim follows `BENCHMARKING.md` evidence labels:
  `MEASURED`, `CALCULATED`, `ESTIMATED`, or `SPECULATIVE`.
- Microbenchmarks diagnose; end-to-end inference concludes end-to-end claims.
- A fast-but-wrong path is a bug, not a result.
- Negative results are preserved. A failed experiment changes the roadmap; it
  does not disappear from project history.
- New downstream issues should be created when prior evidence makes their
  concrete methodology/acceptance criteria knowable, rather than precreating a
  long speculative implementation ladder.

