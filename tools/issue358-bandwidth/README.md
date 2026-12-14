# #358 bandwidth/latency characterization (collect358.py / analyze358.py)

Reuses the accepted #357 harness (`tools/issue357-measurement/measurement.py`,
unchanged: FIX1/FIX2 calibration attribution, whitespace-inclusive content
gaps + separate visible gaps, no fabricated prompt end, decode =
1000*(N-1)/predicted_ms, explicit missing reasons). #358 adds:

- Symmetric guest-local shaping with ONE matched mechanism for every shaped
  profile: `tc netem rate <R>mbit delay <added_rtt_ms/2>ms` on data-NIC egress
  in BOTH guests (each guest shapes its own egress direction; delay omitted
  at zero added RTT). Unrestricted allows the default fq_codel without experimental shaping. Readback via
  `tc qdisc show` is verified against the intended profile before any
  calibration counts (fail closed).
- Bidirectional iperf3 calibration + ping (RTT/loss both directions,
  retransmits when iperf reports them) outside timed inference, before each
  profile block. The calibration's final ledger row precedes sample
  reservation; samples carry `calibration_refs=[latest calibration for the
  identical (placement, rate, added_rtt_ms) profile]`. Failed calibration =>
  samples for that profile are retained as failed, not executed.
- Frozen plan via `collect358.py --emit-plan default|backend`: default block
  descending 1000->10, backend block ascending 10->1000 (mode switch needs a
  llama-server restart; order reversal counterbalances fast-to-slow bias),
  +5ms-at-1000 immediately after the matched 1000 zero-delay cell, one warmup
  per server lifecycle, unrestricted opening/closing brackets never pooled,
  matched 1-token/64-token diagnostic pairs (x2) per mode at unrestricted.
- Live deadline: `--live-start-epoch` (first VM startup) + budget minutes;
  no new attempt starts past the deadline.

Protocol: `campaign358-manifest.json` (conditions, preregistered
comparisons, stop rules). Commit this manifest + code before primary
measurement and record the measured implementation SHA.

## Reading the measurements

Rates in profile names are configured guest-egress limits. Calibration
fields including `achieved_*` represent iperf3 sender throughput from
`end.sum_sent`. Receiver goodput is unknown. At the 10 Mbit/s setting the
sender reported 13.8–15.7 Mbit/s. The reason remains unresolved. Future
runs should retain both sender and receiver summaries. See
[evidence/REPORT.md](evidence/REPORT.md) for timing outliers, missing cells
and the limits of transferring these results to physical networks.

## Offline replay from the repository root

```sh
  python3 tools/issue358-bandwidth/analyze358.py --ledger tools/issue358-bandwidth/evidence/sanitized-ledger.jsonl --out /tmp/issue358-replay
```

Outputs summary.json, results.csv, chart-data.json/.csv-equivalent,
claim-ledger.json, claims.txt, decode/retention/response/traffic SVGs,
sanitized-ledger.jsonl, cot-index.json/.md (no fabricated footage; pickup
list only). Retention denominator = same-mode unrestricted OPENING median;
closing drift reported separately; ≥90%/≥95% selections are among tested
rates only (no interpolation); nonmonotonic cells stay visible in the table.

Tests: python3 -m unittest tests.test_issue358_bandwidth_latency -v
(plus the 86 #357/#354 regression tests.)
