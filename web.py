import os
import signal
import subprocess
import sys
from flask import Flask, jsonify

app = Flask(__name__)
bot_process = None

@app.get("/")
def home():
    return "Bot Al-Malik is running", 200

@app.get("/health")
def health():
    alive = bot_process is not None and bot_process.poll() is None
    return jsonify(status="ok" if alive else "bot_not_running"), (200 if alive else 503)

def stop_bot(*_args):
    global bot_process
    if bot_process and bot_process.poll() is None:
        bot_process.terminate()
        try:
            bot_process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            bot_process.kill()
    raise SystemExit(0)

if __name__ == "__main__":
    if not os.getenv("BOT_TOKEN"):
        raise RuntimeError("Set BOT_TOKEN in the hosting dashboard.")
    bot_process = subprocess.Popen([sys.executable, "bot.py"])
    signal.signal(signal.SIGTERM, stop_bot)
    signal.signal(signal.SIGINT, stop_bot)
    app.run(host="0.0.0.0", port=int(os.getenv("PORT", "10000")))
