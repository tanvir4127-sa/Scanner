#!/usr/bin/env python3
"""
Research round 2. Tests two new ideas, with the same honest method:
  1) DIP-BUY: buy a pullback after a pump (not the pump itself). 42 days of data,
     tuned on the first 28 days, checked on the last 14 unseen days.
  2) NEW LISTINGS: buy a new USDT coin shortly after it starts trading
     (all coins listed in the last 180 days).
Needs pump_scanner.py and research.py in the same folder.
"""
import random, time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pump_scanner import get, fetch_history, notify, conv, M5
import research as R

DAYS, PAIRS, TEST_DAYS, W = 42, 200, 14, 36
STYLES = [("fixed", 3, 5), ("fixed", 5, 8), ("trail", 3, 3), ("trail", 4, 5), ("trail", 5, 8)]
SKIP = ("UP", "DOWN", "BULL", "BEAR")
STABLE = ("USDC", "FDUSD", "TUSD", "USDP", "EUR", "DAI", "BUSD")

def usdt_tickers():
    out = []
    for t in get("/api/v3/ticker/24hr"):
        s = t["symbol"]
        if s.endswith("USDT") and not s[:-4].endswith(SKIP) and s[:-4] not in STABLE:
            out.append((s, float(t["quoteVolume"])))
    return out

# ---------------- 1) DIP-BUY ----------------
def dip_rows(k, btc):
    n, rows, dq = len(k), [], deque()
    for i in range(n - 2):
        while dq and k[dq[-1]][1] <= k[i][1]:
            dq.pop()
        dq.append(i)
        while dq[0] <= i - W:
            dq.popleft()
        if i < 60:
            continue
        hi_i = dq[0]
        hi, price = k[hi_i][1], k[i][3]
        dd = (1 - price / hi) * 100
        age = i - hi_i
        if dd < 4 or dd > 15 or age < 3:
            continue
        lo = min(k[j][2] for j in range(max(0, hi_i - W), hi_i + 1))
        pump = (hi / lo - 1) * 100
        if pump < 10:
            continue
        t = k[i][0]
        a, b = btc.get(t), btc.get(t - 12 * M5)
        bchg = (a / b - 1) * 100 if a and b else 0.0
        rows.append((i, t, pump, dd, age, price > k[i - 1][3], bchg))
    return rows

def dip_configs():
    c = []
    for P in (10, 20, 35):
        for lo, hi in ((4, 8), (8, 15)):
            c.append((f"DIP after +{P}% pump, pullback {lo}-{hi}%",
                      lambda r, P=P, lo=lo, hi=hi: r[2] >= P and lo <= r[3] <= hi and r[5] and r[6] > -1))
    return c

def analyze_dips(data, btc):
    feats = {s: dip_rows(k, btc) for s, k in data.items()}
    split = max(k[-1][0] for k in data.values()) - TEST_DAYS * 288 * M5
    results = {}
    for name, fn in dip_configs():
        sigs = []
        for s, rows in feats.items():
            last = -999
            for r in rows:
                if r[0] - last >= R.COOL and fn(r):
                    sigs.append((s, r[0], r[1]))
                    last = r[0]
        for st in STYLES:
            tr, te = [], []
            for s, i, t in sigs:
                (tr if t < split else te).append(R.exit_ret(data[s], i, st))
            results[(name, R.style_name(st))] = (tr, te)
    return results

def dip_report(results, npairs):
    ok = sorted([(k, v) for k, v in results.items() if len(v[0]) >= R.MIN_TRAIN],
                key=lambda kv: -R.avg(kv[1][0]))
    lines = [f"DIP-BUY TEST: {npairs} coins, {DAYS} days, costs {R.COST}% per trade",
             "Chosen on first 28 days, checked on last 14 unseen days.", ""]
    for (name, st), (tr, te) in ok[:5]:
        lines += [f"{name} | {st}", f"  train: {R.fmt(tr)}", f"  TEST:  {R.fmt(te)}"]
    both = sum(1 for tr, te in results.values()
               if len(tr) >= R.MIN_TRAIN and len(te) >= R.MIN_TEST and R.avg(tr) > 0 and R.avg(te) > 0)
    lines += ["", f"Combos profitable in BOTH periods: {both} of {len(results)}"]
    return "\n".join(lines)

# ---------------- 2) NEW LISTINGS ----------------
def listing_report(listings):
    lines = [f"NEW-LISTING TEST: {len(listings)} coins listed in the last 180 days",
             "Buy N candles (x5 min) after trading starts. Halves = older / newer listings.", ""]
    half = len(listings) // 2
    for m in (1, 3, 6, 12):
        for st in STYLES:
            rets = [R.exit_ret(k, m, st) for _, _, k in listings if len(k) > m + 3]
            if not rets:
                continue
            h = len(rets) // 2
            lines.append(f"wait {m*5}min | {R.style_name(st)}: {R.fmt(rets)} "
                         f"(older {R.avg(rets[:h]):+.2f}%, newer {R.avg(rets[h:]):+.2f}%)")
    return "\n".join(lines)

def run_listings():
    cutoff = time.time() * 1000 - 180 * 86_400_000
    def first(s):
        try:
            k = get("/api/v3/klines", {"symbol": s, "interval": "5m", "startTime": 0, "limit": 1})
            return s, (k[0][0] if k else None)
        except Exception:
            return s, None
    syms = [s for s, _ in usdt_tickers()]
    with ThreadPoolExecutor(max_workers=6) as ex:
        new = [(s, t) for s, t in ex.map(first, syms) if t and t >= cutoff]
    def load(x):
        s, t = x
        try:
            return s, t, conv(get("/api/v3/klines", {"symbol": s, "interval": "5m", "startTime": t, "limit": 300}))
        except Exception:
            return s, t, []
    with ThreadPoolExecutor(max_workers=6) as ex:
        listings = [x for x in ex.map(load, new) if len(x[2]) >= 100]
    listings.sort(key=lambda x: x[1])
    notify(listing_report(listings))

def main():
    pool = [s for s, v in usdt_tickers() if v >= 500_000]
    random.seed(11)
    random.shuffle(pool)
    pool = pool[:PAIRS]
    print(f"Downloading {DAYS} days for {len(pool)} coins...", flush=True)
    def dl(s):
        try:
            return s, fetch_history(s, DAYS)
        except Exception:
            return s, []
    with ThreadPoolExecutor(max_workers=6) as ex:
        data = {s: k for s, k in ex.map(dl, pool) if len(k) > 2000}
    btc = {c[0]: c[3] for c in fetch_history("BTCUSDT", DAYS)}
    notify(dip_report(analyze_dips(data, btc), len(data)))
    run_listings()

if __name__ == "__main__":
    main()
