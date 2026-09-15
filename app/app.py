"""VeriLens · 明鉴 — Flask 入口（骨架 + #3 上传存证 + 上传页 + #6/W6 分析编排）。

启动：python app/app.py  →  http://127.0.0.1:5000
页面：GET /              上传页（拖拽选择图片）
接口：POST /api/upload   multipart 字段 file，返回 SHA256 存证信息
      POST /api/analyze  上传（或指定已存证文件）→ 双通道分析 → 融合结论
      GET  /api/kernels  可用内核清单
健康：GET /api/health    服务状态（JSON）
"""
from __future__ import annotations

from flask import Flask, jsonify, render_template

from .routes.analyze import analyze_bp
from .routes.upload import upload_bp


def create_app() -> Flask:
    """应用工厂：便于测试注入与后续扩展（案例管理等）。"""
    app = Flask(__name__)
    app.register_blueprint(upload_bp)
    app.register_blueprint(analyze_bp)

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/api/health")
    def health():
        return jsonify({
            "service": "VeriLens · 明鉴",
            "status": "running",
            "api": [
                "POST /api/upload (multipart: file, case_id?)",
                "POST /api/cases (case_id, label?)",
                "GET  /api/cases",
                "GET  /api/cases/<case_id>",
                "POST /api/analyze (multipart: file, case_id?, kernel? | JSON: case_id, filename, kernel?)",
                "GET  /api/kernels",
            ],
        })

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=False)
