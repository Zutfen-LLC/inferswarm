#!/usr/bin/env python3
"""#357 offline analyzer: one documented command regenerates all derived artifacts.

Usage:
  python3 tools/issue357-measurement/analyze_pilot.py \
      --ledger <attempt-ledger.jsonl> --out <outdir> [--manifest <campaign.json>]
Outputs (deterministic, no wall-clock/head fields): summary.json, chart-data.json,
chart-data.csv, claim-ledger.json, graph-decode.svg, cot-index.json, claims.txt
"""
import argparse, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import measurement as M


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ledger", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--manifest")
    ap.add_argument("--comparisons", help="JSON list of {id,label,numerator,denominator}")
    a = ap.parse_args()
    rows = M.read_ledger(a.ledger)
    stats = M.condition_stats(rows)
    claims = M.build_claims(rows)
    if a.comparisons:
        for c in json.loads(Path(a.comparisons).read_text()):
            claims.append(M.matched_claim(c["id"], c["label"], stats[c["numerator"]], stats[c["denominator"]]))
    out = Path(a.out); out.mkdir(parents=True, exist_ok=True)
    summary = {"schema_version": 1, "campaign_ids": sorted({r.get("campaign_id") for r in rows}),
               "attempts_total": len(rows), "conditions": {k: {kk: vv for kk, vv in v.items() if kk != "values"} for k, v in sorted(stats.items())}}
    (out / "summary.json").write_text(json.dumps(summary, indent=1, sort_keys=True) + "\n")
    (out / "chart-data.json").write_text(json.dumps(stats, indent=1, sort_keys=True) + "\n")
    (out / "chart-data.csv").write_text(M.chart_csv(stats))
    (out / "claim-ledger.json").write_text(json.dumps({"schema_version": 1, "claims": claims}, indent=1, sort_keys=True) + "\n")
    (out / "graph-decode.svg").write_text(M.make_svg_bar_chart(stats, title="Median decode tok/s by condition"))
    (out / "claims.txt").write_text("\n".join(c["claim"] for c in claims) + "\n")
    pilot_runs = [{"run_id": (rows[0].get("campaign_id") if rows else "none"), "attempt_ids": [x.get("attempt_id") for x in rows]}]
    cot = M.build_cot_index(rows, claims, pilot_runs=pilot_runs)
    (out / "cot-index.json").write_text(json.dumps(cot, indent=1, sort_keys=True) + "\n")
    print(f"attempts={len(rows)} conditions={len(stats)} claims={len(claims)} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
