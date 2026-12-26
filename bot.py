import os, sys, json, time, signal, requests, threading
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")
UPDATE_PIN = "2026"

TRADES_FILE, SENT_FILE, CONFIG_FILE, BOT_FILE = [
    os.path.join(BASE_DIR, f) for f in ("trades.json", "sent.json", "config.json", "bot.py")
]
ALGERIA_TZ = timezone(timedelta(hours=1))
file_lock = threading.Lock()

DEFAULT_CFG = {
    "tf": "5m", "coins": 30, "tp1": 1.5, "tp2": 3.0, "sl": 1.0,
    "window": 45, "btc_filter": True, "swing_mode": True,
    "last_upd": 0, "stats": {"tp2": 0, "be": 0, "sl": 0}
}

def load_json(p, d=None):
    with file_lock:
        try:
            if os.path.exists(p):
                with open(p, "r", encoding="utf-8") as f:
                    return json.load(f)
        except Exception:
            pass
    return d if d is not None else {}

def save_json(p, d):
    with file_lock:
        try:
            with open(p, "w", encoding="utf-8") as f:
                json.dump(d, f, ensure_ascii=False)
        except Exception as e:
            print("Save Error:", e)

cfg = {**DEFAULT_CFG, **load_json(CONFIG_FILE, {})}
if "stats" not in cfg:
    cfg["stats"] = {"tp2": 0, "be": 0, "sl": 0}

active_trades, last_sent_candle = load_json(TRADES_FILE), load_json(SENT_FILE)
symbols, last_heartbeat, last_symbols_update, first_run = [], 0, 0, True

def tg_url(m):
    return f"https://telegram.org{TELEGRAM_TOKEN}/{m}"

def send_alert(msg):
    try:
        requests.post(tg_url("sendMessage"), json={"chat_id": CHAT_ID, "text": msg}, timeout=10)
    except Exception as e:
        print("TG Error:", e)

def trigger_auto_restart():
    def _restart():
        time.sleep(2)
        try:
            os.kill(os.getppid(), signal.SIGHUP)
        except Exception:
            pass
        try:
            os.execv(sys.executable, [sys.executable] + sys.argv)
        except Exception:
            os._exit(0)
    threading.Thread(target=_restart, daemon=True).start()

def process_telegram_commands():
    global symbols, last_symbols_update
    try:
        res = requests.get(tg_url("getUpdates"), params={"offset": cfg.get("last_upd", 0) + 1, "timeout": 2}, timeout=6).json()
        if not res.get("ok"):
            return
        changed = False
        for upd in res.get("result", []):
            cfg["last_upd"], changed = upd["update_id"], True
            msg = upd.get("message", {})
            if str(msg.get("chat", {}).get("id")) != str(CHAT_ID):
                continue
            doc = msg.get("document")
            if doc and doc.get("file_name", "").endswith(".py"):
                if msg.get("caption", "").strip() != UPDATE_PIN:
                    send_alert("⚠️ تم رفض التحديث: اكتب كلمة السر (2026) في وصف الملف!")
                    continue
                fp = requests.get(tg_url("getFile"), params={"file_id": doc["file_id"]}, timeout=10).json()["result"]["file_path"]
                content = requests.get(f"https://telegram.org{TELEGRAM_TOKEN}/{fp}", timeout=15).content.decode("utf-8")
                with open(BOT_FILE, "w", encoding="utf-8") as f:
                    f.write(content)
                save_json(CONFIG_FILE, cfg)
                send_alert("🔄 تم تحديث ملف bot.py بنجاح! جاري إعادة تشغيل السيرفر تلقائياً خلال ثوانٍ...")
                trigger_auto_restart()
                return
            parts = msg.get("text", "").strip().split()
            if not parts:
                continue
            cmd = parts[0].lower()
            if cmd in ("/help", "/start"):
                send_alert(
                    "🎛️ أوامر التحكم (SMMA20 x SMA20 + BB Squeeze + Fractals):\n"
                    "/status - الإعدادات والصفقات النشطة\n"
                    "/stats - إحصائيات الربح والخسارة\n"
                    "/swing on|off - أهداف القمم والقيعان / نسب ثابتة\n"
                    "/btc on|off - فلتر اتجاه البيتكوين\n"
                    "/coins 30 - عدد العملات | /tf 5m - الفريم\n"
                    "/tp1 1.5 | /tp2 3.0 | /sl 1.0\n"
                    "/window 45 - نافذة البحث\n"
                    "/restart - إعادة تشغيل السيرفر يدوياً"
                )
            elif cmd == "/restart":
                save_json(CONFIG_FILE, cfg)
                send_alert("🔄 جاري إعادة تشغيل السيرفر الآن...")
                trigger_auto_restart()
                return
            elif cmd == "/status":
                tt = "\n".join([f"• #{s}: دخول {d['entry']:.8g} | SL {d['sl']:.8g}" for s, d in active_trades.items()]) or "لا توجد صفقات نشطة"
                btc_txt = "مفعّل 🛡️" if cfg.get("btc_filter", True) else "متوقف ⚠️"
                sw_txt = "القمم والقيعان (Fractals) 🏔️" if cfg.get("swing_mode", True) else f"نسب ثابتة ({cfg['tp1']}% / {cfg['tp2']}%)"
                send_alert(
                    f"📊 حالة البوت (SMMA20 x BB + Fractals):\n"
                    f"⏱ الفريم: {cfg['tf']} | أسرع {cfg['coins']} عملة 🔥\n"
                    f"🎯 نظام الأهداف: {sw_txt}\n"
                    f"₿ فلتر BTC: {btc_txt}\n"
                    f"🔎 النافذة: {cfg['window']} شمعة\n\n"
                    f"📌 الصفقات ({len(active_trades)}):\n{tt}"
                )
            elif cmd == "/stats":
                st = cfg["stats"]
                tot = st["tp2"] + st["be"] + st["sl"]
                wr = ((st["tp2"] + st["be"]) / tot * 100) if tot > 0 else 0
                send_alert(f"📈 إحصائيات الأداء:\n🏆 TP2: {st['tp2']} | 🛡️ تأمين: {st['be']} | ❌ SL: {st['sl']}\n📊 المغلقة: {tot} | نسبة النجاح والحماية: {wr:.1f}%")
            elif len(parts) == 2:
                val = parts[1].lower()
                if cmd == "/btc" and val in ("on", "off"):
                    cfg["btc_filter"] = (val == "on")
                elif cmd == "/swing" and val in ("on", "off"):
                    cfg["swing_mode"] = (val == "on")
                elif cmd == "/coins":
                    cfg["coins"], last_symbols_update = max(10, min(150, int(val))), 0
                elif cmd == "/window":
                    cfg["window"] = max(20, min(120, int(val)))
                elif cmd in ("/tp1", "/tp2", "/sl"):
                    cfg[cmd[1:]] = float(val)
                elif cmd == "/tf" and val in ("1m", "3m", "5m", "15m", "30m", "1h", "4h"):
                    cfg["tf"] = val
                else:
                    continue
                send_alert(f"✅ تم تحديث {cmd} إلى {val} وحفظه!")
        if changed:
            save_json(CONFIG_FILE, cfg)
    except Exception as e:
        print("CMD Error:", e)

