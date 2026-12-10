#!/usr/bin/env python3
"""Plot one day of sobaunlockd RSSI as SVG (lock/unlock from journal, BLE disconnects).

  python3 tools/rssi_svg.py logs/sobaunlockd-20261209.log logs/rssi-20261209.svg 2026-12-09 [px_per_min=10] [trim=3]

Blue: 10 s median line and min-max band (single drops >20 dB below the 5-sample median removed).
Orange: every 10 raw samples (~1 s), sorted, drop `trim` from each end, band = min-max of the rest.
"""
import sys, time, statistics, subprocess, re
log, out, day = sys.argv[1], sys.argv[2], sys.argv[3]   # day: YYYY-MM-DD
BIN = 10
bins, disc, raw = {}, [], []
for line in open(log):
    try: ts, body = line.split(' ', 1)
    except ValueError: continue
    t = float(ts); p = body.strip().split(',')
    if p[0] == 'R': raw.append((t, int(p[2])))
    elif p[0] == 'E' and len(p) > 2 and p[2] == 'disconnect': disc.append((t, p[-1] if len(p) > 3 else ''))
# 単発の落ち込み（前後 2 サンプルを含む 5 点の中央値より DROP dB 以上低い）を捨てる
DROP, dropped = 20, 0
for i, (t, v) in enumerate(raw):
    if v < statistics.median(x for _, x in raw[max(0, i-2):i+3]) - DROP: dropped += 1; continue
    bins.setdefault(int(t // BIN), []).append(v)
base = time.mktime(time.strptime(day, '%Y-%m-%d'))
j = subprocess.run(['journalctl', '--user', '-u', 'sobaunlockd', '--since', day, '--until', day + ' 23:59:59',
                    '--no-pager', '-o', 'cat'], capture_output=True, text=True).stdout
ev = []
for l in j.splitlines():
    m = re.match(r'(\d\d):(\d\d):(\d\d) (.*)', l)
    if not m: continue
    t = base + int(m[1])*3600 + int(m[2])*60 + int(m[3]); msg = m[4]
    if 'lock-session' in msg and 'unlock' not in msg: ev.append((t, 'lock'))
    elif 'unlock-session' in msg: ev.append((t, 'unlock'))
    elif 'already locked (manual)' in msg: ev.append((t, 'manual'))
    elif 'unlocked by user' in msg: ev.append((t, 'user'))
ks = sorted(bins); t0 = ks[0]*BIN; t1 = (ks[-1]+1)*BIN
t0 = (t0 // 1800) * 1800; t1 = -(-t1 // 1800) * 1800
PXMIN = float(sys.argv[4]) if len(sys.argv) > 4 else 10   # 横軸：1 分あたりの px
TRIM = int(sys.argv[5]) if len(sys.argv) > 5 else 3        # 10 個から上下に捨てる数
L, R_, T, B = 60, 20, 40, 60
W, H = int(L + R_ + (t1 - t0) / 60 * PXMIN), 520
Y0, Y1 = -20, -100
X = lambda t: L + (t - t0) / (t1 - t0) * (W - L - R_)
Y = lambda v: T + (Y0 - v) / (Y0 - Y1) * (H - T - B)
s = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" font-family="sans-serif" font-size="12">',
     f'<rect width="{W}" height="{H}" fill="white"/>',
     f'<text x="{L}" y="22" font-size="15" font-weight="bold">RSSI {day}（{BIN} 秒ごと：線 = 中央値、青帯 = 最小〜最大、橙帯 = 10 サンプルごとに上下 {TRIM} 個を捨てた中間 {10-2*TRIM} 個。単発の落ち込み {dropped} 件を除外。空白 = 未接続・デーモン停止）</text>']
for v in range(Y0, Y1 - 1, -10):
    s.append(f'<line x1="{L}" x2="{W-R_}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="#eee"/>'
             f'<text x="{L-6}" y="{Y(v)+4:.1f}" text-anchor="end" fill="#666">{v}</text>')
t = t0
while t <= t1:
    s.append(f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{T}" y2="{H-B}" stroke="#eee"/>'
             f'<text x="{X(t):.1f}" y="{H-B+16}" text-anchor="middle" fill="#666">{time.strftime("%H:%M", time.localtime(t))}</text>')
    t += 600
for v, c, name in [(-45, '#2a9d8f', 'strong -45'), (-55, '#2a9d4f', 'present -55'), (-60, '#e9a03b', 'screen -60'),
                   (-62, '#d62828', 'absent -62'), (-75, '#7b2cbf', 'wake -75')]:
    s.append(f'<line x1="{L}" x2="{W-R_}" y1="{Y(v):.1f}" y2="{Y(v):.1f}" stroke="{c}" stroke-dasharray="5,4" stroke-width="1"/>'
             f'<text x="{W-R_-4}" y="{Y(v)-3:.1f}" text-anchor="end" fill="{c}">{name}</text>')
# segments of consecutive bins
segs, cur = [], []
for k in ks:
    if cur and k != cur[-1] + 1: segs.append(cur); cur = []
    cur.append(k)
segs.append(cur)
for seg in segs:
    xs = [X(k*BIN + BIN/2) for k in seg]
    hi = [Y(max(bins[k])) for k in seg]; lo = [Y(min(bins[k])) for k in seg]
    md = [Y(statistics.median(bins[k])) for k in seg]
    band = ' '.join(f'{x:.1f},{y:.1f}' for x, y in zip(xs, hi)) + ' ' + ' '.join(f'{x:.1f},{y:.1f}' for x, y in zip(reversed(xs), reversed(lo)))
    s.append(f'<polygon points="{band}" fill="#4a7fd0" fill-opacity="0.18"/>')
    if len(seg) == 1: s.append(f'<circle cx="{xs[0]:.1f}" cy="{md[0]:.1f}" r="1.5" fill="#1f4e9c"/>')
    else: s.append(f'<polyline points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, md))}" fill="none" stroke="#1f4e9c" stroke-width="1.2"/>')
# 生サンプル 10 個ごと（約 1 秒）に並べ替え、上下 3 個を捨てた中間 4 個の範囲を帯にする（除外前の値を使う）
chunks, cur = [], []
for t, v in raw:
    if cur and t - cur[-1][0] > 0.5: cur = []            # 間が空いたら区切り直す
    cur.append((t, v))
    if len(cur) == 10:
        m = sorted(x for _, x in cur)[TRIM:10-TRIM]; chunks.append((cur[0][0], cur[-1][0], m[0], m[-1])); cur = []
groups, g = [], []
for c in chunks:
    if g and c[0] - g[-1][1] > 1: groups.append(g); g = []
    g.append(c)
if g: groups.append(g)
for g in groups:
    top = [(X(a), Y(hi)) for a, b, lo, hi in g] + [(X(g[-1][1]), Y(g[-1][3]))]
    bot = [(X(g[-1][1]), Y(g[-1][2]))] + [(X(a), Y(lo)) for a, b, lo, hi in reversed(g)]
    s.append(f'<polygon points="{" ".join(f"{x:.1f},{y:.1f}" for x, y in top + bot)}" fill="#e76f51" fill-opacity="0.45" stroke="none"/>')
sty = {'lock': ('#d62828', '▼ lock'), 'unlock': ('#2a9d4f', '▲ unlock'), 'manual': ('#e9a03b', '● 手動lock中にABSENT'), 'user': ('#888', '● 手で unlock')}
for t, k in ev:
    c, _ = sty[k]; ch = {'lock': '▼', 'unlock': '▲'}.get(k, '●')
    s.append(f'<text x="{X(t):.1f}" y="{T+12 if k in ("lock","manual") else T+26}" text-anchor="middle" fill="{c}">{ch}</text>'
             f'<line x1="{X(t):.1f}" x2="{X(t):.1f}" y1="{T+28}" y2="{H-B}" stroke="{c}" stroke-opacity="0.35"/>')
for t, r in disc:
    s.append(f'<text x="{X(t):.1f}" y="{H-B-4}" text-anchor="middle" fill="#555" font-size="11">×</text>')
lx = L
for c, label in [v for v in sty.values()] + [('#555', '× BLE 切断')]:
    s.append(f'<text x="{lx}" y="{H-14}" fill="{c}">{label}</text>'); lx += 20 + 12 * len(label)
s.append(f'<rect x="{L}" y="{T}" width="{W-L-R_}" height="{H-T-B}" fill="none" stroke="#999"/></svg>')
open(out, 'w').write('\n'.join(s))
print(out, 'dropped', dropped, len(ks), 'bins', len(ev), 'events', len(disc), 'disconnects')
