"""VeriLens · 明鉴 — Flask 入口（W1 骨架 + #3 上传初版）。

启动：python app/app.py  →  http://127.0.0.1:5000
接口：POST /api/upload（multipart 字段 file，返回 SHA256 存证信息）
"""
from flask import Flask, jsonify

from .routes.upload import upload_bp

app = Flask(__name__)
app.register_blueprint(upload_bp)


@app.route("/")
def index():
    return jsonify({
        "service": "VeriLens · 明鉴",
        "status": "running",
        "api": ["POST /api/upload (multipart: file)"],
    })


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
