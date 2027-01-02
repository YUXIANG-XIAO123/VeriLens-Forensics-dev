"""VeriLens · 明鉴 — Flask 入口（骨架 + #3 上传存证 + #6/W6 分析编排 + #8 鉴定报告 + W6 前端）。

启动：python -m app.app  →  http://127.0.0.1:5000   （在仓库根目录执行；app 包内是相对导入）
页面：GET /              检测入口页（拖入图片即时预览 → 检测 → 跳转报告）
      GET /report        鉴定报告页（含送检原图、证据图、结论、下载 PDF）
      GET /console       API 控制台（内测）：创建/撤销/删除 API 密钥、看本月用量
      GET /batch         批量送检页（2027-01）：一次选 1–10 张，服务端排队逐张分析
      GET /verify        报告存证核验页（2027-01-02 第三轮）：按编号读存证记录、可上传 PDF 比对
      POST /verify/api/verify  页面自用核验接口（不是公开 API：不进 api[]、不计密钥额度）
      GET  /dashboard     全站运营看板页（2027-01-02 第四轮）：只读汇总档案/风险/趋势/内核/待复核/报告/密钥/批次/内核就绪
      GET  /dashboard/api/overview  页面自用总览接口（不是公开 API：不进 api[]、不计密钥额度、不写审计）
接口：POST /api/upload    multipart 字段 file，返回 SHA256 存证信息
      POST /api/analyze   上传（或指定已存证文件）→ 双通道分析 → 融合结论
      GET  /api/kernels   可用内核清单
      GET  /api/cache     结果缓存现状；POST /api/cache/clear 清除缓存
      POST /api/report/generate     分析结果 → PDF 鉴定报告
      GET  /api/report/download/<id> 下载报告
      GET  /api/review/queue        待复核队列（列出，按更新时间倒序）
      POST /api/review/queue        待复核队列（加入一条；仅风险档 中/高/严重 收录）
      POST /api/review/queue/sync   待复核队列（按最新结论同步；降档时移除 / 标失效）
      DELETE /api/review/queue/<id> 待复核队列（移除一条）
      GET  /api/audit?limit=N       操作审计日志（最近 N 条，默认 50，上限 200）
      GET  /api/console/keys        控制台：密钥列表 + 本月概览（需页面口令，不接受 API 密钥）
      POST /api/console/keys        控制台：创建密钥（明文只在本响应里出现一次）
      POST /api/console/keys/<key_id>/revoke   控制台：撤销密钥（幂等）
      DELETE /api/console/keys/<key_id>        控制台：删除已撤销的密钥记录（先撤销再删）
      POST /api/batch/jobs          批量送检：提交一批（multipart: files×1–10, kernel?）→ 202
      GET  /api/batch/jobs          批量送检：最近 10 条批次摘要
      GET  /api/batch/jobs/<job_id> 批量送检：单个批次详情（含每张结果）
      GET  /api/batch/jobs/<job_id>/export.csv  批量送检：导出 CSV
      （批量是本机工作台能力，**不是公开 API**：不进 `/api/health` 的 api[]、不计密钥额度）
      GET  /media/uploads/<case>/<file>      送检原图
      GET  /media/artifacts/<kind>/<file>    分析产物图（masks / heatmaps）
健康：GET /api/health    服务状态（JSON）
"""
from __future__ import annotations

import logging
import os
import threading

from flask import Flask, jsonify, redirect, render_template, request, send_from_directory

from .routes.analyze import analyze_bp
from .routes.audit import audit_bp
from .routes.batch import batch_bp
from .routes.console_api import console_bp
from .routes.dashboard import dashboard_bp
from .routes.media import media_bp
from .routes.report import report_bp
from .routes.review import review_bp
from .routes.status import status_bp
from .routes.upload import upload_bp
from .routes.verify import verify_bp

log = logging.getLogger(__name__)

_REVAMP_DIR = os.path.join(os.path.dirname(__file__), "static", "revamp")

