"""VeriLens · 明鉴 — Flask 入口（W1 骨架版，Issue #3 起扩展）。

启动：python app/app.py  →  http://127.0.0.1:5000
"""
from flask import Flask

app = Flask(__name__)


@app.route("/")
def index():
    return "VeriLens · 明鉴 — 服务运行中（W1 骨架）"


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
