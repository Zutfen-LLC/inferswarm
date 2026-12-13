#!/usr/bin/env python3
"""Regenerate corrected #354 graphs (SVG, stdlib only) from chart-data.json.

Run after analyze_corrected.py. PNGs in this directory are rendered from
these SVGs with ImageMagick (`magick -density 150 x.svg x.png`); SVG is the
deterministic source. Bandwidth graph: achieved mean rate per direction
(log scale), CPU-sampled series plus the matched backend-sampled point at
100 Mbps configured. RTT graph: matched N1 (tbf, no added delay) vs N3
(netem +5 ms) at equal configured 1000 Mbps.
"""
import json
import math
from pathlib import Path

EV = Path(__file__).resolve().parent
DATA = json.loads((EV / "chart-data.json").read_text())


def svg_bw():
    bw = DATA["bandwidth"]
    pts = [p for p in bw["points"] if not p["backend_sampling"]]
    bs = next(p for p in bw["points"] if p["backend_sampling"])
    W, H = 900, 520
    L, R, T, B = 90, 30, 40, 80
    x0, x1 = math.log10(10), math.log10(40000)
    y0, y1 = 0, 8.5

    def X(v):
        return L + (math.log10(v) - x0) / (x1 - x0) * (W - L - R)

    def Y(v):
        return H - B - (v - y0) / (y1 - y0) * (H - T - B)

    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif">',
         f'<rect width="{W}" height="{H}" fill="white"/>',
         f'<text x="{W/2}" y="24" font-size="19" text-anchor="middle" font-weight="bold">Qwen4-35B-A3B Q4_K_M distributed decode vs bandwidth (corrected)</text>',
         f'<text x="{W/2}" y="{H-12}" font-size="15" text-anchor="middle">achieved mean rate per direction (Mbps, log scale), symmetric guest-local tc; decode = upstream predicted_per_second</text>',
         f'<text x="22" y="{H/2}" font-size="15" text-anchor="middle" transform="rotate(-90 22 {H/2})">decode tok/s (median, whiskers=range)</text>',
         ]
    for gy in range(0, 9):
        s.append(f'<line x1="{L}" y1="{Y(gy)}" x2="{W-R}" y2="{Y(gy)}" stroke="#ddd"/>')
        s.append(f'<text x="{L-8}" y="{Y(gy)+5}" font-size="13" text-anchor="end">{gy}</text>')
    for gx, lab in [(25, "25"), (100, "100"), (1000, "1000"), (21602, "unshaped")]:
        s.append(f'<line x1="{X(gx)}" y1="{T}" x2="{X(gx)}" y2="{H-B}" stroke="#eee"/>')
        s.append(f'<text x="{X(gx)}" y="{H-B+22}" font-size="13" text-anchor="middle">{lab}</text>')
    s.append(f'<line x1="{L}" y1="{T}" x2="{L}" y2="{H-B}" stroke="black"/><line x1="{L}" y1="{H-B}" x2="{W-R}" y2="{H-B}" stroke="black"/>')
    thr = bw["ninety_pct_of_n0_tok_s"]
    s.append(f'<line x1="{L}" y1="{Y(thr)}" x2="{W-R}" y2="{Y(thr)}" stroke="#d33" stroke-dasharray="6,4"/>')
    s.append(f'<text x="{W-R-6}" y="{Y(thr)-8}" font-size="13" text-anchor="end" fill="#d33">90% of unrestricted N0 ({thr:.2f} tok/s)</text>')
    path = "M" + " L".join(f"{X(p['achieved_mbps_mean']):.1f},{Y(p['decode_median_tok_s']):.1f}" for p in pts)
    s.append(f'<path d="{path}" fill="none" stroke="#06c" stroke-width="2.5"/>')
    for p in pts:
        x, y = X(p["achieved_mbps_mean"]), Y(p["decode_median_tok_s"])
        lo, hi = p["decode_range_tok_s"]
        s.append(f'<line x1="{x}" y1="{Y(lo)}" x2="{x}" y2="{Y(hi)}" stroke="#06c" stroke-width="2"/>')
        s.append(f'<circle cx="{x}" cy="{y}" r="6" fill="#06c"/>')
        s.append(f'<text x="{x}" y="{y-14}" font-size="14" text-anchor="middle" font-weight="bold">{p["decode_median_tok_s"]:.2f}</text>')
    x, y = X(bs["achieved_mbps_mean"]), Y(bs["decode_median_tok_s"])
    lo, hi = bs["decode_range_tok_s"]
    s.append(f'<line x1="{x}" y1="{Y(lo)}" x2="{x}" y2="{Y(hi)}" stroke="#080" stroke-width="2"/>')
    s.append(f'<circle cx="{x}" cy="{y}" r="6" fill="#080"/>')
    s.append(f'<text x="{x+52}" y="{y+4}" font-size="14" fill="#080" font-weight="bold">{bs["decode_median_tok_s"]:.2f} backend sampling @100 Mbps (matched N2BS)</text>')
    s.append('</svg>')
    return "\n".join(s)


