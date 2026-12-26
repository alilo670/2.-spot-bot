import os, sys, math, json, time, signal, requests, threading
import pandas as pd
from datetime import datetime, timezone, timedelta
from concurrent.futures import ThreadPoolExecutor

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT_ID = os.environ.get("CHAT_ID", "")
UPDATE_PIN = "2026"

TRADES_FILE, SENT_FILE, CONFIG_FILE = [
    os.path.join(BASE_DIR, f) for f in ("trades.json", "sent.json", "config.json")
]
BOT_FILE = os.path.join(BASE_DIR, "bot.py")

ALGERIA_TZ = timezone(timedelta(hours=1))
file_lock = threading.Lock()

DEFAULT_CFG = {
    "tf": "1m", "coins": 50, "tp1": 0.8, "tp2": 1.8, "sl": 0.7,
    "window": 60, "btc_filter": False, "swing_mode": True,
    "last_upd": 0, "last_boot_msg": 0, "stats": {"tp2": 0, "be": 0, "sl": 0}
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
cfg["tf"] = "1m"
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
                content = requests.get(f"https://api.telegram.org/file/bot{TELEGRAM_TOKEN}/{fp}", timeout=15).content.decode("utf-8")
                with open(BOT_FILE, "w", encoding="utf-8") as f:
                    f.write(content)
                cfg["last_boot_msg"] = 0
                save_json(CONFIG_FILE, cfg)
                send_alert("🔄 تم تحديث bot.py بنجاح! جاري إعادة التشغيل...")
                trigger_auto_restart()
                return
            parts = msg.get("text", "").strip().split()
            if not parts:
                continue
            cmd = parts[0].lower()
            if cmd in ("/help", "/start"):
                send_alert(
                    "🎛️ أوامر التحكم (1m | بولنجر + SMA20 45° + Fractals):\n"
                    "/status - الإعدادات والصفقات النشطة\n"
                    "/stats - إحصائيات الربح والخسارة\n"
                    "/swing on|off - أهداف القمم والقيعان / نسب ثابتة\n"
                    "/btc on|off - فلتر اتجاه البيتكوين\n"
                    "/coins 50 - عدد العملات المتقلبة\n"
                    "/tp1 0.8 | /tp2 1.8 | /sl 0.7\n"
                    "/window 60 - نافذة البحث\n"
                    "/restart - إعادة تشغيل السيرفر"
                )
            elif cmd == "/restart":
                cfg["last_boot_msg"] = 0
                save_json(CONFIG_FILE, cfg)
                send_alert("🔄 جاري إعادة تشغيل السيرفر الآن...")
                trigger_auto_restart()
                return
            elif cmd == "/status":
                tt = "\n".join([f"• #{s}: دخول {d['entry']:.8g} | SL {d['sl']:.8g}" for s, d in active_trades.items()]) or "لا توجد صفقات نشطة"
                btc_txt = "مفعّل 🛡️" if cfg.get("btc_filter", False) else "متوقف ⚠️"
                sw_txt = "القمم والقيعان (Fractals) 🏔️" if cfg.get("swing_mode", True) else f"نسب ثابتة ({cfg['tp1']}% / {cfg['tp2']}%)"
                send_alert(
                    f"📊 حالة البوت (1m | بولنجر SMA20 45° + Fractals):\n"
                    f"⏱ الفريم: 1m (دقيقة) ⚡ | أسرع {cfg['coins']} عملة 🔥\n"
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
            elif cmd == "/tf":
                cfg["tf"] = "1m"
                send_alert("⚡ البوت مضبوط للعمل على فريم دقيقة واحدة (1m) فقط!")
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
                else:
                    continue
                send_alert(f"✅ تم تحديث {cmd} إلى {val} وحفظه!")
        if changed:
            save_json(CONFIG_FILE, cfg)
    except Exception as e:
        print("CMD Error:", e)

def get_top_volatile_symbols(limit):
    try:
        data = requests.get("https://data-api.binance.vision/api/v3/ticker/24hr", timeout=10).json()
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
    return requests.get("https://data-api.binance.vision/api/v3/klines", params={"symbol": s, "interval": "1m", "limit": 250}, timeout=10).json()

def is_btc_bullish():
    if not cfg.get("btc_filter", False):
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
    
    # 1. البولنجر باند ومتوسطه SMA 20
    df["sma20"] = df["close"].rolling(20).mean()
    std20 = df["close"].rolling(20).std()
    df["bb_upper"] = df["sma20"] + (2 * std20)
    df["bb_lower"] = df["sma20"] - (2 * std20)
    df["bb_width"] = (df["bb_upper"] - df["bb_lower"]) / df["sma20"]
    
    # 2. ATR 14 لقياس زاوية ميلان SMA 20 وحجم الشمعة
    tr1 = df["high"] - df["low"]
    tr2 = (df["high"] - df["close"].shift(1)).abs()
    tr3 = (df["low"] - df["close"].shift(1)).abs()
    df["atr"] = pd.concat([tr1, tr2, tr3], axis=1).max(axis=1).ewm(alpha=1/14, adjust=False).mean()
    
    # 3. زاوية ميلان SMA 20 (متوسط البولنجر) بزاوية 45 درجة للأعلى
    slopes = (df["sma20"] - df["sma20"].shift(3)) / (3 * df["atr"])
    df["sma20_angle"] = slopes.apply(lambda x: math.degrees(math.atan(x)) if pd.notnull(x) else 0.0)
    
    # 4. Williams Fractals (رأس السهم العلوي والسفلي)
    df["frac_high"] = float("nan")
    df["frac_low"] = float("nan")
    for i in range(2, len(df) - 2):
        if (df["high"].iloc[i] > df["high"].iloc[i-1] and df["high"].iloc[i] > df["high"].iloc[i-2] and
            df["high"].iloc[i] > df["high"].iloc[i+1] and df["high"].iloc[i] > df["high"].iloc[i+2]):
            df.loc[df.index[i], "frac_high"] = df["high"].iloc[i]
        if (df["low"].iloc[i] < df["low"].iloc[i-1] and df["low"].iloc[i] < df["low"].iloc[i-2] and
            df["low"].iloc[i] < df["low"].iloc[i+1] and df["low"].iloc[i] < df["low"].iloc[i+2]):
            df.loc[df.index[i], "frac_low"] = df["low"].iloc[i]
            
    return df

def get_fractal_targets(df, entry_price):
    recent = df.iloc[-120:-1]
    frac_highs = recent["frac_high"].dropna().tolist()
    frac_lows = recent["frac_low"].dropna().tolist()
    
    valid_lows = [l for l in frac_lows if l < entry_price * 0.998]
    if valid_lows:
        sl = valid_lows[-1] * 0.999
        if sl < entry_price * 0.985:
            sl = entry_price * 0.990
    else:
        sl = entry_price * (1 - cfg["sl"] / 100)

    valid_highs = sorted(list(set([h for h in frac_highs if h > entry_price * 1.003])))
    if len(valid_highs) >= 2:
        tp1 = valid_highs[0]
        higher = [h for h in valid_highs[1:] if h > tp1 * 1.003]
        tp2 = higher[0] if higher else tp1 + (tp1 - entry_price)
    elif len(valid_highs) == 1:
        tp1 = valid_highs[0]
        tp2 = tp1 + (tp1 - entry_price)
    else:
        tp1 = entry_price * (1 + cfg["tp1"] / 100)
        tp2 = entry_price * (1 + cfg["tp2"] / 100)

    return tp1, tp2, sl

def monitor_active_trade(s, p):
    if s not in active_trades:
        return
    t, now = active_trades[s], get_current_time()
    
    if not t["tp1_hit"] and p >= t["tp1"]:
        t["tp1_hit"], t["sl"] = True, t["entry"]
        save_json(TRADES_FILE, active_trades)
        send_alert(f"✅ ضرب الهدف الأول (TP1)! #{s}\n💰 السعر: {p:.8g} (+{t['tp1_pct']:.2f}%)\n🛡️ تم تأمين الصفقة بنقل SL للدخول ({t['entry']:.8g})\n⏰ {now}")
    
    if p >= t["tp2"]:
        cfg["stats"]["tp2"] += 1
        save_json(CONFIG_FILE, cfg)
        send_alert(f"🏆 ضرب الهدف الثاني (TP2) واكتملت الصفقة! #{s}\n💰 السعر: {p:.8g} (+{t['tp2_pct']:.2f}%)\n⏰ {now}")
        del active_trades[s]
        save_json(TRADES_FILE, active_trades)
        return
    
    if p <= t["sl"]:
        if t["tp1_hit"]:
            cfg["stats"]["be"] += 1
            msg = "🛡️ إغلاق على الدخول (تأمين الصفقة)"
        else:
            cfg["stats"]["sl"] += 1
            msg = f"❌ ضرب وقف الخسارة (-{t['sl_pct']:.2f}%)"
        save_json(CONFIG_FILE, cfg)
        send_alert(f"{msg} | #{s}\n💰 السعر: {p:.8g}\n⏰ {now}")
        del active_trades[s]
        save_json(TRADES_FILE, active_trades)
        return

def check_strategy(s, btc_ok):
    try:
        df = pd.DataFrame(get_binance_klines(s), columns=["time", "open", "high", "low", "close", "volume", "close_time", "qav", "num_trades", "taker_base_vol", "taker_quote_vol", "ignore"])
        df = calculate_indicators(df)
        live = df["close"].iloc[-1]
        
        monitor_active_trade(s, live)
        if s in active_trades or not btc_ok:
            return
            
        win = int(cfg["window"])
        start_idx = max(35, len(df) - win)
        
        state = "WAIT_SQUEEZE"
        target_fractal = None
        squeeze_detected = False
        
        for i in range(start_idx, len(df) - 1):
            curr = df.iloc[i]
            prev = df.iloc[i - 1]
            
            # 1. ضيق البولنجر باند (تحضير الحيتان للانفجار)
            min_width = df["bb_width"].iloc[i-30:i].min()
            is_tight_bb = curr["bb_width"] <= min_width * 1.35
            
            if is_tight_bb:
                squeeze_detected = True
                if state == "WAIT_SQUEEZE":
                    state = "WAIT_BREAK"
                # تحديد رأس السهم العلوي (Fractal High)
                past_fracs = df["frac_high"].iloc[max(0, i-40):i-1].dropna()
                if not past_fracs.empty:
                    target_fractal = past_fracs.iloc[-1]
            
            # 2. ميلان متوسط SMA 20 بزاوية 45 درجة + اختراق رأس السهم العلوي (خارج البولنجر)
            if squeeze_detected and state == "WAIT_BREAK" and target_fractal is not None:
                if curr["close"] < curr["bb_lower"] * 0.995:
                    squeeze_detected = False
                    state = "WAIT_SQUEEZE"
                    continue
                
                sma20_angle_45 = (curr["sma20_angle"] >= 25) and (curr["sma20"] > prev["sma20"])
                broke_fractal = curr["close"] > target_fractal
                outside_bb = curr["close"] > curr["bb_upper"]
                
                if sma20_angle_45 and broke_fractal and outside_bb:
                    body = curr["close"] - curr["open"]
                    candle_range = curr["high"] - curr["low"]
                    body_ratio = (body / candle_range) if candle_range > 0 else 0
                    
                    # شمعة طويلة: دخول مباشر
                    is_long_candle = (body > 0) and (body >= 1.2 * curr["atr"]) and (body_ratio >= 0.6)
                    
                    if is_long_candle:
                        if i == len(df) - 2:
                            trigger_entry(s, df, curr, live, "دخول مباشر (SMA20 45° + اختراق رأس السهم خارج البولنجر بشمعة طويلة) ⚡")
                        state = "WAIT_SQUEEZE"
                        squeeze_detected = False
                    else:
                        # اختراق بشمعة غير طويلة: انتظار التصحيح ثم الارتداد للأعلى
                        state = "WAIT_PULLBACK"
            
            # 3. التصحيح بعد الاختراق ثم الارتداد للأعلى بـ شمعة خضراء
            elif state == "WAIT_PULLBACK":
                if curr["close"] < curr["sma20"] * 0.997:
                    state = "WAIT_SQUEEZE"
                    squeeze_detected = False
                    continue
                
                had_pullback = (prev["close"] < prev["open"]) or (curr["low"] <= curr["sma20"] * 1.004)
                curr_body = curr["close"] - curr["open"]
                rebound_green = (curr_body > 0) and (curr["close"] > prev["close"]) and (curr_body >= 0.5 * curr["atr"])
                
                if had_pullback and rebound_green:
                    if i == len(df) - 2:
                        trigger_entry(s, df, curr, live, "دخول ارتداد بعد التصحيح (SMA20 45° + اختراق السهم) 🔄")
                    state = "WAIT_SQUEEZE"
                    squeeze_detected = False

    except Exception as e:
        print(f"Error {s}: {e}")

def trigger_entry(s, df, curr, en, entry_type):
    ct = int(curr["time"])
    if last_sent_candle.get(s) == ct:
        return
    last_sent_candle[s] = ct
    save_json(SENT_FILE, last_sent_candle)
    
    if cfg.get("swing_mode", True):
        tp1, tp2, sl = get_fractal_targets(df, en)
        tp1_pct = ((tp1 - en) / en) * 100
        tp2_pct = ((tp2 - en) / en) * 100
        sl_pct = ((en - sl) / en) * 100
        mode_tag = "قمم وقيعان (Fractals) 🏔️"
    else:
        tp1_pct, tp2_pct, sl_pct = cfg["tp1"], cfg["tp2"], cfg["sl"]
        tp1 = en * (1 + tp1_pct / 100)
        tp2 = en * (1 + tp2_pct / 100)
        sl = en * (1 - sl_pct / 100)
        mode_tag = "نسب ثابتة 📌"

    active_trades[s] = {
        "entry": en, "tp1": tp1, "tp2": tp2, "sl": sl,
        "tp1_pct": tp1_pct, "tp2_pct": tp2_pct, "sl_pct": sl_pct,
        "tp1_hit": False
    }
    save_json(TRADES_FILE, active_trades)
    send_alert(
        f"🚀 إشارة الحيتان (1m): #{s}\n"
        f"📌 النوع: {entry_type}\n"
        f"💵 الدخول: {en:.8g}\n"
        f"⚙️ الأهداف: {mode_tag}\n"
        f"🎯 TP1 (قمة 1): {tp1:.8g} (+{tp1_pct:.2f}%)\n"
        f"🏆 TP2 (قمة 2): {tp2:.8g} (+{tp2_pct:.2f}%)\n"
        f"🛑 SL (قاع): {sl:.8g} (-{sl_pct:.2f}%)\n"
        f"⏰ {get_current_time()}"
    )

def run_once():
    global symbols, last_heartbeat, last_symbols_update, first_run
    try:
        process_telegram_commands()
        if first_run:
            now_ts = time.time()
            if now_ts - cfg.get("last_boot_msg", 0) > 21600:
                send_alert(
                    f"👑 تم تفعيل استراتيجية (ضيق البولنجر + ميلان SMA20 45° + اختراق رأس السهم) على فريم 1m!\n"
                    f"🎛️ أرسل /help أو /status للتحكم.\n"
                    f"📊 صفقات نشطة: {len(active_trades)}"
                )
                cfg["last_boot_msg"] = now_ts
                save_json(CONFIG_FILE, cfg)
            first_run, last_heartbeat = False, now_ts
            
        if not symbols or (time.time() - last_symbols_update > 1800):
            symbols, last_symbols_update = get_top_volatile_symbols(cfg["coins"]), time.time()
            
        scan_list = list(set(symbols + list(active_trades.keys())))
        btc_ok = is_btc_bullish()
        
        with ThreadPoolExecutor(max_workers=6) as ex:
            ex.map(lambda s: check_strategy(s, btc_ok), scan_list)
            
        if time.time() - last_heartbeat > 14400:
            send_alert(f"💓 البوت يعمل (1m) | المفحوصة: {len(scan_list)} | النشطة: {len(active_trades)}")
            last_heartbeat = time.time()
    except Exception as e:
        print("Main Error:", e)
