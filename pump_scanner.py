#!/usr/bin/env python3
"""
Binance spot pump scanner v2 (ALERTS ONLY - never places orders).

MODE=live (default): scan once or loop, alert on Telegram.
MODE=backtest      : test the rules on the last ~14 days of data and report.
"""
import json, os, random, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

# ---------------- SETTINGS ----------------
MIN_24H_VOLUME_USDT = 500_000
MAX_24H_CHANGE_PCT  = 25
STOP_PCT            = 5.0
TARGET_PCT          = 8.0
COOLDOWN_MIN        = 120
STALE_MIN           = 15      # ignore signals older than this (scheduler delays)
SCAN_EVERY_SEC      = 60
FEE_PCT             = 0.2     # round trip (0.1% each side)

CFG_OLD = dict(vol_x=4.0, min_move=2.0, max_move=10.0, close_pos=0.0, trend=False, btc=False)
CFG_NEW = dict(vol_x=3.0, min_move=1.0, max_move=6.0,  close_pos=0.7, trend=True,  btc=True)
LIVE_CFG = CFG_NEW
# ------------------------------------------

BASE = os.getenv("BINANCE_BASE", "https://data-api.binance.vision")
STATE_FILE = "state.json"
TG_TOKEN = os.getenv("TELEGRAM_TOKEN")
TG_CHAT = os.getenv("TELEGRAM_CHAT_ID")
last_alert = {}
M5 = 300_000  # 5 minutes in ms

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

def http_json(url, params=None):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())

def get(path, params=None):
    return http_json(BASE + path, params)

