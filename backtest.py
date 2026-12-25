import os, time
from signal_bot import get, send, SKIP, MIN_24H_USDT, VOL_X, MAX_RISE

DAYS, COINS, STEP = 90, 100, 900_000


def history(sym):
    out, start = [], int((time.time() - DAYS * 86400) * 1000)
    while True:
        ks = get("klines", symbol=sym, interval="15m", startTime=start, limit=1000)
        out += [k for k in ks if k[6] < time.time() * 1000]
        if len(ks) < 1000:
            return out
        start = ks[-1][0] + STEP


def signals(sym, ks, ok):
    for i in range(96, len(ks) - 1):
        o, c = float(ks[i][1]), float(ks[i][4])
        prev = ks[i - 20:i]
        avg = sum(float(k[7]) for k in prev) / 20
        rise = (c / o - 1) * 100
        if not (avg and float(ks[i][7]) / avg >= VOL_X and 0 < rise <= MAX_RISE
                and c > max(float(k[2]) for k in prev) and ks[i][0] in ok):
            continue
        day = ks[i - 95:i + 1]
        if sum(float(k[7]) for k in day) < MIN_24H_USDT or c / float(day[0][1]) > 1.25:
            continue
        low = min(float(k[3]) for k in ks[i - 4:i + 1])
        risk = min(max((c - low) / c, 0.02), 0.05)
        yield ks[i][0], float(ks[i][7]) / avg, sym, i, c, c * (1 - risk), c * (1 + 2 * risk)


def outcome(ks, i, entry, stop, target):
    later = ks[i + 1:i + 97]
    for k in later:
        if float(k[3]) <= stop:
            return stop, k[6]
        if float(k[2]) >= target:
            return target, k[6]
    if len(later) == 96:
        return float(later[-1][4]), later[-1][6]
    return None, None


def main():
    tickers = [t for t in get("ticker/24hr")
               if t["symbol"].endswith("USDT") and t["symbol"][:-4] not in SKIP]
    tickers.sort(key=lambda t: float(t["quoteVolume"]), reverse=True)
    btc = history("BTCUSDT")
    ok = {btc[i][0] for i in range(3, len(btc))
          if float(btc[i][4]) / float(btc[i - 3][1]) - 1 >= -0.01}
    data, found = {}, []
    for t in tickers[:COINS]:
        sym = t["symbol"]
        try:
            data[sym] = history(sym)
            found += signals(sym, data[sym], ok)
        except Exception as e:
            print(sym, e)
    busy, count, results = {}, {}, []
    for when, ratio, sym, i, c, stop, target in sorted(found, key=lambda x: (x[0], -x[1])):
        if when < busy.get(sym, 0) or count.get(when, 0) >= 3:
            continue
        price, end = outcome(data[sym], i, c, stop, target)
        if price is None:
            continue
        busy[sym] = max(end, when + 96 * STEP)
        count[when] = count.get(when, 0) + 1
        # 0.2% fees + 0.2% slippage
        results.append((price / c - 1) * 100 - 0.4)
    n = len(results)
    if not n:
        report = "No trades found"
    else:
        wins = sum(r > 0 for r in results)
        half = n // 2
        report = (f"Backtest {DAYS} days, {len(data)} coins\n"
                  f"Trades: {n}\nWin rate: {wins / n * 100:.1f}%\n"
                  f"Average per trade: {sum(results) / n:+.2f}%\n"
                  f"First half avg: {sum(results[:half]) / max(half, 1):+.2f}%\n"
                  f"Second half avg: {sum(results[half:]) / (n - half):+.2f}%")
    print(report)
    if os.environ.get("TELEGRAM_TOKEN"):
        send(report)


if __name__ == "__main__":
    main()
