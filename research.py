#!/usr/bin/env python3
"""
Research mode: tests many pump-catching setups and exit styles on 21 days of
5m data. Tunes on the first 14 days, then checks on the last 7 UNSEEN days.
Needs pump_scanner.py in the same folder. Sends the report to Telegram.
"""
import random
from concurrent.futures import ThreadPoolExecutor
from pump_scanner import candidates, fetch_history, notify, M5

DAYS, PAIRS, TEST_DAYS = 21, 200, 7
COST = 0.3        # % per round trip: 0.2 fees + 0.1 slippage
HOLD = 48         # max candles to hold (4 hours)
COOL = 24         # candles between signals on the same coin (2 hours)
MIN_TRAIN, MIN_TEST = 50, 30
STYLES = [("fixed", 5, 8), ("trail", 3, 3), ("trail", 4, 5), ("trail", 5, 8)]

def style_name(s):
    return f"fixed stop{s[1]}/target{s[2]}" if s[0] == "fixed" else f"trailing stop{s[1]}/trail{s[2]}"

def prefix(vals):
    p = [0.0]
    for v in vals:
        p.append(p[-1] + v)
    return p

def features(k, btc):
    """For each candle that is a volume spike AND a breakout, compute descriptors."""
    n = len(k)
    Pq = prefix(c[4] for c in k)
    Pc = prefix(c[3] for c in k)
    Pr = prefix((c[1] - c[2]) / c[3] * 100 if c[3] > 0 else 0 for c in k)
    rows = []
    for i in range(60, n - 2):
        avg = (Pq[i] - Pq[i - 20]) / 20
        if avg <= 0:
            continue
        cur = k[i]
        volx = cur[4] / avg
        if volx < 2.0:
            continue
        price = cur[3]
        if price <= max(k[j][1] for j in range(i - 20, i)):
            continue                                   # no breakout
        move = (price / k[i - 3][3] - 1) * 100
        rng = cur[1] - cur[2]
        pos = (price - cur[2]) / rng if rng > 0 else 1.0
        above = price > (Pc[i + 1] - Pc[i - 59]) / 60
        prior = (Pr[i - 12] - Pr[i - 60]) / 48
        comp = ((Pr[i] - Pr[i - 12]) / 12) / prior if prior > 0 else 9.0
        t = cur[0]
        a, b = btc.get(t), btc.get(t - 12 * M5)
        bchg = (a / b - 1) * 100 if a and b else 0.0
        rows.append((i, t, volx, move, pos, above, comp, bchg))
    return rows

def build_configs():
    cfgs = []
    for X in (5, 8, 12):
        for lo, hi in ((1, 6), (2, 12)):
            cfgs.append((f"SPIKE vol>={X}x, rise {lo}-{hi}%",
                         lambda r, X=X, lo=lo, hi=hi: r[2] >= X and lo <= r[3] <= hi and r[4] >= 0.7 and r[7] > -1))
    for C in (0.5, 0.7):
        for X in (2.5, 4):
            cfgs.append((f"SQUEEZE calm<={C}, vol>={X}x",
                         lambda r, C=C, X=X: r[6] <= C and r[2] >= X and 0.5 <= r[3] <= 3 and r[4] >= 0.6 and r[7] > -1))
    return cfgs

def exit_ret(k, i, style):
    """Enter at the close of the NEXT candle (realistic delay), then manage the trade."""
    entry = k[i + 1][3]
    kind, a, b = style
    end = min(i + 2 + HOLD, len(k))
    if kind == "fixed":
        stop, tgt = entry * (1 - a / 100), entry * (1 + b / 100)
        for j in range(i + 2, end):
            if k[j][2] <= stop:                        # stop checked first (pessimistic)
                return -a - COST
            if k[j][1] >= tgt:
                return b - COST
    else:
        hi, stop = entry, entry * (1 - a / 100)
        for j in range(i + 2, end):
            if k[j][2] <= stop:
                return (stop / entry - 1) * 100 - COST
            if k[j][1] > hi:
                hi = k[j][1]
                stop = max(stop, hi * (1 - b / 100))
    last = k[end - 1][3] if end - 1 >= i + 2 else entry
    return (last / entry - 1) * 100 - COST

def analyze(data, btc):
    feats = {s: features(k, btc) for s, k in data.items()}
    split = max(k[-1][0] for k in data.values()) - TEST_DAYS * 288 * M5
    results = {}
    for name, fn in build_configs():
        sigs = []
        for s, rows in feats.items():
            last = -999
            for r in rows:
                if r[0] - last >= COOL and fn(r):
                    sigs.append((s, r[0], r[1]))
                    last = r[0]
        for st in STYLES:
            tr, te = [], []
            for s, i, t in sigs:
                (tr if t < split else te).append(exit_ret(data[s], i, st))
            results[(name, style_name(st))] = (tr, te)
    return results

def avg(x):
    return sum(x) / len(x) if x else 0.0

def fmt(r):
    if not r:
        return "0 trades"
    return f"{len(r)} trades, win {sum(1 for x in r if x > 0) / len(r) * 100:.0f}%, avg {avg(r):+.2f}%"

def report(results, npairs):
    ok = [(k, v) for k, v in results.items() if len(v[0]) >= MIN_TRAIN]
    ok.sort(key=lambda kv: -avg(kv[1][0]))
    lines = [f"RESEARCH: {npairs} coins, {DAYS} days, costs {COST}% per trade",
             "Chosen on the first 14 days, then checked on the last 7 unseen days.", ""]
    for (name, st), (tr, te) in ok[:5]:
        lines += [f"{name} | {st}", f"  train: {fmt(tr)}", f"  TEST:  {fmt(te)}"]
    both = sum(1 for tr, te in results.values()
               if len(tr) >= MIN_TRAIN and len(te) >= MIN_TEST and avg(tr) > 0 and avg(te) > 0)
    lines += ["", f"Combos profitable in BOTH periods: {both} of {len(results)}",
              "Trust a result only if TEST is positive with 30+ trades."]
    return "\n".join(lines)

def main():
    cands = candidates()
    random.seed(7)
    random.shuffle(cands)
    cands = cands[:PAIRS]
    print(f"Downloading {DAYS} days for {len(cands)} coins...", flush=True)
    def dl(c):
        try:
            return c[0], fetch_history(c[0], DAYS)
        except Exception:
            return c[0], []
    with ThreadPoolExecutor(max_workers=6) as ex:
        data = {s: k for s, k in ex.map(dl, cands) if len(k) > 1000}
    btc = {c[0]: c[3] for c in fetch_history("BTCUSDT", DAYS)}
    print("Analyzing...", flush=True)
    notify(report(analyze(data, btc), len(data)))

if __name__ == "__main__":
    main()
