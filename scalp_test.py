#!/usr/bin/env python3
"""
Scalp test: can ANY simple setup hit +1-2% per trade often enough to profit?
Tests 4 entry rules x 4 stop/target combos on liquid coins (24h volume $10M+),
42 days of 5m data. Tuned on the first 28 days, checked on the last 14 unseen days.
Needs pump_scanner.py, research.py and research2.py in the same folder.
"""
import random
from concurrent.futures import ThreadPoolExecutor
from pump_scanner import fetch_history, notify
from research2 import usdt_tickers
import research as R

DAYS, TEST_DAYS, PAIRS, MIN_VOL24, COOL = 42, 14, 80, 10_000_000, 12
R.HOLD = 24        # exit after 2 hours at most
R.COST = 0.25      # % per round trip (0.2 fees + 0.05 slippage on liquid coins)
STYLES = [("fixed", 1, 1), ("fixed", 1.5, 1.5), ("fixed", 1.5, 2), ("fixed", 1, 2)]  # (stop%, target%)
RULES = ["RANDOM entry (baseline)", "DIP in uptrend", "OVERSOLD bounce (RSI<25)", "BREAKOUT of 2h high + volume"]

def prefix(vals):
    p = [0.0]
    for v in vals:
        p.append(p[-1] + v)
    return p

def signals(k):
    n = len(k)
    c = [x[3] for x in k]; h = [x[1] for x in k]; q = [x[4] for x in k]
    Pc, Pq = prefix(c), prefix(q)
    rsi, ag, al = [50.0] * n, 0.0, 0.0
    for i in range(1, n):
        ch = c[i] - c[i - 1]
        g, l = max(ch, 0), max(-ch, 0)
        if i <= 14:
            ag += g / 14; al += l / 14
        else:
            ag = (ag * 13 + g) / 14; al = (al * 13 + l) / 14
        if i >= 14:
            rsi[i] = 100.0 if al == 0 else 100 - 100 / (1 + ag / al)
    out = []
    for i in range(150, n - 2):
        if i % 20 == 0:
            out.append((0, i))
        sma = (Pc[i + 1] - Pc[i - 143]) / 144
        if c[i] > sma and (1 - c[i] / max(h[i - 5:i + 1])) * 100 >= 1.0 and c[i] > c[i - 1]:
            out.append((1, i))
        if rsi[i] < 25 and c[i] > c[i - 1]:
            out.append((2, i))
        avgv = (Pq[i] - Pq[i - 20]) / 20
        if avgv > 0 and q[i] >= 2 * avgv and c[i] > max(h[i - 24:i]):
            out.append((3, i))
    return out

def run(data, split):
    res = {}
    for sym, k in data.items():
        last = {}
        for r, i in signals(k):
            if i - last.get(r, -99) < COOL:
                continue
            last[r] = i
            t = k[i][0]
            for st in STYLES:
                ret = R.exit_ret(k, i, st)
                res.setdefault((r, st), ([], []))[0 if t < split else 1].append(ret)
    return res

def report(res):
    msgs, both = [], 0
    for chunk in ((0, 1), (2, 3)):
        lines = ["SCALP TEST (costs " + str(R.COST) + "% per trade, max 2h hold)"]
        for r in chunk:
            for st in STYLES:
                tr, te = res.get((r, st), ([], []))
                lines.append(f"{RULES[r]} | stop {st[1]}% / target {st[2]}%\n  train: {R.fmt(tr)}\n  TEST: {R.fmt(te)}")
        msgs.append("\n".join(lines))
    for (tr, te) in res.values():
        if len(tr) >= 50 and len(te) >= 30 and R.avg(tr) > 0 and R.avg(te) > 0:
            both += 1
    need = ", ".join(f"stop {a}/target {b}: {(a + R.COST) / (a + b) * 100:.0f}%" for _, a, b in STYLES)
    msgs.append(f"Profitable in BOTH periods: {both} of {len(res)}\n"
                f"Win rate needed just to break even: {need}")
    return msgs

def main():
    pool = [s for s, v in usdt_tickers() if v >= MIN_VOL24]
    random.seed(5)
    random.shuffle(pool)
    pool = pool[:PAIRS]
    print(f"Downloading {DAYS} days for {len(pool)} liquid coins...", flush=True)
    def dl(s):
        try:
            return s, fetch_history(s, DAYS)
        except Exception:
            return s, []
    with ThreadPoolExecutor(max_workers=6) as ex:
        data = {s: k for s, k in ex.map(dl, pool) if len(k) > 2000}
    split = max(k[-1][0] for k in data.values()) - TEST_DAYS * 288 * 300_000
    for m in report(run(data, split)):
        notify(m)

if __name__ == "__main__":
    main()
