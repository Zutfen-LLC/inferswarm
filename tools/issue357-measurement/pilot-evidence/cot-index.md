# Citizens of Tech evidence index — #357 pilot (editorial scope separate from Episode 001)

No footage was captured in this pilot and none is fabricated. Demonstration
pickup instructions below are exact; run IDs are ledger attempt IDs in
`attempt-ledger.jsonl`. All numbers are from `claim-ledger.json` (generated,
never transcribed).

## Viewer questions and defensible findings

1. How long until the answer starts appearing? (first visible content)
   - Single VM: median 1.1109 s (REF1_S, attempts A002-A004).
   - Split, unshaped: 1.4412 s (SPLIT0_S, A008-A010).
   - Split, configured 100 Mbps (achieved rate unverified in this pilot):
     4.2106 s (SPLIT100_S, A015-A017).
   Caveat: first visible = first nonempty streamed delta on the collector
   clock (whitespace-inclusive in the pilot; whitespace-corrected
   visible time is >= this — see report erratum). It tracks server
   prompt-processing time approximately (see report).
2. Does backend sampling help on a slow link? Yes, measured at a configured 100 Mbps (achieved rate unverified in this pilot):
   +63.2% median decode at 100 Mbps (7.4761 vs 4.5821 tok/s, K-BS100;
   #354 measured +60.42% independently). Caveat: same-host emulated link.
3. What does a configured 100 Mbps cost without backend sampling? Retention 67.1%
   of unshaped split decode (K-100-UNSHAPED; configured rate only, achieved
   rate unverified in this pilot). Caveat: egress shaping only.

## Representative runs (by measured median, not best take)

- Single-VM reference: A003 (median-wall attempt in its cell).
- Split unshaped: A008.
- Split 100 Mbps CPU-sampled: A017.
- Split 100 Mbps backend-sampled: A022 (median decode attempt).
Protected intervals: none filmed; when filming, protect from before Enter
through completion with no cuts; keep waits intact; log priming separately.

## Timing diagram (scaled, from medians)

SPLIT100_S: prompt/first-visible ~4.21 s of 17.71 s wall.
SPLIT100BS_S: ~3.78 s of 12.21 s wall. REF1_S: ~1.11 s of 9.33 s.
Chart: `graph-decode.svg`; data: `chart-data.csv`/`chart-data.json`.

## Public-safe prompt

"What is 37 + 48? Answer with only the resulting number, nothing else."
(greedy, seed 354, 64 tokens, ignore_eos; generated text then contains
follow-on arithmetic questions — editorially, crop after the answer.)

## Reproduction (clean copy, no private access)

    python3 tools/issue357-measurement/analyze_pilot.py \
      --ledger tools/issue357-measurement/pilot-evidence/attempt-ledger.jsonl \
      --out /tmp/is357-out
    python3 -m unittest tests.test_issue357_measurement_harness -v

## Viewer worksheet (stopwatch exercise)

For each demonstration run: start the stopwatch at Enter, call out the
first visible character and the completion. Compare with the ledger
`streaming.first_visible_s` / `wall_s` for that attempt ID. Note any run
where the visible wait and the logged wait disagree by more than 0.5 s.

## Pickup list (footage not captured)

- Single-VM run, uninterrupted, counters visible, ~9 s.
- Split unshaped run, ~11 s.
- Split 100 Mbps run showing the long prompt wait, ~18 s, waits intact.
- Split 100 Mbps backend-sampled run, ~12 s.
For each: match shot ID to attempt ID, record timecodes, keep the
collector log, and reconcile visible waits with `first_visible_s`.

Missing/unverified for editorial use: bidirectional achieved rates
(calibration defect, see report), token-ID agreement (server exposed no
token IDs), any GPU or physical-LAN claim.
