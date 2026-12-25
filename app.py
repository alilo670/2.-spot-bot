from flask import Flask
import threading, time, requests, bot

app = Flask(__name__)

def loop():
    while True:
        bot.run_once()
        time.sleep(15)

threading.Thread(target=loop, daemon=True).start()

@app.route("/")
def home():
    if not bot.TELEGRAM_TOKEN or not bot.CHAT_ID:
        return "Error: Missing TELEGRAM_TOKEN or CHAT_ID in Render!"
    url = "https://telegram.org" + bot.TELEGRAM_TOKEN.strip() + "/sendMessage"
    r = requests.post(
        url,
        json={"chat_id": bot.CHAT_ID.strip(), "text": "✅ اختبار اتصال مباشر من Render!"},
        timeout=10
    ).json()
    return f"Bot Running | Telegram Response: {r}"