def notify(msg):
    print(msg, flush=True)
    if TG_TOKEN and TG_CHAT:
        try:
            data = urllib.parse.urlencode({"chat_id": TG_CHAT, "text": msg}).encode()
            urllib.request.urlopen(
                f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage", data, timeout=10)
        except Exception as e:
            print("Telegram error:", e)

def conv(k):
    # compact candle: (open_time, high, low, close, quote_volume)
    return [(c[0], float(c[2]), float(c[3]), float(c[4]), float(c[7])) for c in k]

def btc_change(k):
    """% change of BTC over the last hour, given candles ending at the signal candle."""
    if len(k) < 13:
        return 0.0
    return (k[-1][3] / k[-13][3] - 1) * 100

# ---------- THE SIGNAL (used by both live and backtest) ----------
def signal(k, cfg, btc_chg=0.0):
    """k = closed candles, last one is the candle being judged. Needs 61+."""
    if len(k) < 61:
        return None
    prev = k[-21:-1]
    cur = k[-1]
    avg_vol = sum(c[4] for c in prev) / 20
    if avg_vol <= 0:
        return None
    vol_x = cur[4] / avg_vol
    price = cur[3]
    move = (price / k[-4][3] - 1) * 100
    if vol_x < cfg["vol_x"] or not (cfg["min_move"] <= move <= cfg["max_move"]):
        return None
    if price <= max(c[1] for c in prev):          # must break recent high
        return None
    rng = cur[1] - cur[2]
    pos = (price - cur[2]) / rng if rng > 0 else 1.0
    if pos < cfg["close_pos"]:                    # closed near the high, not a fakeout wick
        return None
    if cfg["trend"] and price <= sum(c[3] for c in k[-60:]) / 60:
        return None                               # not above its 5-hour average
    if cfg["btc"] and btc_chg < -1.0:
        return None                               # market is dumping
    return vol_x, move, price

# ---------------- LIVE ----------------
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
        out.append((s, float(t["priceChangePercent"]), float(t["quoteVolume"])))
    return out

def check(args):
    (sym, chg24, vol24), btc = args
    try:
        k = conv(get("/api/v3/klines", {"symbol": sym, "interval": "5m", "limit": 62}))
    except Exception:
        return None
    closed = k[:-1]                               # drop the still-forming candle
    if len(closed) < 61:
        return None
    age_min = (time.time() * 1000 - (closed[-1][0] + M5)) / 60000
    if age_min > STALE_MIN:
        return None
    s = signal(closed, LIVE_CFG, btc)
    if not s:
        return None
    return sym, s, chg24, vol24

def check_listings(now):
    """Best effort: Binance 'Will List' announcements. Silent if unreachable."""
    try:
        d = http_json("https://www.binance.com/bapi/composite/v1/public/cms/article/list/query",
                      {"type": 1, "catalogId": 48, "pageNo": 1, "pageSize": 10})
        arts = d["data"]["catalogs"][0]["articles"]
    except Exception as e:
        print("Listing check unavailable:", str(e)[:80])
        return
    for a in arts:
        title = a.get("title", "")
        key = "listing:" + title
        age_min = (now * 1000 - a.get("releaseDate", 0)) / 60000
        if "Will List" in title and age_min < 30 and key not in last_alert:
            last_alert[key] = now
            notify(f"NEW BINANCE LISTING\n{title}\n"
                   f"Listings can spike within minutes. Check the app before acting.")

def scan():
    now = time.time()
    check_listings(now)
    try:
        bk = conv(get("/api/v3/klines", {"symbol": "BTCUSDT", "interval": "5m", "limit": 62}))[:-1]
        btc = btc_change(bk)
    except Exception:
        btc = 0.0
    with ThreadPoolExecutor(max_workers=8) as ex:
        results = [r for r in ex.map(check, [(c, btc) for c in candidates()]) if r]
    for sym, (vol_x, move, price), chg24, vol24 in results:
        if now - last_alert.get(sym, 0) < COOLDOWN_MIN * 60:
            continue
        last_alert[sym] = now
        stop = price * (1 - STOP_PCT / 100)
        tgt = price * (1 + TARGET_PCT / 100)
        notify(
            f"PUMP ALERT {sym}\n"
            f"Price: {price:.6g}  (+{move:.1f}% in 15m, {chg24:+.1f}% 24h)\n"
            f"Volume: {vol_x:.1f}x normal | BTC 1h: {btc:+.1f}%\n"
            f"Stop: {stop:.6g} (-{STOP_PCT}%)  Target: {tgt:.6g} (+{TARGET_PCT}%)\n"
            f"Alert only - check the chart first."
        )

# ---------------- BACKTEST ----------------
def fetch_history(sym, days=14):
    out, end, need = [], None, days * 288
    while len(out) < need:
        p = {"symbol": sym, "interval": "5m", "limit": 1000}
        if end:
            p["endTime"] = end
        chunk = get("/api/v3/klines", p)
        if not chunk:
            break
        out = conv(chunk) + out
        end = chunk[0][0] - 1
        if len(chunk) < 1000:
            break
    return out

def simulate(cfg, data, btc_by_t, stop_pct, tgt_pct):
    rets = []
    for sym, k in data.items():
        i, last_i = 60, -999
        while i < len(k) - 1:
            if i - last_i < COOLDOWN_MIN // 5:
                i += 1
                continue
            t = k[i][0]
            now_c, old_c = btc_by_t.get(t), btc_by_t.get(t - 12 * M5)
            btc_chg = (now_c / old_c - 1) * 100 if now_c and old_c else 0.0
            if not signal(k[i - 60:i + 1], cfg, btc_chg):
                i += 1
                continue
            entry = k[i][3]
            stop, tgt = entry * (1 - stop_pct / 100), entry * (1 + tgt_pct / 100)
            ret, end_j = None, min(i + 25, len(k))
            for j in range(i + 1, end_j):
                if k[j][2] <= stop:           # stop checked first (pessimistic)
                    ret = -stop_pct
                    break
                if k[j][1] >= tgt:
                    ret = tgt_pct
                    break
            if ret is None:
                ret = (k[end_j - 1][3] / entry - 1) * 100
            rets.append(ret - FEE_PCT)
            last_i = i
            i += 1
    return rets

def stats(rets):
    n = len(rets)
    if n == 0:
        return "no signals"
    wins = sum(1 for r in rets if r > 0)
    return f"{n} trades | win {wins / n * 100:.0f}% | avg {sum(rets) / n:+.2f}% | total {sum(rets):+.0f}%"

def backtest():
    cands = candidates()
    random.seed(1)
    random.shuffle(cands)
    cands = cands[:150]
    print(f"Downloading 14 days for {len(cands)} pairs...", flush=True)
    def dl(c):
        try:
            return c[0], fetch_history(c[0])
        except Exception:
            return c[0], []
    with ThreadPoolExecutor(max_workers=6) as ex:
        data = {s: k for s, k in ex.map(dl, cands) if len(k) > 200}
    btc_by_t = {c[0]: c[3] for c in fetch_history("BTCUSDT")}
    lines = [f"BACKTEST (last ~14 days, {len(data)} pairs, fees included)"]
    for name, cfg in (("OLD rules", CFG_OLD), ("NEW rules", CFG_NEW)):
        for stop, tgt in ((3, 6), (5, 8), (5, 12)):
            r = simulate(cfg, data, btc_by_t, stop, tgt)
            lines.append(f"{name} stop {stop}% / target {tgt}%: {stats(r)}")
    lines.append("Note: only coins listed today are tested, which flatters results.")
    notify("\n".join(lines))

if __name__ == "__main__":
    if os.getenv("MODE") == "backtest":
        backtest()
        raise SystemExit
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