def svg_rtt():
    rtt = DATA["rtt_matched"]
    pts = [(p["achieved_rtt_avg_ms"], p["decode_median_tok_s"], p["profile"]) for p in rtt["points"]]
    W, H = 900, 520
    L, R, T, B = 90, 30, 40, 80
    x0, x1 = -0.5, 6.5
    y0, y1 = 5.5, 7.2

    def X(v):
        return L + (v - x0) / (x1 - x0) * (W - L - R)

    def Y(v):
        return H - B - (v - y0) / (y1 - y0) * (H - T - B)

    s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif">',
         f'<rect width="{W}" height="{H}" fill="white"/>',
         f'<text x="{W/2}" y="24" font-size="19" text-anchor="middle" font-weight="bold">Decode vs RTT at 1000 Mbps configured (matched N1 vs N3)</text>',
         f'<text x="{W/2}" y="{H-12}" font-size="15" text-anchor="middle">measured RTT avg (ms); N1 tbf no added delay, N3 netem +5 ms RTT (2.5 ms/direction)</text>',
         f'<text x="22" y="{H/2}" font-size="15" text-anchor="middle" transform="rotate(-90 22 {H/2})">decode tok/s (median, upstream)</text>',
         ]
    for gy in [5.5, 6.0, 6.5, 7.0]:
        s.append(f'<line x1="{L}" y1="{Y(gy)}" x2="{W-R}" y2="{Y(gy)}" stroke="#ddd"/>')
        s.append(f'<text x="{L-8}" y="{Y(gy)+5}" font-size="13" text-anchor="end">{gy}</text>')
    for gx in range(0, 7):
        s.append(f'<line x1="{X(gx)}" y1="{T}" x2="{X(gx)}" y2="{H-B}" stroke="#eee"/>')
        s.append(f'<text x="{X(gx)}" y="{H-B+22}" font-size="13" text-anchor="middle">{gx}</text>')
    s.append(f'<line x1="{L}" y1="{T}" x2="{L}" y2="{H-B}" stroke="black"/><line x1="{L}" y1="{H-B}" x2="{W-R}" y2="{H-B}" stroke="black"/>')
    path = "M" + " L".join(f"{X(x):.1f},{Y(y):.1f}" for x, y, _ in pts)
    s.append(f'<path d="{path}" fill="none" stroke="#06c" stroke-width="2.5"/>')
    labels = {"N1": "N1 tbf 1000 Mbps (matched control)", "N3": "N3 netem +5 ms RTT"}
    for x, y, prof in pts:
        s.append(f'<circle cx="{X(x)}" cy="{Y(y)}" r="6" fill="#06c"/>')
        if prof == "N3":
            s.append(f'<text x="{X(x)-12}" y="{Y(y)-12}" font-size="14" text-anchor="end" font-weight="bold">{labels[prof]}: {y:.2f}</text>')
        else:
            s.append(f'<text x="{X(x)+10}" y="{Y(y)-12}" font-size="14" font-weight="bold">{labels[prof]}: {y:.2f}</text>')
    s.append(f'<text x="{L+10}" y="{T+22}" font-size="14">penalty {rtt["latency_penalty_pct"]:.2f}%; token-time diff {rtt["token_time_difference_ms"]:.2f} ms (measured RTT diff {rtt["measured_rtt_difference_ms"]:.2f} ms; no exact serial-count claim)</text>')
    s.append('</svg>')
    return "\n".join(s)


if __name__ == "__main__":
    (EV / "graph-bandwidth.svg").write_text(svg_bw() + "\n")
    (EV / "graph-rtt.svg").write_text(svg_rtt() + "\n")
    print("svg written")
