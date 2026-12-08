#!/usr/bin/env python3
"""
Pump anatomy study. Finds every 20%+ pump (within 3 hours, starting from a calm
moment) in the last 42 days, describes how they look, and checks whether ANYTHING
measurable beforehand predicts them. Features are tuned on the first 28 days and
checked on the last 14 unseen days.
Needs pump_scanner.py, research.py and research2.py in the same folder.
"""
import bisect, random, statistics, time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pump_scanner import fetch_history, notify, M5
from research2 import usdt_tickers

DAYS, TEST_DAYS, PAIRS = 42, 14, 250
FWD, PUMP_PCT, SAMPLE = 36, 20.0, 3
MIN_N, MIN_POS = 300, 20
NAMES = ["volume last hour vs 24h avg", "volume this candle vs last 20", "calm (recent range vs earlier)",
         "rise in last hour %", "% above 24h low", "% below 24h high", "24h volume $",
         "hour of day (UTC)", "BTC 1h %"]
HOUR = 7

def prefix(vals):
    p = [0.0]
    for v in vals:
        p.append(p[-1] + v)
    return p

def fwd_max(h, W):
    """out[i] = (max, index) of h[i+1..i+W]"""
    n, out, dq = len(h), [None] * len(h), deque()
    for i in range(n - 1, -1, -1):
        while dq and dq[0] > i + W:
            dq.popleft()
        out[i] = (h[dq[0]], dq[0]) if dq else None
        while dq and h[dq[-1]] <= h[i]:
            dq.pop()
        dq.append(i)
    return out

def roll_extreme(vals, W, is_max):
    out, dq = [0.0] * len(vals), deque()
    for i, v in enumerate(vals):
        if is_max:
            while dq and vals[dq[-1]] <= v:
                dq.pop()
        else:
            while dq and vals[dq[-1]] >= v:
                dq.pop()
        dq.append(i)
        while dq[0] <= i - W:
            dq.popleft()
        out[i] = vals[dq[0]]
    return out

