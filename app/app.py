"""VeriLens · 明鉴 — Flask 入口（骨架 + #3 上传存证 + #6/W6 分析编排 + #8 鉴定报告 + W6 前端）。

启动：python -m app.app  →  http://127.0.0.1:5000   （在仓库根目录执行；app 包内是相对导入）
页面：GET /              检测入口页（拖入图片即时预览 → 检测 → 跳转报告）
      GET /report        鉴定报告页（含送检原图、证据图、结论、下载 PDF）
接口：POST /api/upload    multipart 字段 file，返回 SHA256 存证信息
      POST /api/analyze   上传（或指定已存证文件）→ 双通道分析 → 融合结论
      GET  /api/kernels   可用内核清单
      GET  /api/cache     结果缓存现状；POST /api/cache/clear 清除缓存
      POST /api/report/generate     分析结果 → PDF 鉴定报告
      GET  /api/report/download/<id> 下载报告
      GET  /api/review/queue        待复核队列（列出，按更新时间倒序）
      POST /api/review/queue        待复核队列（加入一条；仅风险档 中/高/严重 收录）
      DELETE /api/review/queue/<id> 待复核队列（标记已复核）
      GET  /media/uploads/<case>/<file>      送检原图
      GET  /media/artifacts/<kind>/<file>    分析产物图（masks / heatmaps）
健康：GET /api/health    服务状态（JSON）
"""
from __future__ import annotations

from flask import Flask, jsonify, render_template

from .routes.analyze import analyze_bp
from .routes.media import media_bp
from .routes.report import report_bp
from .routes.review import review_bp
from .routes.upload import upload_bp


def create_app() -> Flask:
    """应用工厂：便于测试注入与后续扩展（案例管理等）。"""
    app = Flask(__name__)
    app.register_blueprint(upload_bp)
    app.register_blueprint(analyze_bp)
    app.register_blueprint(report_bp)
    app.register_blueprint(media_bp)
    app.register_blueprint(review_bp)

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
                "GET  /api/cache",
                "POST /api/cache/clear (JSON: case_id? 缺省清全部)",
                "POST /api/report/generate (JSON: 分析结果 data 或 final)",
                "GET  /api/report/download/<report_id>",
                "GET  /api/review/queue",
                "POST /api/review/queue (JSON: case_id, filename, risk_level, score?, conclusion?, sha256?)",
                "DELETE /api/review/queue/<item_id>",
                "GET  /media/uploads/<case_id>/<filename>",
                "GET  /media/artifacts/<kind>/<filename>",
                "GET  /report (报告页面)",
            ],
        })

    return app


app = create_app()

if __name__ == "__main__":
    # 2026-09-18 Owner：支持通过环境变量改绑定，便于局域网演示。
    #   默认保持 127.0.0.1（仅本机），不改变既有行为。
    #   局域网演示：set VERILENS_HOST=0.0.0.0，其他人访问 http://<本机IP>:5000
    import os as _os
    _host = _os.environ.get("VERILENS_HOST", "127.0.0.1")
    _port = int(_os.environ.get("VERILENS_PORT", "5000"))
    app.run(host=_host, port=_port, debug=False)
