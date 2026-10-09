# -*- coding: utf-8 -*-
"""前端体检脚本（只读审计工具，非测试）

用途：本地起服务 + 无头浏览器 CDP 驱动，逐视口走完「首页 → 域确认 → 结果 → 报告页」，
      量测横向溢出、越界元素、重复 id、触控目标尺寸、控制台 JS 错误，并留存截图。
      **不修改任何代码**。

背景（2026-09-26）：本脚本首次运行即发现 `index.html` 内联 JS 语法错误导致的全页交互失效
（既有测试只断言字符串存在，抓不到语法错误；PR #115 已修，并另加 `node --check` 守卫测试）。

用法：
    # 依赖：见 requirements-dev.txt（websocket-client / requests 为开发审计工具依赖）
    #   安装：pip install -r requirements-dev.txt
    set FE_PORT=5131                 # 可选，默认 5131
    set FE_OUT=.audit_out            # 可选，输出目录（截图 + audit.json + 日志）
    set FE_IMG=<样本图路径>          # 可选，默认【仓库内】examples/testdata/tampered_sample.png
    set FE_PAGE=main                 # 可选，页面 profile（见 PAGE_PROFILES）
    python scripts/fe_audit.py

判定口径：
    横向溢出   documentElement.scrollWidth - clientWidth > 0
    越界元素   元素 boundingRect.right > clientWidth 或 left < 0（宽高均 > 0）
    触控目标   button / select / [role=button] 宽或高 < 32px
    JS 错误    window 上收集的 uncaught error

注意：本脚本会自行启动一个 Edge 实例（**勿杀 `msedgewebview2.exe`，那是宿主应用进程**）。
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys
import time
import urllib.request

import websocket  # websocket-client

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _pick_service_python() -> str:
    """挑一个**能 import torch** 的解释器来起服务。

    2026-09-27 修复：此前用 `sys.executable` 兜底，若本脚本本身是用「没有 torch 的解释器」
    （例如系统的默认 python）启动的，服务里所有深度内核都会不可用 ——
    表现为预热分析 1s 返回 0.0、域识别失败、确认门禁永不解除。
    """
    cands = [os.environ.get("FE_PY"), sys.executable,
             r"F:\_verilens_repro\venv312\Scripts\python.exe"]
    for c in cands:
        if not c or not os.path.isfile(c):
            continue
        try:
            r = subprocess.run([c, "-c", "import torch"], capture_output=True, timeout=120)
            if r.returncode == 0:
                return c
        except Exception:
            continue
    return os.environ.get("FE_PY") or sys.executable


PY = _pick_service_python()
EDGE = os.environ.get("FE_EDGE", r"C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
PORT = int(os.environ.get("FE_PORT", 5131))
CDP_PORT = int(os.environ.get("FE_CDP_PORT", 9355))
OUT = os.environ.get("FE_OUT", os.path.join(PROJECT_ROOT, ".audit_out"))
PROFILE = os.environ.get("FE_PROFILE", os.path.join(OUT, "edge_profile"))
# 2026-10-10（#144）：默认样本改为【仓库内】路径 —— 原先写死 Owner 机器路径，
#   任何非 Owner 机器上跑都会「样本图不存在」直接退出。演示样本改由 FE_IMG 显式指定。
IMG = os.environ.get("FE_IMG",
                     os.path.join(PROJECT_ROOT, "examples", "testdata", "tampered_sample.png"))
VIEWPORTS = [("desktop_1440", 1440, 900), ("mobile_390", 390, 844)]

# 2026-10-10（#144）：页面 profile —— 把「页面 → 选择器」从硬编码改为配置。
#   原因：原先按主线按钮 id 硬编码（domainConfirmBtn / submitBtn / reportBtn），导致
#     ① 走不到其它页面（如候选稿 app/static/revamp/，其 id 与主线完全不同）
#     ② 未来 UI 改版后本脚本会【静默走偏】。
#   新增页面时在 PAGE_PROFILES 加一条；
#   ★ 缺 profile 名或缺必填选择器时【明确报错退出】—— 不静默跳过。
PAGE_PROFILES = {
    "main": {
        # 当前仅登记主线。候选稿（app/static/revamp/）的 profile 待 PR #143 合并后，
        # 按其【实际交互步数】核对再加 —— 候选稿的步数与主线不同（无独立「提交」步），
        # 仅换选择器不足以描述，需一并扩展为「步骤序列」。
        "ready": "document.getElementById('uploadForm').classList.contains('stage-2')",
        "domain_ready": ("(function(){var b=document.getElementById('domainConfirmBtn');"
                         "return !!b && !b.disabled;})()"),
        "domain_confirm": "document.getElementById('domainConfirmBtn').click()",
        "submit": "document.getElementById('submitBtn').click()",
        "result_ready": "document.getElementById('resultBox').classList.contains('show')",
        "report": "document.getElementById('reportBtn').click()",
    },
}

PAGE = os.environ.get("FE_PAGE", "main")
if PAGE not in PAGE_PROFILES:
    raise SystemExit("未知 FE_PAGE=%r；已登记：%s"
                     % (PAGE, ", ".join(sorted(PAGE_PROFILES))))
_REQUIRED = ("ready", "domain_ready", "domain_confirm", "result_ready", "report")
_MISSING = [k for k in _REQUIRED if not PAGE_PROFILES[PAGE].get(k)]
if _MISSING:
    raise SystemExit("FE_PAGE=%s 缺少必填选择器：%s" % (PAGE, ", ".join(_MISSING)))
PF = PAGE_PROFILES[PAGE]

MEASURE = r"""
(() => {
  const de = document.documentElement, vw = de.clientWidth;
  const overflowing = [];
  document.querySelectorAll('body *').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && (r.right > vw + 1 || r.left < -1)) {
      overflowing.push({tag: el.tagName.toLowerCase(), id: el.id || '', cls: String(el.className||'').slice(0,40),
                        left: Math.round(r.left), right: Math.round(r.right)});
    }
  });
  const idCount = {};
  document.querySelectorAll('[id]').forEach(e => idCount[e.id] = (idCount[e.id] || 0) + 1);
  const dupIds = Object.entries(idCount).filter(([,v]) => v > 1).map(([k,v]) => k + ' x' + v);
  const smallTargets = [];
  document.querySelectorAll('button, select, [role=button]').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width > 0 && r.height > 0 && (r.height < 32 || r.width < 32)) {
      smallTargets.push({id: el.id || '', text: (el.textContent||'').trim().slice(0,16), w: Math.round(r.width), h: Math.round(r.height)});
    }
  });
  const txt = id => { const e = document.getElementById(id); return e ? (e.textContent||'').trim().slice(0, 60) : null; };
  const cls = id => { const e = document.getElementById(id); return e ? e.className : null; };
  return JSON.stringify({
    vw, scrollW: de.scrollWidth, overflowX: de.scrollWidth - vw, scrollH: de.scrollHeight,
    overflowingCount: overflowing.length, overflowing: overflowing.slice(0, 10),
    dupIds, smallCount: smallTargets.length, small: smallTargets.slice(0, 6),
    state: {stage: cls('uploadForm'), guess: txt('guessBox'), err: txt('errorBox'),
            score: txt('rScore'), scope: txt('rScopeNote'),
            resultShown: !!(document.getElementById('resultBox')||{}).classList?.contains?.('show')},
    jsErrors: (window.__errs || []).slice(0, 6),
  });
})()
"""

os.makedirs(OUT, exist_ok=True)
LOG = open(os.path.join(OUT, "audit_log.txt"), "w", encoding="utf-8", buffering=1)


def PL(*a):
    s = " ".join(str(x) for x in a)
    print(s, flush=True)
    LOG.write(s + "\n")


def _port_in_use(port: int) -> bool:
    """端口是否已被占用（用于阻止"连到残留旧服务"造成的静默误判）。"""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main() -> int:
    if not os.path.isfile(IMG):
        PL("样本图不存在：", IMG, "→ 请用 FE_IMG 指定")
        return 1
    # 2026-09-27：端口占用前置检查。
    #   若上一次运行残留的服务还在监听，本脚本的「服务就绪」探测会连到**旧服务**，
    #   而旧服务可能是用「没有 torch 的解释器」起的 → 内核不可用 → 结论全是误判。
    if _port_in_use(PORT):
        PL("✗ 端口 %d 已被占用 —— 很可能是上一次运行残留的服务进程。" % PORT)
        PL("  直接继续会连到旧服务，导致「深度内核不可用 / 分数 0.0」等误判。")
        PL("  请先结束残留进程，或用 FE_PORT 换一个端口重跑。")
        return 1
    env = dict(os.environ, VERILENS_HOST="127.0.0.1", VERILENS_PORT=str(PORT))
    PL("服务解释器:", PY)
    srv = subprocess.Popen([PY, "-m", "app.app"], cwd=PROJECT_ROOT, env=env,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    edge = None
    try:
        time.sleep(2)
        if srv.poll() is not None:
            PL("✗ 服务进程已退出（返回码 %s）—— 多半是端口/环境问题" % srv.returncode)
            return 1
        for _ in range(30):
            time.sleep(2)
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{PORT}/", timeout=5)
                break
            except Exception:
                pass
        PL("服务就绪")

        # 预热：先跑一次分析，避免逐视口各冷启动一次
        import requests
        t0 = time.time()
        with open(IMG, "rb") as fh:
            r = requests.post(f"http://127.0.0.1:{PORT}/api/analyze",
                              files={"file": (os.path.basename(IMG), fh, "image/jpeg")},
                              data={"kernel": "ui_unet", "case_id": "feaudit"}, timeout=600).json()
        d = r.get("data") or {}
        PL("预热分析: %.0fs | 分数 %s | 内核 %s" % (time.time() - t0,
                                                (d.get("final") or {}).get("score"), d.get("kernel_used")))

        edge = subprocess.Popen([EDGE, "--headless=new", "--disable-gpu", "--no-first-run",
                                 f"--remote-debugging-port={CDP_PORT}", f"--user-data-dir={PROFILE}",
                                 "about:blank"],
                                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        ws_url = None
        for _ in range(30):
            time.sleep(1)
            try:
                tabs = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/list", timeout=3).read())
                pages = [t for t in tabs if t.get("type") == "page"]
                if pages:
                    ws_url = pages[0]["webSocketDebuggerUrl"]
                    break
            except Exception:
                pass
        if not ws_url:
            PL("无法连接无头浏览器 CDP")
            return 1
        ws = websocket.create_connection(ws_url, timeout=240, suppress_origin=True)
        mid = [0]

        def cmd(m, p=None):
            mid[0] += 1
            ws.send(json.dumps({"id": mid[0], "method": m, "params": p or {}}))
            while True:
                r = json.loads(ws.recv())
                if r.get("id") == mid[0]:
                    return r

        def js(expr):
            return cmd("Runtime.evaluate", {"expression": expr, "returnByValue": True})["result"]["result"].get("value")

        def wait_for(expr, limit=300, label=""):
            t0 = time.time()
            while time.time() - t0 < limit:
                if js(expr):
                    PL("      ✓ %s（%.0fs）" % (label, time.time() - t0))
                    return True
                time.sleep(1)
            PL("      ✗ %s 超时（%.0fs）" % (label, time.time() - t0))
            return False

        def shot(name):
            d = cmd("Page.captureScreenshot", {"format": "png"})
            open(os.path.join(OUT, name + "_视口.png"), "wb").write(base64.b64decode(d["result"]["data"]))
            m = cmd("Page.getLayoutMetrics")["result"]["cssContentSize"]
            d2 = cmd("Page.captureScreenshot", {"format": "png", "captureBeyondViewport": True,
                                                "clip": {"x": 0, "y": 0, "width": m["width"],
                                                         "height": min(m["height"], 8000), "scale": 1}})
            open(os.path.join(OUT, name + "_全页.png"), "wb").write(base64.b64decode(d2["result"]["data"]))
            PL("      截图 %s（%.0f×%.0f）" % (name, m["width"], m["height"]))

        def set_file(path):
            doc = cmd("DOM.getDocument", {"depth": 1})["result"]["root"]["nodeId"]
            node = cmd("DOM.querySelector", {"nodeId": doc, "selector": "#fileInput"})["result"]["nodeId"]
            cmd("DOM.setFileInputFiles", {"files": [path], "nodeId": node})

        cmd("Page.enable"); cmd("DOM.enable"); cmd("Runtime.enable")
        cmd("Page.addScriptToEvaluateOnNewDocument",
            {"source": "window.__errs=[];window.addEventListener('error',e=>window.__errs.push(String(e.message)));"})

        results = {}
        for name, w, h in VIEWPORTS:
            PL("")
            PL("=== 视口 %s (%d×%d) ===" % (name, w, h))
            cmd("Emulation.setDeviceMetricsOverride",
                {"width": w, "height": h, "deviceScaleFactor": 1, "mobile": w < 600})
            st = {}
            cmd("Page.navigate", {"url": f"http://127.0.0.1:{PORT}/"})
            time.sleep(3)
            st["1_首页"] = json.loads(js(MEASURE)); shot(name + "_1_首页")

            set_file(IMG)
            # 注意：域确认的显隐由 #uploadForm 的 stage-N 类控制（不是 #domainConfirm 的 show）
            if not wait_for(PF["ready"], 90, "域确认就绪[%s]" % PAGE):
                PL("      诊断: stage=%s | files=%s | errs=%s" % (
                    js("document.getElementById('uploadForm').className"),
                    js("document.getElementById('fileInput').files.length"),
                    js("JSON.stringify(window.__errs||[])")))
            # 2026-09-27：确认门禁上线后，识别未返回 / 未选检测模式时「确认当前路径」是禁用的 → 先等它可用
            wait_for(PF["domain_ready"], 150, "确认按钮可用[%s]" % PAGE)
            time.sleep(1)
            st["2_域确认"] = json.loads(js(MEASURE)); shot(name + "_2_域确认")

            js(PF["domain_confirm"])
            time.sleep(1)
            if PF.get("submit"):
                js(PF["submit"])
            wait_for(PF["result_ready"], 300, "分析完成[%s]" % PAGE)
            time.sleep(1)
            st["3_结果"] = json.loads(js(MEASURE)); shot(name + "_3_结果")

            js(PF["report"])
            time.sleep(8)
            st["4_报告页"] = json.loads(js(MEASURE)); shot(name + "_4_报告页")

            for k, v in st.items():
                s = v.get("state", {})
                PL("   [%s] 溢出 %dpx | 越界 %d | 重复id %d | 小目标 %d | JS错误 %d | stage=%s | score=%s" % (
                    k, v.get("overflowX", -1), v.get("overflowingCount", -1), len(v.get("dupIds", [])),
                    v.get("smallCount", -1), len(v.get("jsErrors", [])), s.get("stage"), s.get("score")))
                for b in v.get("overflowing", [])[:4]:
                    PL("        ⚠ %s#%s.%s left=%s right=%s" % (b["tag"], b["id"], b["cls"][:20], b["left"], b["right"]))
                if v.get("dupIds"):
                    PL("        重复 id: %s" % v["dupIds"])
                if v.get("small"):
                    PL("        小目标: %s" % [(x["id"] or x["text"], x["w"], x["h"]) for x in v["small"][:4]])
                if v.get("jsErrors"):
                    PL("        JS 错误: %s" % v["jsErrors"][:3])
            results[name] = st
            json.dump(results, open(os.path.join(OUT, "audit.json"), "w", encoding="utf-8"),
                      ensure_ascii=False, indent=1)
        PL("")
        PL("DONE  →  结果目录:", OUT)
        ws.close()
        return 0
    finally:
        if edge:
            edge.terminate()
        srv.terminate()
        LOG.close()


if __name__ == "__main__":
    raise SystemExit(main())
