# #357 measurement harness (measurement.py / collect_pilot.py / analyze_pilot.py)

Reusable stdlib-only pipeline for #356 child campaigns (#358-#363), built on the
corrected #354 harness (tools/issue354-evidence/harness.py): upstream decode
timing ((N-1)/predicted_ms cross-checked), numeric /proc/stat faults,
guest-local shaping, bidirectional calibration outside timed runs.

Frozen semantics (see tests/test_issue357_measurement_harness.py):
- Versioned campaign manifest validated before timing; comparisons and
  denominators preregistered; unknown condition references rejected.
- Append-only JSONL ledger: attempt IDs reserved before execution, duplicates
  and torn lines rejected; warmups/diagnostics/calibration/failed attempts are
  retained and never pooled into timed medians.
- Monotonic collector clock per interval; UTC chronology only; cross-machine
  subtraction refused. Streaming separates prompt processing, first event,
  first nonempty visible content, inter-token gaps and completion;
  nonstreaming bridge rows carry first_visible=null with reason by design.
  `inter_token_gaps_s` is computed from nonempty content-event times
  (whitespace-bearing events included; empty metadata-only events excluded);
  gaps between visible (non-whitespace) events are reported separately as
  `inter_visible_content_gaps_s`. These are SSE/stream content-event gaps,
  not proven per-token gaps: without token IDs or chunk boundaries a content
  event may coalesce or split tokens. Prompt end is not observable
  in-stream, so `prompt_processing_s` is explicit missing unless observed on
  the same clock — completion time is never substituted for it.
- Per-phase directional NIC deltas with reset/missing detection (null+reason,
  never silent zero), process CPU ticks, RSS/HWM, PSS when smaps_rollup is
  readable (else explicit missing), numeric minor/major faults, memory
  pressure, swap, guest diskstats sectors->bytes. Host physical storage
  attribution is unsupported in the pilot and recorded as missing, not invented.
- Cache-state classifier never upgrades guest-cold to cold-verified.
- Output checks are separate fields: exact text, expected answer present,
  token agreement (null without IDs), instruction adherence.
- Analysis: per-condition median/min-max only for n>=2 (F07), singleton point
  estimates withheld from narration, matched claims from frozen medians,
  deterministic SVG/CSV charts, generated (never hardcoded) claim text.
- Calibration eligibility fails closed (FIX1/FIX2): single-machine and
  unrestricted conditions are independent of calibration. For every shaped
  sample in the statistic's `source_ids`, `calibration_refs` must list at
  least one successful calibration ID. Its final ledger row must precede
  the sample's first row, including reservations. Sample, calibration and
  manifest must agree on campaign, placement, configured rate and added RTT
  (`added_rtt_ms`; omitted means zero in rate-only v1). Both achieved rates
  must be finite, positive numbers, not booleans. The pilot shaper is
  rate-only and rejects nonzero delay rather than labeling it as applied.
  Condition labels alone never assign evidence retroactively.
  Missing/failed/incomplete/unrelated/invalid calibration blocks narration
  approval for the affected claims with explicit reasons while preserving
  the numerical estimates, and generated claims distinguish configured rate
  from verified achieved rate. The collector persists configured rate,
  network profile and `calibration_refs` on future sample rows.
- Citizens of Tech: build_cot_index emits claim provenance, demonstration
  pickup list (no fabricated footage), worksheet and the offline command.

Offline regeneration (one command):
  python3 tools/issue357-measurement/analyze_pilot.py --ledger <attempt-ledger.jsonl> --out <outdir>
Regression on accepted #354 evidence:
  python3 -m unittest tests.test_issue357_measurement_harness -v
  (reproduces F01 corrected medians, F02 matched +60.416%/-2.959%, F06 slopes
  995491.81/56001.94 and 1307.14 B/interval, F07 null-statistic rules.)
