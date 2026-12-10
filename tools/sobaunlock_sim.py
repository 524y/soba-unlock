#!/usr/bin/env python3
"""Replay a serial_log.py log through the presence state machine (sobaunlockd) and print transitions.

  python3 tools/sobaunlock_sim.py logs/tea.log [--present -68] [--absent -78]
"""
import argparse
import statistics as st
import time
from collections import deque

p = argparse.ArgumentParser()
p.add_argument("log")
p.add_argument("--present", type=float, default=-68, help="2s median above this -> PRESENT")
p.add_argument("--absent", type=float, default=-78, help="5s median below this -> ABSENT")
a = p.parse_args()

hms = lambda t: time.strftime("%H:%M:%S", time.localtime(t))
w2, w5 = deque(maxlen=20), deque(maxlen=50)  # 100ms samples
state, last = None, None
for line in open(a.log):
    ts, _, msg = line.rstrip().partition(" ")
    f = msg.split(",")
    t = float(ts)
    if f[0] == "E" and len(f) > 2 and f[2] == "disconnect":
        w2.clear(); w5.clear()  # no state change (same as sobaunlockd)
        print(f"{hms(t)}  (disconnect {f[3] if len(f) > 3 else ''})")
        continue
    elif f[0] == "R" and len(f) == 3 and f[2]:
        r = int(f[2]); w2.append(r); w5.append(r)
        new, why = state, ""
        if len(w2) == w2.maxlen and st.median(w2) > a.present:
            new, why = "PRESENT", f"med2s={st.median(w2):.0f}"
        elif len(w5) == w5.maxlen and st.median(w5) < a.absent:
            new, why = "ABSENT", f"med5s={st.median(w5):.0f}"
    elif f[0] == "E" and len(f) > 2 and f[2] == "connect":
        print(f"{hms(t)}  (connect)")
        continue
    else:
        continue
    if new != state:
        print(f"{hms(t)}  {state} -> {new}  {why}")
        state = new