# 2027-01-02（第四轮）：页面自用的 JSON 接口前缀 —— 未知路径 / 不允许的方法按 JSON 回，
# 且响应带 no-store（否则浏览器 / 代理可能缓存 404）。`/verify/api`（第三轮）与
# `/dashboard/api`（第四轮）共用这一段判断，行为逐字一致。
_PAGE_API_PREFIXES = ("/verify/api", "/dashboard/api")


def _is_page_api(path: str) -> bool:
    """是否为「页面自用 JSON 接口」前缀（精确等于前缀，或以 `前缀/` 开头）。"""
    for prefix in _PAGE_API_PREFIXES:
        if path == prefix or path.startswith(prefix + "/"):
            return True
    return False

# 请求体上限（F21）：图片本身限 20MB（storage.MAX_BYTES），multipart 还有表单开销，
# 故整份请求体放宽到 24MB —— 既能挡住超大请求，又不会误伤 20MB 以内的正常图片。
MAX_CONTENT_LENGTH_BYTES = 24 * 1024 * 1024
TOO_LARGE_MESSAGE = "上传内容过大（单次请求不超过 24MB；图片本身不超过 20MB）"


def _install_access_guard(app: Flask) -> None:
    """访问门禁（2026-11-25 口令 + 2027-01 内测 API 密钥）。

    `VERILENS_AUTH=用户名:口令` 设了就要 Basic；未设置时原本「完全不介入」。
    2027-01 起把 hook 改成**永远安装**：即使没设口令，带 `X-API-Key` 的请求也必须
    按密钥自身状态裁决（无效 / 已撤销 → 401；额度用尽 → 429；管理接口 → 403）。
    没带密钥的请求行为与之前完全一致（未设口令 → 放行；设了 → Basic 校验）。

    策略本体在 `app/api_key_guard.py`，这里只解析环境变量并挂 hook。
    """
    spec = os.environ.get("VERILENS_AUTH", "").strip()
    user = pwd = None
    if spec and ":" in spec:
        user, pwd = spec.split(":", 1)

    from .api_key_guard import install

    install(app, user, pwd)


# 旧名保留：外部脚本/文档按 `_install_basic_auth` 引用时不会炸（行为已由新门禁取代）。
_install_basic_auth = _install_access_guard


def frontend_is_revamp() -> bool:
    """演示前端选择：revamp（改版候选稿，PR #143）/ main（主线）。

    - 默认 main：既有测试与开发沿用主线首页，行为不变。
    - 演示时由启动脚本设 VERILENS_FRONTEND=revamp，`/` 与 `/report`
      改走 `app/static/revamp/` 下的页面。
    - 主线页面始终可经 `/main` 与 `/main/report` 访问，不受开关影响。
    """
    return (os.environ.get("VERILENS_FRONTEND") or "main").strip().lower() == "revamp"


def _start_warmup() -> threading.Thread:
    """后台预热（Issue #107 任务 1③，承接 R12 / Issue #23 的预加载落地）。

    把「首张分析承担权重加载」的等待挪到启动阶段：app 起来后派一个 daemon
    线程加载 cls_domain + ui_unet 权重（缺权重/缺 torch 时安静跳过）。
    与首请求并发安全：各内核 load_model 已加锁 + 双重检查，二者只会加载一次，
    另一方阻塞等待后命中缓存（不会双重 torch.load）。
    不预热 open_vmunet（171MB 深度权重，daily_image 首图冷加载属预期）。
    """
    from .services import warmup as _warmup

    def _run() -> None:
        try:
            results = _warmup.warmup_all(include_open=False)
            for r in results:
                log.info("[warmup] %s -> %s (%s)", r.get("kernel"), r.get("status"), r.get("message", ""))
        except Exception as exc:  # noqa: BLE001 预热是优化项，任何失败都不应影响服务
            log.warning("[warmup] 预加载失败（不影响服务）：%s", exc)

    t = threading.Thread(target=_run, name="verilens-warmup", daemon=True)
    t.start()
    return t


