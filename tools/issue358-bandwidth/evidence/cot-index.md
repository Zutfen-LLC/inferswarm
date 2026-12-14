# Citizens of Tech evidence index (#358, generated)

No footage recorded; pickup list (precise instructions):
- Median-selected DEF-100 attempt inferswarm358-bandwidth-20261214-A042: capture a fresh matched 100 Mbps default-sampling run uninterrupted from before Enter through completion (not a reenactment of a past run).
- Median-selected BE-100 attempt inferswarm358-bandwidth-20261214-A082: capture the matched backend-sampling 100 Mbps run the same way.
- Capture unrestricted-opening and 10 Mbps runs for both modes if footage is reshot; keep all waits intact and reconcile against the ledger timecodes.
- No footage was recorded during the timed campaign; do not label reconstructions as measurements.

Worksheet: For each run: record stopwatch time to first visible content and to completion; compare with ledger first_visible_s/completion_s; note condition, run ID and any stall >2s.

Reproduction: python3 tools/issue358-bandwidth/analyze358.py --ledger <attempt-ledger.jsonl> --out <outdir>

Representative median-selected 100 Mbps attempts: {"DEF-100": {"attempt_id": "inferswarm358-bandwidth-20261214-A042", "decode_tok_s": 4.1076381139525315, "condition_median": 4.1076381139525315, "selection_rule": "attempt whose decode_tok_s is closest to the condition median (median-selected, not best take)"}, "BE-100": {"attempt_id": "inferswarm358-bandwidth-20261214-A082", "decode_tok_s": 6.417843806184784, "condition_median": 6.49139907085855, "selection_rule": "attempt whose decode_tok_s is closest to the condition median (median-selected, not best take)"}}
