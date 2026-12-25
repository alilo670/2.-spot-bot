import os, json, time, requests, threading
import pandas as pd
import numpy as np
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")
UPDATE_PIN = "2026"

TRADES_FILE, SENT_FILE, CONFIG_FILE, BOT_FILE = [os.path.join(BASE_DIR, f) for f in ("trades.json", "sent.json", "config.json", "bot.py")]
ALGERIA_TZ = timezone(timedelta(hours=1))
file_lock = threading.Lock()

DEFAULT_CFG = {
    "tf": "5m", "coins": 45, "tp1": 1.5, "tp2": 3.0, "sl": 1.0,
    "vol": 1.2, "window": 60, "btc_filter": True, "atr_mode": True,
    "bear_div_alert": True, "last_upd": 0, "stats": {"tp2": 0, "be": 0, "sl": 0}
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
    return f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/{m}"

def send_alert(msg):
    try:
        requests.post(tg_url("sendMessage"), json={"chat_id": CHAT_ID, "text": msg}, timeout=10)
    except Exception as e:
        print("TG Error:", e)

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
                    send_alert("⚠️ تم رفض التحديث: اكتب كلمة السر (2026) في وصف الملف لتأكيد الرفع!")
                    continue
                fp = requests.get(tg_url("getFile"), params={"file_id": doc["file_id"]}, timeout=10).json()["result"]["file_path"]
                content = requests.get(f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{fp}", timeout=15).content.decode("utf-8")
                with open(BOT_FILE, "w", encoding="utf-8") as f:
                    f.write(content)
                save_json(CONFIG_FILE, cfg)
                send_alert("🔄 تم تحديث ملف bot.py بنجاح!")
                return
            parts = msg.get("text", "").strip().split()
            if not parts:
                continue
            cmd = parts[0].lower()
            if cmd in ("/help", "/start"):
                send_alert(
                    "🎛️ أوامر التحكم بالبوت (Spot Pro):\n"
                    "/status - الإعدادات والصفقات النشطة\n"
                    "/stats - إحصائيات الربح والخسارة\n"
                    "/atr on|off - أهداف ATR الذكية\n"
                    "/beardiv on|off - إنذار الدايفرجنس السلبي\n"
                    "/btc on|off - فلتر اتجاه البيتكوين\n"
                    "/coins 45 - عدد العملات | /tf 5m - الفريم\n"
                    "/tp1 1.5 | /tp2 3.0 | /sl 1.0 (للنسب الثابتة)\n"
                    "/vol 1.2 - السيولة | /window 60 - النافذة\n"
                    "📎 أرسل ملف .py مع كلمة السر (2026) في الوصف لتحديث الكود!"
                )
            elif cmd == "/status":
                tt = "\n".join([f"• #{s}: دخول {d['entry']} | SL {d['sl']:.5f}" for s, d in active_trades.items()]) or "لا توجد صفقات نشطة"
                atr_txt = "مفعّل (تلقائي) 🎯" if cfg.get("atr_mode", True) else f"ثابت ({cfg['tp1']}% / {cfg['tp2']}%)"
                btc_txt = "مفعّل 🛡️" if cfg.get("btc_filter", True) else "متوقف ⚠️"
                bd_txt = "مفعّل ⚠️" if cfg.get("bear_div_alert", True) else "متوقف"
                send_alert(
                    f"📊 حالة البوت (Spot Pro):\n"
                    f"⏱ الفريم: {cfg['tf']} | العملات: {cfg['coins']}\n"
                    f"🎯 نظام الأهداف: {atr_txt}\n"
                    f"🛡️ فلاتر الجودة: RSI + ADX>20\n"
                    f"🚨 إنذار الدايفرجنس السلبي: {bd_txt}\n"
                    f"₿ فلتر BTC: {btc_txt}\n"
                    f"💧 السيولة: {cfg['vol']}x | النافذة: {cfg['window']} شمعة\n\n"
                    f"📌 الصفقات ({len(active_trades)}):\n{tt}"
                )
            elif cmd == "/stats":
                st = cfg["stats"]
                tot = st["tp2"] + st["be"] + st["sl"]
                wr = ((st["tp2"] + st["be"]) / tot * 100) if tot > 0 else 0
                send_alert(f"📈 إحصائيات أداء البوت:\n🏆 TP2: {st['tp2']} | 🛡️ تأمين: {st['be']} | ❌ SL: {st['sl']}\n📊 المغلقة: {tot} | نسبة الحماية والربح: {wr:.1f}%")
            elif len(parts) == 2:
                val = parts[1].lower()
                if cmd == "/btc" and val in ("on", "off"):
                    cfg["btc_filter"] = (val == "on")
                elif cmd == "/atr" and val in ("on", "off"):
                    cfg["atr_mode"] = (val == "on")
                elif cmd == "/beardiv" and val in ("on", "off"):
                    cfg["bear_div_alert"] = (val == "on")
                elif cmd == "/coins":
                    cfg["coins"], last_symbols_update = max(10, min(150, int(val))), 0
                elif cmd == "/window":
                    cfg["window"] = max(20, min(150, int(val)))
                elif cmd in ("/tp1", "/tp2", "/sl", "/vol"):
                    cfg[cmd[1:]] = float(val)
                elif cmd == "/tf" and val in ("1m", "3m", "5m", "15m", "30m", "1h", "4h"):
                    cfg["tf"] = val
                else:
                    continue
                send_alert(f"✅ تم تحديث {cmd} إلى {val} وحفظه بنجاح!")
        if changed:
            save_json(CONFIG_FILE, cfg)
    except Exception as e:
        print("CMD Error:", e)

def get_top_liquid_symbols(limit):
    try:
        data = requests.get("https://data-api.binance.vision/api/v3/ticker/24hr", timeout=10).json()
        ex = {"USDCUSDT", "FDUSDUSDT", "TUSDUSDT", "BUSDUSDT", "USDPUSDT", "DAIUSDT", "EURUSDT", "USDEUSDT", "USD1USDT"}
        pairs = [i for i in data if i["symbol"].endswith("USDT") and i["symbol"] not in ex and not any(x in i["symbol"] for x in ["UPUSDT", "DOWNUSDT", "BULLUSDT", "BEARUSDT"])]
        return [i["symbol"] for i in sorted(pairs, key=lambda x: float(x["quoteVolume"]), reverse=True)[:limit]]
    except Exception:
        return ["BTCUSDT", "ETHUSDT", "SOLUSDT", "BNBUSDT", "XRPUSDT", "DOGEUSDT", "ADAUSDT", "AVAXUSDT", "TRXUSDT", "LINKUSDT"][:limit]

def get_binance_klines(s):
    return requests.get("https://data-api.binance.vision/api/v3/klines", params={"symbol": s, "interval": cfg["tf"], "limit": 250}, timeout=10).json()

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
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = df[c].astype(float)
    df["ema200"] = df["close"].ewm(span=200, adjust=False).mean()
    df["ema100_high"] = df["high"].ewm(span=100, adjust=False).mean()
    df["ema5_high"] = df["high"].ewm(span=5, adjust=False).mean()
    df["ema5_low"] = df["low"].ewm(span=5, adjust=False).mean()
    df["macd"] = df["close"].ewm(span=12, adjust=False).mean() - df["close"].ewm(span=26, adjust=False).mean()
    df["macd_hist"] = df["macd"] - df["macd"].ewm(span=9, adjust=False).mean()
    df["vol_ma20"] = df["volume"].rolling(20).mean()

    prev_c = df["close"].shift(1)
    tr = pd.concat([df["high"] - df["low"], (df["high"] - prev_c).abs(), (df["low"] - prev_c).abs()], axis=1).max(axis=1)
    df["atr"] = tr.ewm(alpha=1/14, adjust=False).mean()

    delta = df["close"].diff()
    gain = delta.clip(lower=0).ewm(alpha=1/14, adjust=False).mean()
    loss = (-delta.clip(upper=0)).ewm(alpha=1/14, adjust=False).mean()
    rs = gain / loss.replace(0, np.nan)
    df["rsi"] = 100 - (100 / (1 + rs))

    up_move = df["high"].diff()
    down_move = -df["low"].diff()
    plus_dm = np.where((up_move > down_move) & (up_move > 0), up_move, 0.0)
    minus_dm = np.where((down_move > up_move) & (down_move > 0), down_move, 0.0)
    atr_smooth = tr.ewm(alpha=1/14, adjust=False).mean().replace(0, np.nan)
    plus_di = 100 * (pd.Series(plus_dm, index=df.index).ewm(alpha=1/14, adjust=False).mean() / atr_smooth)
    minus_di = 100 * (pd.Series(minus_dm, index=df.index).ewm(alpha=1/14, adjust=False).mean() / atr_smooth)
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    df["adx"] = dx.ewm(alpha=1/14, adjust=False).mean()
    return df

def detect_bearish_divergence(df):
    if len(df) < 25:
        return False
    sub = df.iloc[-20:-1].reset_index(drop=True)
    peaks = []
    for i in range(1, len(sub) - 1):
        if sub.loc[i, "high"] >= sub.loc[i - 1, "high"] and sub.loc[i, "high"] > sub.loc[i + 1, "high"]:
            peaks.append((sub.loc[i, "high"], sub.loc[i, "macd_hist"]))
    if len(peaks) >= 2:
        p1_h, p1_m = peaks[-2]
        p2_h, p2_m = peaks[-1]
        if p2_h > p1_h and p2_m < p1_m and df["close"].iloc[-2] < df["open"].iloc[-2]:
            return True
    return False

def monitor_active_trade(s, p, df):
    if s not in active_trades:
        return
    t, now = active_trades[s], get_current_time()
    if not t["tp1_hit"] and p >= t["tp1"]:
        t["tp1_hit"], t["sl"] = True, t["entry"]
        save_json(TRADES_FILE, active_trades)
        send_alert(f"✅ تحقق الهدف الأول (TP1)! #{s}\n💰 السعر: {p} (+{t['tp1_pct']:.2f}%)\n🛡️ تأمين الدخول ({t['entry']})\n⏰ {now}")
    mid_tp = (t["tp1"] + t["tp2"]) / 2
    if t["tp1_hit"] and not t.get("trailing_tp1", False) and p >= mid_tp:
        t["trailing_tp1"], t["sl"] = True, t["tp1"]
        save_json(TRADES_FILE, active_trades)
        send_alert(f"🔒 وقف متحرك متقدم! #{s}\n💰 السعر تجاوز منتصف المسافة نحو TP2.\n📈 تم رفع وقف الخسارة إلى TP1 ({t['tp1']:.6f}) لضمان الربح!\n⏰ {now}")
    if p >= t["tp2"]:
        cfg["stats"]["tp2"] += 1
        save_json(CONFIG_FILE, cfg)
        send_alert(f"🏆 اكتملت الصفقة (TP2)! #{s}\n💰 السعر: {p} (+{t['tp2_pct']:.2f}%)\n⏰ {now}")
        del active_trades[s]
        save_json(TRADES_FILE, active_trades)
        return
    if p <= t["sl"]:
        if t.get("trailing_tp1", False):
            cfg["stats"]["tp2"] += 1
            msg = f"💰 إغلاق بربح مضمون عند TP1 (+{t['tp1_pct']:.2f}%)"
        elif t["tp1_hit"]:
            cfg["stats"]["be"] += 1
            msg = "🛡️ إغلاق على الدخول (تأمين)"
        else:
            cfg["stats"]["sl"] += 1
            msg = f"❌ ضرب وقف الخسارة (-{t['sl_pct']:.2f}%)"
        save_json(CONFIG_FILE, cfg)
        send_alert(f"{msg} | #{s}\n💰 السعر: {p}\n⏰ {now}")
        del active_trades[s]
        save_json(TRADES_FILE, active_trades)
        return
    if cfg.get("bear_div_alert", True) and p > t["entry"]:
        candle_ts = int(df["time"].iloc[-2])
        if t.get("bear_warned_candle") != candle_ts and detect_bearish_divergence(df):
            t["bear_warned_candle"] = candle_ts
            save_json(TRADES_FILE, active_trades)
            cur_profit = ((p - t["entry"]) / t["entry"]) * 100
            send_alert(
                f"🚨 تحذير دايفرجنس سلبي على صفقتك المفتوحة! #{s}\n"
                f"💰 السعر الحالي: {p} (ربحك الحالي: +{cur_profit:.2f}%)\n"
                f"⚠️ السعر كوّن قمة أعلى مع ضعف في الماكد؛ يُنصح بجني الأرباح يدوياً أو مراقبة الصفقة عن قرب!\n"
                f"⏰ {now}"
            )

def check_first_reversal(s, btc_ok):
    try:
        df = pd.DataFrame(get_binance_klines(s), columns=["time", "open", "high", "low", "close", "volume", "close_time", "qav", "num_trades", "taker_base_vol", "taker_quote_vol", "ignore"])
        df = calculate_indicators(df)
        live = df["close"].iloc[-1]
        monitor_active_trade(s, live, df)
        if s in active_trades or not btc_ok:
            return
        st, tl, tm, div = "WAITING_CROSS", None, None, False
        for i in range(len(df) - int(cfg["window"]), len(df) - 1):
            prev, curr = df.iloc[i - 1], df.iloc[i]
            if prev["ema5_low"] <= prev["ema200"] and curr["ema5_low"] > curr["ema200"] and curr["ema5_high"] > curr["ema200"]:
                st, tl, tm, div = "WAITING_TOUCH_GREEN", None, None, False
            elif curr["close"] < curr["ema200"]:
                st, tl, tm, div = "WAITING_CROSS", None, None, False
            elif st == "WAITING_TOUCH_GREEN" and curr["close"] < curr["open"] and curr["low"] <= curr["ema100_high"]:
                st, tl, tm, div = "WAITING_CLOSE_WHITE", curr["low"], curr["macd_hist"], False
            elif st == "WAITING_CLOSE_WHITE":
                if tl is not None and curr["low"] <= tl and curr["macd_hist"] > tm:
                    div = True
                if curr["close"] > curr["ema5_high"]:
                    mr = (tm is not None) and (curr["macd_hist"] > tm) and (curr["macd_hist"] > prev["macd_hist"])
                    rsi_ok = 45 <= curr["rsi"] <= 68
                    adx_ok = curr["adx"] > 20
                    vol_ok = curr["volume"] > (curr["vol_ma20"] * cfg["vol"])
                    ct = int(curr["time"])
                    if i == len(df) - 2 and mr and vol_ok and rsi_ok and adx_ok and last_sent_candle.get(s) != ct:
                        last_sent_candle[s] = ct
                        save_json(SENT_FILE, last_sent_candle)
                        en = live
                        atr_val = curr["atr"]
                        if cfg.get("atr_mode", True) and atr_val > 0:
                            tp1 = en + (atr_val * 2.5)
                            tp2 = en + (atr_val * 5.0)
                            sl = en - (atr_val * 1.5)
                            tp1_pct = ((tp1 - en) / en) * 100
                            tp2_pct = ((tp2 - en) / en) * 100
                            sl_pct = ((en - sl) / en) * 100
                            mode_tag = "ATR ذكي 🎯"
                        else:
                            tp1_pct, tp2_pct, sl_pct = cfg["tp1"], cfg["tp2"], cfg["sl"]
                            tp1 = en * (1 + tp1_pct / 100)
                            tp2 = en * (1 + tp2_pct / 100)
                            sl = en * (1 - sl_pct / 100)
                            mode_tag = "نسبة ثابتة 📌"
                        active_trades[s] = {
                            "entry": en, "tp1": tp1, "tp2": tp2, "sl": sl,
                            "tp1_pct": tp1_pct, "tp2_pct": tp2_pct, "sl_pct": sl_pct,
                            "tp1_hit": False, "trailing_tp1": False, "bear_warned_candle": 0
                        }
                        save_json(TRADES_FILE, active_trades)
                        send_alert(
                            f"🚀 إشارة انعكاس قوية ({cfg['tf']}): #{s}\n"
                            f"💵 الدخول: {en}\n"
                            f"👑 {'دايفرجنس إيجابي مؤكد 🔥' if div else 'ماكد صاعد ⚡'} | RSI: {curr['rsi']:.1f} | ADX: {curr['adx']:.1f}\n"
                            f"⚙️ الأهداف: {mode_tag}\n"
                            f"🎯 TP1: {tp1:.6f} (+{tp1_pct:.2f}%)\n"
                            f"🏆 TP2: {tp2:.6f} (+{tp2_pct:.2f}%)\n"
                            f"🛑 SL: {sl:.6f} (-{sl_pct:.2f}%)\n"
                            f"⏰ {get_current_time()}"
                        )
                    st = "WAITING_CROSS"
    except Exception as e:
        print(f"Error {s}: {e}")

def run_once():
    global symbols, last_heartbeat, last_symbols_update, first_run
    try:
        process_telegram_commands()
        if first_run:
            send_alert(
                f"👑 تم تفعيل نسخة Spot Pro المطوّرة (Render) على فريم {cfg['tf']} لـ {cfg['coins']} عملة!\n"
                f"🎛️ أرسل /help أو /status في تيليجرام.\n"
                f"📊 صفقات مسترجعة: {len(active_trades)}"
            )
            first_run, last_heartbeat = False, time.time()
        if not symbols or (time.time() - last_symbols_update > 3600):
            symbols, last_symbols_update = get_top_liquid_symbols(cfg["coins"]), time.time()
        btc_ok = is_btc_bullish()
        with ThreadPoolExecutor(max_workers=6) as ex:
            ex.map(lambda s: check_first_reversal(s, btc_ok), symbols)
        if time.time() - last_heartbeat > 14400:
            send_alert(f"💓 البوت يعمل ({cfg['tf']}) | ATR: {'مفعّل' if cfg.get('atr_mode', True) else 'ثابت'} | النشطة: {len(active_trades)}")
            last_heartbeat = time.time()
    except Exception as e:
        print("Main Error:", e)
