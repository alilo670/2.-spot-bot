import os, time, threading
from flask import Flask
import bot

app = Flask(__name__)

def loop():
    while True:
        bot.run_once()
        time.sleep(10)

@app.route("/")
def index():
    return "Crypto Bot Running (1m Only | BB Mid 45° + Fractals)"

threading.Thread(target=loop, daemon=True).start()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
