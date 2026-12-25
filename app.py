from flask import Flask
import threading, time, bot

app = Flask(__name__)

def loop():
    while True:
        bot.run_once()
        time.sleep(15)

threading.Thread(target=loop, daemon=True).start()

@app.route("/")
def home():
    return "Spot Pro Bot is Running 24/7!"
    