def create_app() -> Flask:
    """应用工厂：便于测试注入与后续扩展（案例管理等）。"""
    app = Flask(__name__)
    # F21：请求体总大小上限（读取 request.files / request.form 时由 Flask 提前拦截 → 413）。
    #   在工厂里设，不在模块级 app 上重复设。
    app.config["MAX_CONTENT_LENGTH"] = MAX_CONTENT_LENGTH_BYTES
    _install_basic_auth(app)
    app.register_blueprint(upload_bp)
    app.register_blueprint(analyze_bp)
    app.register_blueprint(report_bp)
    app.register_blueprint(media_bp)
    app.register_blueprint(review_bp)
    app.register_blueprint(status_bp)
    app.register_blueprint(audit_bp)
    app.register_blueprint(console_bp)
    # 2027-01（第二轮）：批量送检（/batch 页面 + /api/batch/* 四个视图 / 三条路由规则）
    app.register_blueprint(batch_bp)
    # 2027-01-02（第三轮）：报告存证核验（/verify 页面自用接口，不是公开 API）
    app.register_blueprint(verify_bp)
    # 2027-01-02（第四轮）：运营看板（/dashboard 页面自用接口，不是公开 API）
    app.register_blueprint(dashboard_bp)

    @app.route("/")
    def index():
        # 2026-11-26：可选封面页（VERILENS_COVER=1 时，根路径先给封面，工作台移到 /workbench）
        if os.environ.get("VERILENS_COVER", "").strip() == "1":
            return send_from_directory(_REVAMP_DIR, "cover.html")
        return workbench()

    @app.route("/cover")
    def cover():
        return send_from_directory(_REVAMP_DIR, "cover.html")

    @app.route("/developers")
    def developers():
        return send_from_directory(_REVAMP_DIR, "api_docs.html")

    # 2027-01：API 控制台（内测）—— 与 /developers 同法直出静态页，走同一套访问门禁
    @app.route("/console")
    def api_console():
        return send_from_directory(_REVAMP_DIR, "console.html")

    # 2027-01（第二轮）：批量送检页 —— 同法直出静态页（无 <base>，资源写站点绝对路径）
    @app.route("/batch")
    def batch_page():
        return send_from_directory(_REVAMP_DIR, "batch.html")

    # 2027-01-02（第三轮）：报告存证核验页 —— 同法直出静态页；接口在 verify_bp（页面自用）
    @app.route("/verify")
    def verify_page():
        return send_from_directory(_REVAMP_DIR, "verify.html")

    # 2027-01-02（第四轮）：运营看板页 —— 同法直出静态页；接口在 dashboard_bp（页面自用）
    @app.route("/dashboard")
    def dashboard_page():
        return send_from_directory(_REVAMP_DIR, "dashboard.html")

    # 2026-11-26：直接访问 /api 时给说明页，不要抛 Flask 的裸 404
    @app.route("/api")
    def api_index():
        return redirect("/developers", code=302)

    @app.errorhandler(413)
    def _too_large(err):
        """请求体超过 24MB → 中文 JSON（不返回 Flask 的英文错误页）。

        2027-01-02（QA 次要修复）：413 是上传请求的结果，同样不允许缓存 —— 补
        `Cache-Control: no-store`（body / 状态码不变；`/verify` 页把 413 映射成 PDF 超限句）。
        """
        resp = jsonify({"success": False, "message": TOO_LARGE_MESSAGE})
        resp.status_code = 413
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.errorhandler(404)
    def _not_found(err):
        # 接口路径按 JSON 返回，页面路径回到封面（避免出现英文 Not Found 页）
        # 2027-01-02（R-A）：页面自用的 JSON 接口（`/verify/api/*`、`/dashboard/api/*`）未知子路径
        #   同样返回 JSON 404（否则会被 302 到 HTML 首页，前端 fetch 只跟到一页 HTML，无法给出可诊断提示）。
        path = request.path or ""
        if path.startswith("/api/") or _is_page_api(path):
            resp = jsonify({"success": False, "message": "接口不存在：%s" % path})
            resp.status_code = 404
            # 2027-01-02（QA 次要修复）：页面自用接口的 404 也带 no-store（不缓存接口响应）
            if _is_page_api(path):
                resp.headers["Cache-Control"] = "no-store"
            return resp
        # 静态资源与媒体文件保持 404，不要重定向（否则路径穿越测试会被转成 302）
        if path.startswith("/static/") or path.startswith("/media/"):
            return err, 404
        return redirect("/", code=302)

    @app.errorhandler(405)
    def _method_not_allowed(err):
        """405：页面自用的 JSON 接口（`/verify/api/*`、`/dashboard/api/*`）返回中文 JSON
        （带 no-store + Allow），其余路径保持 Flask 默认。

        2027-01-02（QA 次要修复，原为已知限制）：`GET /verify/api/verify` 只给页面 POST 用，
        之前是 Flask 默认 HTML 405；现收敛为与 404 同口径的 JSON 信封。
        2027-01-02（第四轮）：`/dashboard/api/*` 共用同一段判断（`_is_page_api`）。
        """
        path = request.path or ""
        if _is_page_api(path):
            resp = jsonify({"success": False, "message": "请求方法不允许：%s" % path})
            resp.status_code = 405
            resp.headers["Cache-Control"] = "no-store"
            methods = getattr(err, "valid_methods", None)
            if methods:
                resp.headers["Allow"] = ", ".join(methods)
            return resp
        return err, 405

    @app.route("/workbench")
    def workbench():
        if frontend_is_revamp():
            return send_from_directory(_REVAMP_DIR, "index.html")
        return render_template("index.html")

    @app.after_request
    def _no_store_html(resp):
        """2026-11-20：页面 HTML 一律不缓存 —— 改完样式后浏览器仍显示旧页面的坑太多次了。
        静态资源（css/js）靠 ?v= 版本号控制，这里只管 text/html。"""
        if resp.mimetype == "text/html":
            resp.headers["Cache-Control"] = "no-store, must-revalidate"
            resp.headers["Pragma"] = "no-cache"
        return resp

    @app.route("/main")
    def main_index():
        """强制主线首页（revamp 页面「返回主线」用；不受开关影响）。"""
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
                "GET  /api/cases/<case_id>/same-source (同源版本归组：尺寸 + pHash + 像素差异率)",
                "POST /api/analyze (multipart: file, case_id?, kernel? | JSON: case_id, filename, kernel?)",
                "POST /api/guess_domain (multipart: file)",
                "GET  /api/kernels",
                "GET  /api/cache",
                "POST /api/cache/clear (JSON: case_id? 缺省清全部)",
                "POST /api/report/generate (JSON: 分析结果 data 或 final)",
                "GET  /api/report/download/<report_id>",
                "GET  /api/review/queue",
                "POST /api/review/queue (JSON: case_id, filename, risk_level, score?, conclusion?, sha256?)",
                "POST /api/review/queue/sync (JSON: case_id, filename, risk_level, score?, sha256?)",
                "POST /api/review/queue/<item_id>/review (JSON: decision, note?, reviewer?)",
                "DELETE /api/review/queue/<item_id>",
                "GET  /api/audit?limit=N (操作审计日志：最近 N 条，默认 50，上限 200)",
                "GET  /api/status (运行环境自检：版本 / 内核就绪 / 目录与依赖检查)",
                "GET  /api/health (本接口：服务状态与对外接口清单，不含控制台管理接口)",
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
    # Issue #107：启动阶段后台预热（daemon 线程，不阻塞 serve；失败不影响服务）
    _start_warmup()
    app.run(host=_host, port=_port, debug=False)
