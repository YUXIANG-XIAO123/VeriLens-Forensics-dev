r"""首载耗时量化脚本（Issue #107 任务 1①③）。

把「首次分析约 57 秒 / 2-12 秒」之类的口径变成**可复现**的分解数据。

测量口径（每内核分开）：
  - weight_load_s     纯权重加载耗时（含 torch import + 建网 + load_state_dict + to(device)）
  - first_analyze_s   首次 analyze 端到端（含可能的权重加载 + 首次推理 + 预处理）
  - hot_analyze_s     稳态 analyze（缓存命中，仅推理 + 预处理）
  → 首次推理(冷) ≈ first_analyze_s - weight_load_s

★ 冷态保证：每个内核都在**独立子进程**里作为「首个且唯一的 analyze」跑，
  因此完整承担 torch import + CUDA 初始化 + 权重加载 + 首次推理，
  与「刚启动的 app 收到第一张图」的真实冷启动一致（同机顺序跑会把 torch/CUDA
  初始化摊到第一个内核上，低估后续内核）。

四种模式（每内核独立子进程，保证冷态干净且口径一致）：
  --mode load-only     纯权重加载（load_model 首次调用，含 torch import + 建网 + 读权重）
  --mode cold          优化前：首张 analyze 端到端（含全部冷启动），再测第二次（热态）
  --mode warmup-cold   优化后：先执行 warmup（模拟 app 启动后台预加载），再测「首次」analyze
  --mode hot           热态：预热 + 空跑后测稳态单张

用法（仓库根目录执行，.venv-gpu12）：
    .venv-gpu12\Scripts\python.exe scripts/bench_first_load.py --mode cold
    .venv-gpu12\Scripts\python.exe scripts/bench_first_load.py --mode warmup-cold
    .venv-gpu12\Scripts\python.exe scripts/bench_first_load.py --mode hot
    .venv-gpu12\Scripts\python.exe scripts/bench_first_load.py --mode load-only

默认 analyze 内核：ui_unet / traditional / daily_image。
cls_domain 是域分类器（/api/guess 用），不是 run_analysis 内核，
只在 --mode load-only 下显式测其权重加载（--kernels +cls_domain）。
open_vmunet（171MB）默认不跑，加 --kernels +open_vmunet 显式启用。
报告落盘 outputs/first_load_bench_<mode>_<ts>.json。
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

# 默认跑「可被 run_analysis 调度」的内核
_DEFAULT_KERNELS = ["ui_unet", "traditional", "daily_image"]
# 有独立权重、可单独测 load_model 的内核
_LOADABLE = {"ui_unet", "cls_domain", "open_vmunet"}


def _first_image() -> str:
    p = _ROOT / "tests/fixtures/negative/chat_ui.png"
    if p.is_file():
        return str(p)
    for c in sorted((_ROOT / "tests/fixtures/cases/grip").glob("c*_original.png")):
        return str(c)
    raise FileNotFoundError("找不到首测图片（tests/fixtures 缺失）")


# ------------------------------------------------------------- 单次分析计时
def _analyze_once(kernel: str, img: str) -> dict:
    """调一次 analyze（与线上同路径），返回 {status, s}。"""
    from app.services import analysis
    t0 = time.perf_counter()
    try:
        r = analysis.run_analysis(img, kernel=kernel)
    except Exception as exc:  # noqa: BLE001
        return {"status": f"error: {exc}", "s": round(time.perf_counter() - t0, 2)}
    dt = time.perf_counter() - t0
    if isinstance(r, dict) and "error" in r:
        return {"status": r["error"], "s": round(dt, 2)}
    status = "ok"
    if isinstance(r, dict) and r.get("final") and r["final"].get("status"):
        status = str(r["final"]["status"])
    return {"status": status, "s": round(dt, 2)}


def _pure_load(kernel: str) -> float:
    """纯权重加载耗时（独立调用 load_model，不进 analyze；含 torch import）。"""
    t0 = time.perf_counter()
    if kernel == "ui_unet":
        from forensics.kernels import provider_ui_unet as P
        P.load_model()
    elif kernel == "cls_domain":
        from app.services import domain_guess
        domain_guess._load()
    elif kernel == "open_vmunet":
        from forensics import model_loader
        model_loader.load_model()
    else:
        return 0.0  # traditional / daily_image 自身无独立权重
    return round(time.perf_counter() - t0, 2)


# ------------------------------------------------------------- 子进程 worker
def _worker_measure(mode: str, kernel: str, img: str, do_warmup: bool) -> dict:
    """在【当前（新）进程】里测一个内核。父进程为每个内核各起一个子进程跑它，
    保证 torch import + CUDA 初始化完整计入该内核的冷启动。"""
    row: dict = {"kernel": kernel}

    if mode == "load-only":
        if kernel in _LOADABLE:
            row["weight_load_s"] = _pure_load(kernel)
        else:
            row["note"] = "无独立权重"
        return row

    if do_warmup:
        # 模拟 app 启动时的后台预加载（cls_domain + ui_unet，open 不预热）
        t0 = time.perf_counter()
        from app.services import warmup  # noqa: E402
        results = warmup.warmup_all(include_open=False)
        row["warmup"] = {"elapsed_s": round(time.perf_counter() - t0, 2), "results": results}

    if mode == "hot":
        _analyze_once(kernel, img)  # 空跑吸收残余编译/内核选择
        r = _analyze_once(kernel, img)
        row["hot_analyze_s"] = r["s"]
        row["status"] = r["status"]
        return row

    # cold / warmup-cold：测「首次」analyze（含可能的加载），再测第二次（热）
    first = _analyze_once(kernel, img)
    second = _analyze_once(kernel, img)
    row["first_analyze_s"] = first["s"]
    row["first_status"] = first["status"]
    row["hot_analyze_s"] = second["s"]
    row["hot_status"] = second["status"]
    return row


def _run_worker(mode: str, kernel: str, img: str, do_warmup: bool) -> dict:
    """起一个独立子进程跑 _worker_measure，解析其输出的 JSON。"""
    cmd = [sys.executable, str(Path(__file__).resolve()),
           "--worker", "--mode", mode, "--kernel", kernel, "--image", img]
    if do_warmup:
        cmd.append("--do-warmup")
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", cwd=str(_ROOT))
    elapsed = round(time.perf_counter() - t0, 2)
    row: dict = {"kernel": kernel, "proc_s": elapsed}
    # worker 把结果 JSON 打到 stdout 最后一行；前面可能有 torch/timm 告警
    json_line = None
    for line in (proc.stdout or "").strip().splitlines():
        line = line.strip()
        if line.startswith("{"):
            json_line = line
    if json_line:
        try:
            row.update(json.loads(json_line))
        except json.JSONDecodeError:
            row["worker_error"] = (proc.stderr or "")[-400:]
    else:
        row["worker_error"] = ((proc.stderr or "") + "\n" + (proc.stdout or ""))[-400:]
    return row


# ------------------------------------------------------------- 主入口
def main() -> int:
    ap = argparse.ArgumentParser(description="首载耗时量化（Issue #107 任务 1①③）")
    ap.add_argument("--mode", choices=["load-only", "cold", "warmup-cold", "hot"], required=True)
    ap.add_argument("--kernels", default=None,
                    help="逗号分隔内核列表；默认 ui_unet,traditional,daily_image；"
                         "load-only 模式可加 cls_domain / open_vmunet")
    ap.add_argument("--image", default=None, help="首测图片路径（默认 tests/fixtures/negative/chat_ui.png）")
    ap.add_argument("--out", default=None, help="报告输出路径")
    # —— worker 内部参数（不对外暴露）——
    ap.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    ap.add_argument("--kernel", default=None, help=argparse.SUPPRESS)
    ap.add_argument("--do-warmup", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args()

    # worker 分支：在独立进程里测单个内核，输出单行 JSON
    if args.worker:
        img = args.image or _first_image()
        do_warmup = args.do_warmup or args.mode in ("warmup-cold", "hot")
        row = _worker_measure(args.mode, args.kernel, img, do_warmup)
        print(json.dumps(row, ensure_ascii=False), flush=True)
        return 0

    kernels = [k.strip() for k in args.kernels.split(",")] if args.kernels else list(_DEFAULT_KERNELS)
    img = args.image or _first_image()
    do_warmup = args.mode in ("warmup-cold", "hot")

    report = {
        "mode": args.mode,
        "image": Path(img).name,
        "env": {
            "python": sys.version.split()[0],
            "note": "每内核独立子进程，完整承担 torch import + CUDA 初始化（真实冷启动）",
        },
        "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "kernels": {},
    }

    for k in kernels:
        try:
            row = _run_worker(args.mode, k, img, do_warmup)
        except Exception as exc:  # noqa: BLE001
            row = {"kernel": k, "error": str(exc)}
        report["kernels"][k] = row
        print(f"[{args.mode}] {k:<12s} {json.dumps(row, ensure_ascii=False)}", flush=True)

    out = Path(args.out) if args.out else \
        _ROOT / "outputs" / f"first_load_bench_{args.mode}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n报告已写入 {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