def process(k, btc):
    """Returns (rows, events) for one coin."""
    n = len(k)
    if n < 700:
        return [], []
    h = [c[1] for c in k]; l = [c[2] for c in k]; cl = [c[3] for c in k]; q = [c[4] for c in k]
    Pq = prefix(q)
    Pr = prefix([(h[i] - l[i]) / cl[i] * 100 if cl[i] > 0 else 0 for i in range(n)])
    fm = fwd_max(h, FWD)
    mx, mn = roll_extreme(h, 288, True), roll_extreme(l, 288, False)
    rows, events, last_pos = [], [], -999
    for i in range(300, n - FWD - 1):
        price = cl[i]
        if price <= 0 or fm[i] is None:
            continue
        move1h = (price / cl[i - 12] - 1) * 100
        if move1h >= 3:
            continue                                   # already moving: not a calm start
        top, ti = fm[i]
        gain = (top / price - 1) * 100
        is_pump = gain >= PUMP_PCT
        newev = is_pump and i - last_pos > FWD
        if is_pump:
            last_pos = i
        if i % SAMPLE and not newev:
            continue
        d1 = (Pq[i - 11] - Pq[i - 299]) / 288
        d2 = (Pq[i] - Pq[i - 20]) / 20
        prior = (Pr[i - 11] - Pr[i - 59]) / 48
        if d1 <= 0 or d2 <= 0 or prior <= 0:
            continue
        t = k[i][0]
        a, b = btc.get(t), btc.get(t - 12 * M5)
        f = ((Pq[i + 1] - Pq[i - 11]) / 12 / d1, q[i] / d2,
             ((Pr[i + 1] - Pr[i - 11]) / 12) / prior, move1h,
             (price / mn[i] - 1) * 100, (1 - price / mx[i]) * 100,
             Pq[i + 1] - Pq[i - 287], (t // 3_600_000) % 24,
             (a / b - 1) * 100 if a and b else 0.0)
        if i % SAMPLE == 0:
            rows.append((t, is_pump, f))
        if newev:
            after = cl[min(ti + 12, n - 1)]
            gb = max(0.0, min(1.0, (top - after) / (top - price))) if top > price else 0.0
            events.append((gain, (ti - i) * 5, gb, f[6], f[HOUR]))
    return rows, events

def bucketer(vals, j):
    if j == HOUR:
        return None
    s = sorted(vals)
    return [s[int(len(s) * p)] for p in (0.2, 0.4, 0.6, 0.8)]

def bucket(v, th, j):
    return int(v // 4) if j == HOUR else bisect.bisect_right(th, v)

def describe(j, b, th):
    if j == HOUR:
        return f"{b*4:02d}-{b*4+4:02d}h UTC"
    g = lambda x: f"{x:.3g}"
    if b == 0:
        return f"below {g(th[0])}"
    if b == 4:
        return f"above {g(th[3])}"
    return f"{g(th[b-1])} to {g(th[b])}"

def pct(a, b):
    return a / b * 100 if b else 0.0

def study(rows, events, split):
    tr = [r for r in rows if r[0] < split]
    te = [r for r in rows if r[0] >= split]
    base_tr = pct(sum(r[1] for r in tr), len(tr))
    base_te = pct(sum(r[1] for r in te), len(te))
    ev = events
    out1 = [f"PUMP ANATOMY ({len(ev)} pumps of 20%+ within 3h, from a calm start)",
            f"Median size: +{statistics.median(e[0] for e in ev):.0f}% | peak after "
            f"{statistics.median(e[1] for e in ev):.0f} min",
            f"One hour after the peak, {statistics.median(e[2] for e in ev)*100:.0f}% of the pump "
            f"had already been given back (median)",
            f"Median 24h volume of the coin: ${statistics.median(e[3] for e in ev)/1e6:.1f}M; "
            f"{pct(sum(1 for e in ev if e[3] < 5e6), len(ev)):.0f}% had under $5M"]
    hrs = {}
    for e in ev:
        hrs[int(e[4])] = hrs.get(int(e[4]), 0) + 1
    top = sorted(hrs.items(), key=lambda x: -x[1])[:3]
    out1.append("Busiest hours UTC: " + ", ".join(f"{h:02d}h" for h, _ in top))
    ths, best = {}, []
    for j in range(len(NAMES)):
        th = bucketer([r[2][j] for r in tr], j)
        ths[j] = th
        cnt = {}
        for r in rows:
            b = bucket(r[2][j], th, j)
            c = cnt.setdefault(b, [0, 0, 0, 0])
            idx = 0 if r[0] < split else 2
            c[idx] += 1
            c[idx + 1] += r[1]
        cands = [(pct(c[1], c[0]) / base_tr if base_tr else 0, b, c) for b, c in cnt.items()
                 if c[0] >= MIN_N and c[1] >= MIN_POS]
        if cands:
            lift, b, c = max(cands)
            best.append((lift, j, b, c))
    best.sort(reverse=True)
    out2 = [f"CAN ANYTHING PREDICT THEM? Base rate: {base_tr:.2f}% of calm moments are followed "
            f"by a 20%+ pump within 3h (test period: {base_te:.2f}%).",
            "Best bucket per measure (lift = how many times more often than base):"]
    for lift, j, b, c in best[:6]:
        out2.append(f"- {NAMES[j]} {describe(j, b, ths[j])}: train {lift:.1f}x, "
                    f"TEST {pct(c[3], c[2]) / base_te if base_te else 0:.1f}x, test hit rate {pct(c[3], c[2]):.1f}%")
    top3 = best[:3]
    if len(top3) == 3:
        def ok(r):
            return all(bucket(r[2][j], ths[j], j) == b for _, j, b, _ in top3)
        ctr, cte = [r for r in tr if ok(r)], [r for r in te if ok(r)]
        out2.append(f"COMBINED top 3: train {pct(sum(r[1] for r in ctr), len(ctr)) / base_tr if base_tr else 0:.1f}x "
                    f"({len(ctr)} cases), TEST {pct(sum(r[1] for r in cte), len(cte)) / base_te if base_te else 0:.1f}x "
                    f"({len(cte)} cases), test hit rate {pct(sum(r[1] for r in cte), len(cte)):.1f}%, "
                    f"about {len(cte) * SAMPLE / TEST_DAYS:.0f} alerts/day")
    out2.append("To profit with a 5% stop you'd need a hit rate of roughly 25%+. Compare it to the hit rates above.")
    return "\n".join(out1), "\n".join(out2)

def main():
    pool = [s for s, v in usdt_tickers() if v >= 200_000]
    random.seed(21)
    random.shuffle(pool)
    pool = pool[:PAIRS]
    print(f"Downloading {DAYS} days for {len(pool)} coins...", flush=True)
    btc = {c[0]: c[3] for c in fetch_history("BTCUSDT", DAYS)}
    def dl(s):
        try:
            return fetch_history(s, DAYS)
        except Exception:
            return []
    rows, events = [], []
    with ThreadPoolExecutor(max_workers=6) as ex:
        for k in ex.map(dl, pool):
            r, e = process(k, btc)
            rows += r
            events += e
    split = time.time() * 1000 - TEST_DAYS * 86_400_000
    if not events:
        notify("No pumps found. Data may not have downloaded.")
        return
    a, b = study(rows, events, split)
    notify(a)
    notify(b)

if __name__ == "__main__":
    main()
