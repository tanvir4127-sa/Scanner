import json, os, time, urllib.parse, urllib.request

API = "https://data-api.binance.vision/api/v3/"
FILE = "signals.json"
SKIP = {"USDC", "FDUSD", "TUSD", "USDP", "DAI", "EUR", "USD1", "USDE", "XUSD", "BFUSD", "RLUSD"}
MIN_24H_USDT = 2_000_000   # skip thin coins
VOL_X = 3                  # volume vs 20-candle average
MAX_RISE = 6               # skip if the candle already ran more than this %


def get(path, **q):
    url = API + path + ("?" + urllib.parse.urlencode(q) if q else "")
    with urllib.request.urlopen(url, timeout=20) as r:
        return json.load(r)


def send(text):
    token, chat = os.environ["TELEGRAM_TOKEN"], os.environ["TELEGRAM_CHAT_ID"]
    data = urllib.parse.urlencode({"chat_id": chat, "text": text}).encode()
    urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data, timeout=20)


def candles(symbol, **q):
    now = time.time() * 1000
    return [k for k in get("klines", symbol=symbol, interval="15m", **q) if k[6] < now]


def check_open(log):
    for s in log:
        if s["result"]:
            continue
        ks = candles(s["symbol"], startTime=s["time"], limit=96)
        price = None
        for k in ks:
            if float(k[3]) <= s["stop"]:      # both hit in one candle counts as a loss
                price = s["stop"]
            elif float(k[2]) >= s["target"]:
                price = s["target"]
            if price:
                break
        if not price and len(ks) >= 96:       # 24h passed, close at market
            price = float(ks[-1][4])
        if price:
            pnl = (price / s["entry"] - 1) * 100 - 0.2   # minus fees
            s["result"] = round(pnl, 2)
            done = [x["result"] for x in log if x["result"] is not None]
            wins = sum(r > 0 for r in done)
            send(f"{'✅' if pnl > 0 else '❌'} {s['symbol']} closed {pnl:+.2f}%\n"
                 f"Record: {wins}/{len(done)} wins, total {sum(done):+.1f}%")


def scan(log):
    btc = candles("BTCUSDT", limit=6)
    if float(btc[-1][4]) / float(btc[-4][1]) - 1 < -0.01:
        return    # BTC is dropping, no buys
    busy = {s["symbol"] for s in log if s["time"] > (time.time() - 86400) * 1000 or s["result"] is None}
    found = []
    for t in get("ticker/24hr"):
        sym = t["symbol"]
        if (not sym.endswith("USDT") or sym[:-4] in SKIP or sym in busy
                or float(t["quoteVolume"]) < MIN_24H_USDT
                or float(t["priceChangePercent"]) > 25):
            continue
        try:
            ks = candles(sym, limit=22)
            if len(ks) < 21:
                continue
            last, prev = ks[-1], ks[-21:-1]
            o, c = float(last[1]), float(last[4])
            avg = sum(float(k[7]) for k in prev) / 20
            ratio = float(last[7]) / avg if avg else 0
            rise = (c / o - 1) * 100
            if ratio >= VOL_X and c > max(float(k[2]) for k in prev) and 0 < rise <= MAX_RISE:
                low = min(float(k[3]) for k in ks[-5:])
                risk = min(max((c - low) / c, 0.02), 0.05)
                found.append((ratio, sym, c, c * (1 - risk), c * (1 + 2 * risk), last[6] + 1))
        except Exception as e:
            print(sym, e)
    for ratio, sym, entry, stop, target, when in sorted(found, reverse=True)[:3]:
        send(f"🟢 BUY signal (spot) {sym}\nEntry: {entry:.8g}\nStop: {stop:.8g}\n"
             f"Target: {target:.8g}\nVolume: {ratio:.1f}x normal\n"
             f"Skip it if price is already 1% above entry.")
        log.append({"symbol": sym, "time": when, "entry": entry,
                    "stop": stop, "target": target, "result": None})


if __name__ == "__main__":
    log = json.load(open(FILE)) if os.path.exists(FILE) else []
    try:
        check_open(log)
        scan(log)
    finally:
        json.dump(log, open(FILE, "w"), indent=1)