def get_top_volatile_symbols(limit):
    try:
        data = requests.get("https://binance.vision", timeout=10).json()
        ex = {"USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "BUSDUSDT", "USDPUSDT", "DAIUSDT", "EURUSDT", "USDEUSDT", "USD1USDT", "XUSDUSDT", "EURIUSDT", "AEURUSDT"}
        pairs = [
            i for i in data
            if i["symbol"].endswith("USDT")
            and i["symbol"] not in ex
            and not any(x in i["symbol"] for x in ["UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT"])
            and float(i.get("quoteVolume", 0)) >= 1000000
            and float(i.get("bidPrice", 0)) > 0
        ]
        def volatility_score(item):
            high = float(item.get("highPrice", 0))
            low = float(item.get("lowPrice", 0))
            change = abs(float(item.get("priceChangePercent", 0)))
            swing = ((high - low) / low * 100) if low > 0 else 0
            return (swing * 0.6) + (change * 0.4)

        sorted_pairs = sorted(pairs, key=volatility_score, reverse=True)
        return [i["symbol"] for i in sorted_pairs[:limit]]
    except Exception:
        return ["PEPEUSDT", "DOGEUSDT", "SOLUSDT", "WIFUSDT", "BONKUSDT", "SUIUSDT", "FETUSDT", "RENDERUSDT", "NEARUSDT", "AVAXUSDT"][:limit]

def get_binance_klines(s):
    return requests.get("https://binance.vision", params={"symbol": s, "interval": cfg["tf"], "limit": 250}, timeout=10).json()

def is_btc_bullish():
    if not cfg.get("btc_filter", True):
        return True
    try:
        c = pd.DataFrame(get_binance_klines("BTCUSDT"), columns=["t","o","h","l","c","v","ct","q","n","tb","tq","i"])["c"].astype(float)
        return c.iloc[-1] > c.ewm(span=200, adjust=False).mean().iloc[-1]
    except Exception:
        return True

def get_current_time():
    return datetime.now(ALGERIA_TZ).strftime("%Y-%m-%d | %H:%M:%S")

def calculate_indicators(df):
    for c in ["open", "high", "low", "close"]:
        df[c] = df[c].astype(float)
    
    # 1. SMMA 20 (المتوسط الملس)
    df["smma20"] = df["close"].ewm(alpha=1/20, adjust=False).mean()
    
    # 2. Bollinger Bands (20, 2) مع خط الوسط SMA 20
    df["sma20"] = df["close"].rolling(20).mean()
    std20 = df["close"].rolling(20).std()
    df["bb_upper"] = df["sma20"] + (2 * std20)
    df["bb_lower"] = df["sma20"] - (2 * std20)
    df["bb_width"] = (df["bb_upper"] - df["bb_lower"]) / df["sma20"]
    
    # 3. ATR 14 لقياس الزاوية وحجم الشمعة بشكل دقيق لكل عملة
    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - df["close"].shift(1)).abs()
    tr3 = (df["low"] - df["close"].shift(1)).abs()
    df["atr"] = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1).ewm(alpha=1/14, adjust=False).mean()
    
    # 4. زاوية ميلان SMMA 20 (حوالي 45 درجة معيارية)
    slope = (df["smma20"] - df["smma20"].shift(3)) / (3 * df["atr"].replace(0, np.nan))
    df["smma_angle"] = np.degrees(np.arctan(slope))
    
    # 5. Williams Fractals (القمم والقيعان الهيكلية)
    df["frac_high"] = np.nan
    df["frac_low"] = np.nan
    for i in range(2, len(df) - 2):
        if (df["high"].iloc[i] > df["high"].iloc[i-1] and df["high"].iloc[i] > df["high"].iloc[i-2] and
