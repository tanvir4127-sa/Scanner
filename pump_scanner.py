import json, os, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

MIN_24H_VOLUME_USDT = 500_000
MAX_24H_CHANGE_PCT  = 20
VOL_SPIKE_X         = 4.0
MIN_MOVE_PCT        = 2.0
MAX_MOVE_PCT        = 10.0
STOP_PCT            = 5.0
TARGETS_PCT         = (8, 15)
COOLDOWN_MIN        = 120
SCAN_EVERY_SEC      = 60

BASE = os.getenv("BINANCE_BASE", "https://data-api.binance.vision")
STATE_FILE = "state.json"
TG_TOKEN = os.getenv("TELEGRAM_TOKEN")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID")
last_alert = {}

def load_state():
    try:
        with open(STATE_FILE) as f:
            last_alert.update(json.load(f))
    except Exception:
        pass

def save_state():
    try:
        with open(STATE_FILE, "w") as f:
            json.dump(last_alert, f)
    except Exception as e:
        print("State save error:", e)

def get(path, params=None):
    url = BASE + path + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(url, headers={"User-Agent": "scanner"})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.loads(r.read())

def notify(msg):
    print(msg, flush=True)
    if TG_TOKEN and TG_CHAT:
        try:
            data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": msg}).encode()
            urllib.request.urlopen(
                f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data, timeout=10)
        except Exception as e:
            print("Telegram error:", e)

def candidates():
    out = []
    for t in get("/api/v3/ticker/24hr"):
        s = t["symbol"]
        if not s.endswith("USDT"):
            continue
        base = s[:-4]
        if base.endswith(("UP", "DOWN", "BULL", "BEAR")):
            continue
        if base in ("USDC", "FDUSD", "TUSD", "USDP", "EUR", "DAI", "BUSD"):
            continue
        if float(t["quoteVolume"]) < MIN_24H_VOLUME_USDT:
            continue
        if float(t["priceChangePercent"]) > MAX_24H_CHANGE_PCT:
            continue
        out.append((s, float(t["priceChangePercent"])))
    return out

def check(item):
    sym, chg24 = item
    try:
        k = get("/api/v3/klines", {"symbol": sym, "interval": "5m", "limit": 25})
    except Exception:
        return None
    if len(k) < 25:
        return None
    prev = k[:-1][-20:]
    live = k[-1]
    avg_vol = sum(float(c[7]) for c in prev) / 20
    if avg_vol <= 0:
        return None
    vol_x = float(live[7]) / avg_vol
    price = float(live[4])
    ref = float(k[-4][4])
    move = (price / ref - 1) * 100
    breakout = price > max(float(c[2]) for c in prev)
    if vol_x >= VOL_SPIKE_X and MIN_MOVE_PCT <= move <= MAX_MOVE_PCT and breakout:
        return sym, price, vol_x, move, chg24
    return None

def scan():
    now = time.time()
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = [r for r in ex.map(check, candidates()) if r]
    for sym, price, vol_x, move, chg24 in results:
        if now - last_alert.get(sym, 0) < COOLDOWN_MIN * 60:
            continue
        last_alert[sym] = now
        stop = price * (1 - STOP_PCT / 100)
        t1, t2 = (price * (1 + p / 100) for p in TARGETS_PCT)
        notify(
            f"PUMP ALERT {sym}\n"
            f"Price: {price:.6g}  (+{move:.1f}% in 15m, {chg24:+.1f}% 24h)\n"
            f"Volume: {vol_x:.1f}x normal\n"
            f"Stop: {stop:.6g} (-{STOP_PCT}%)\n"
            f"Targets: {t1:.6g} / {t2:.6g}\n"
            f"Alert only - check the chart before buying."
        )

if __name__ == "__main__":
    if os.getenv("ONCE"):
        load_state()
        scan()
        save_state()
        raise SystemExit
    notify("Scanner started.")
    while True:
        try:
            scan()
        except Exception as e:
            print("Scan error:", e, flush=True)
        time.sleep(SCAN_EVERY_SEC)
