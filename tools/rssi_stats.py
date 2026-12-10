#!/usr/bin/env python3
"""Summarize RSSI logs from serial_log.py: python tools/rssi_stats.py logs/*.log"""
import statistics as st
import sys

print(f"{'file':24} {'n':>5} {'mean':>6} {'sd':>5} {'min':>4} {'p10':>4} {'p50':>4} {'p90':>4} {'max':>4} {'gap>0.5s':>8} events")
for path in sys.argv[1:]:
    t, r, ev = [], [], []
    for line in open(path):
        _, _, msg = line.rstrip().partition(" ")
        f = msg.split(",")
        if f[0] == "R" and len(f) == 3:
            t.append(int(f[1])); r.append(int(f[2]))
        elif f[0] == "E" and len(f) >= 3 and f[2] in ("connect", "disconnect"):
            ev.append(f"{f[2]}@{int(f[1]) // 1000}s")
    if not r:
        print(f"{path:24} no RSSI samples {' '.join(ev)}"); continue
    q = st.quantiles(r, n=10) if len(r) > 1 else [r[0]] * 9
    gaps = sum(1 for a, b in zip(t, t[1:]) if b - a > 500)
    print(f"{path:24} {len(r):5} {st.mean(r):6.1f} {st.pstdev(r):5.1f} {min(r):4} {q[0]:4.0f} {q[4]:4.0f} {q[8]:4.0f} {max(r):4} {gaps:8} {' '.join(ev)}")
