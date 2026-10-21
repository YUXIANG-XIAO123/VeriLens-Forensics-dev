"""daily_image 指标漂移归因实验（Issue #156）。

只做**归因**，不改融合口径 / 判据线 / 权重。四个子命令各对应任务里的一项验证：

    # ① 评测用图逐文件 SHA256 清单（写入 scripts/eval_manifests/）
    python scripts/attr_daily_image_drift.py manifest

    # ② 同环境重复性：对抽样图跑两遍，比对逐图分数是否逐位一致
    python scripts/attr_daily_image_drift.py repeat --dataset columbia

    # ③a 数据重转码：Columbia 原始 TIFF 与当前 PNG 的像素对照
    python scripts/attr_daily_image_drift.py transcode

    # ③b 解码环境：同一文件 PIL vs cv2 解码的像素对照
    python scripts/attr_daily_image_drift.py decode

    # ③c 抽样协议：0917 版脚本与当前脚本选出的文件名清单对照
    python scripts/attr_daily_image_drift.py samples --old-script <0917 版脚本路径>

所有子命令只读数据，输出为可粘贴进文档的纯文本。
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import sys
from pathlib import Path

import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

from scripts.eval_daily_image import ADAPTERS, sample_balanced  # noqa: E402

DATASETS = {
    "columbia": _ROOT / "data" / "Columbia" / "png",
    "autosplice": _ROOT / "data" / "AutoSplice" / "extracted" / "AutoSplice",
    "grip": _ROOT / "data" / "GRIP_CMFD" / "extracted" / "CMFDdb_grip",
}
MANIFEST_DIR = _ROOT / "scripts" / "eval_manifests"


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _rel(path: str) -> str:
    try:
        return str(Path(path).resolve().relative_to(_ROOT)).replace("\\", "/")
    except ValueError:
        return str(Path(path).resolve())


def _picked(dataset: str, per_class: int = 50) -> list[dict]:
    return sample_balanced(ADAPTERS[dataset](DATASETS[dataset]), per_class)


# ---------------------------------------------------------------- ① 清单
def cmd_manifest(args) -> int:
    MANIFEST_DIR.mkdir(parents=True, exist_ok=True)
    for ds in (args.dataset or list(DATASETS)):
        picked = _picked(ds, args.per_class)
        files = []
        for t in picked:
            p = Path(t["path"])
            files.append({
                "id": t["id"],
                "group": t["group"],
                "label": t["label"],
                "path": _rel(t["path"]),
                "bytes": p.stat().st_size,
                "sha256": _sha256(p),
            })
        out = {
            "dataset": ds,
            "generated_by": "scripts/attr_daily_image_drift.py",
            "sampling": f"sample_balanced(per_class={args.per_class})，等距、无随机种子",
            "n": len(files),
            "n_positive": sum(1 for f in files if f["label"] == 1),
            "files": files,
        }
        dst = MANIFEST_DIR / f"daily_image_{ds}_20261010.json"
        dst.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"[manifest] {ds}: {len(files)} 张 → {_rel(str(dst))}")
    return 0


# ---------------------------------------------------------------- ② 重复性
def cmd_repeat(args) -> int:
    from app.services import analysis

    picked = _picked(args.dataset, args.per_class)
    if args.limit:
        picked = picked[: args.limit]

    def run_once() -> list[dict]:
        rows = []
        for t in picked:
            r = analysis.run_analysis(t["path"], kernel="daily_image")
            if "error" in r:
                rows.append({"id": t["id"], "error": r["error"]})
                continue
            rows.append({
                "id": t["id"],
                "final": r["final"].get("score"),
                "deep": (r["deep"] or {}).get("score"),
                "trad": (r["traditional"] or {}).get("score"),
            })
        return rows

    print(f"[repeat] {args.dataset}｜抽样 {len(picked)} 张｜跑两遍（同环境、同文件）")
    a = run_once()
    b = run_once()
    diff = [(x, y) for x, y in zip(a, b) if x != y]
    print(f"  第一遍 final 分数样本：{[r.get('final') for r in a[:5]]}")
    print(f"  第二遍 final 分数样本：{[r.get('final') for r in b[:5]]}")
    print(f"  逐图不一致：{len(diff)} / {len(a)}")
    for x, y in diff[:10]:
        print(f"    {x['id']}: {x} vs {y}")
    print(f"  结论：{'完全一致（评测本身确定性，可复现）' if not diff else '存在不一致 → 评测本身不稳定'}")
    return 0


# ---------------------------------------------------------------- ③a 重转码
def _read_cv2(path: Path):
    import cv2
    buf = np.fromfile(str(path), dtype=np.uint8)
    return cv2.imdecode(buf, cv2.IMREAD_COLOR)


def cmd_transcode(args) -> int:
    """Columbia：原始 TIFF（官方）vs 当前评测用 PNG（本地转存）。

    PNG 是无损容器；若转换只做了「解码 → 原样写 PNG」，两者像素应逐位相同。
    逐位相同 → 「重转码」不可能解释指标变化（该变量被排除）。
    """
    import cv2  # noqa: F401  （_read_cv2 内部使用；此处仅确保依赖可用时早失败）

    root = _ROOT / "data" / "Columbia"
    tif_root = root / "extracted"
    picked = _picked("columbia", args.per_class)
    if args.limit:
        picked = picked[: args.limit]
    same = diff = missing = 0
    max_diffs: list[tuple[str, int | str]] = []
    for t in picked:
        png = Path(t["path"])
        sub = "4cam_auth" if t["label"] == 0 else "4cam_splc"
        tif = tif_root / sub / sub / f"{png.stem}.tif"
        if not tif.is_file():
            missing += 1
            continue
        a, b = _read_cv2(tif), _read_cv2(png)
        if a is None or b is None:
            missing += 1
            continue
        if a.shape != b.shape:
            diff += 1
            max_diffs.append((png.stem, f"shape {a.shape} vs {b.shape}"))
            continue
        d = int(np.abs(a.astype(np.int16) - b.astype(np.int16)).max())
        max_diffs.append((png.stem, d))
        if d == 0:
            same += 1
        else:
            diff += 1
    print(f"[transcode] Columbia 抽样 {len(picked)} 张｜TIFF 缺失 {missing} 张")
    print(f"  像素逐位相同：{same}｜不同：{diff}")
    if max_diffs:
        print(f"  差异样本（前 5）：{max_diffs[:5]}")
    print(f"  结论：{'PNG 与官方 TIFF 像素逐位一致 → 转码不是变量' if diff == 0 and missing == 0 else '存在像素差异 → 转码是候选变量'}")
    return 0


# ---------------------------------------------------------------- ③b 解码环境
def cmd_decode(args) -> int:
    """同一文件：PIL 解码 vs cv2 解码（均为 BGR/RGB→BGR 后比较）。"""
    import cv2
    from PIL import Image

    print(f"[decode] {args.dataset}｜抽样 {args.per_class * 2} 张（或 --limit）")
    picked = _picked(args.dataset, args.per_class)
    if args.limit:
        picked = picked[: args.limit]
    same = diff = 0
    worst = []
    for t in picked:
        p = Path(t["path"])
        buf = np.fromfile(str(p), dtype=np.uint8)
        cv_img = cv2.imdecode(buf, cv2.IMREAD_COLOR)
        pil_img = np.asarray(Image.open(p).convert("RGB"))[:, :, ::-1]
        if cv_img is None or cv_img.shape != pil_img.shape:
            diff += 1
            worst.append((p.name, "shape/decode"))
            continue
        d = int(np.abs(cv_img.astype(np.int16) - pil_img.astype(np.int16)).max())
        if d == 0:
            same += 1
        else:
            diff += 1
            worst.append((p.name, d))
    print(f"  像素逐位相同：{same}｜不同：{diff}")
    if worst:
        print(f"  差异样本（前 5）：{worst[:5]}")
    print(f"  结论：{'PIL 与 cv2 解码逐位一致 → 解码器不是变量' if diff == 0 else '两种解码器存在差异 → 解码是候选变量'}")
    return 0


# ---------------------------------------------------------------- ③c 抽样协议
def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, str(path))
    mod = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(mod)
    return mod


def cmd_samples(args) -> int:
    """用 0917 版脚本与当前脚本各算一次抽样清单，比对文件名与内容哈希。"""
    old_path = Path(args.old_script)
    if not old_path.is_file():
        print(f"[samples] 找不到旧版脚本：{old_path}")
        return 2
    old = _load_module(old_path, "eval_daily_image_0917")
    new = _load_module(_ROOT / "scripts" / "eval_daily_image.py", "eval_daily_image_now")
    total_mismatch = 0
    for ds in (args.dataset or list(DATASETS)):
        root = DATASETS[ds]
        o = old.sample_balanced(old.ADAPTERS[ds](root), args.per_class)
        n = new.sample_balanced(new.ADAPTERS[ds](root), args.per_class)
        o_ids = [t["id"] for t in o]
        n_ids = [t["id"] for t in n]
        o_paths = [str(Path(t["path"]).resolve()) for t in o]
        n_paths = [str(Path(t["path"]).resolve()) for t in n]
        id_same = o_ids == n_ids
        path_same = o_paths == n_paths
        print(f"[samples] {ds}: 0917 {len(o)} 张 / 当前 {len(n)} 张｜文件名一致 {id_same}｜路径一致 {path_same}")
        if not (id_same and path_same):
            total_mismatch += 1
            print(f"  旧：{o_ids[:5]} ...  新：{n_ids[:5]} ...")
    print(f"  结论：{'两次抽样完全同一批文件 → 抽样协议不是变量' if total_mismatch == 0 else f'{total_mismatch} 个数据集抽样不一致'}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="daily_image 指标漂移归因实验（Issue #156）")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("manifest", help="生成评测用图逐文件 SHA256 清单")
    p.add_argument("--dataset", choices=sorted(DATASETS))
    p.add_argument("--per-class", type=int, default=50)
    p.set_defaults(func=cmd_manifest)

    p = sub.add_parser("repeat", help="同环境重跑两遍，比对逐图分数")
    p.add_argument("--dataset", default="columbia", choices=sorted(DATASETS))
    p.add_argument("--per-class", type=int, default=50)
    p.add_argument("--limit", type=int, default=0)
    p.set_defaults(func=cmd_repeat)

    p = sub.add_parser("transcode", help="Columbia TIFF vs PNG 像素对照")
    p.add_argument("--per-class", type=int, default=50)
    p.add_argument("--limit", type=int, default=0)
    p.set_defaults(func=cmd_transcode)

    p = sub.add_parser("decode", help="PIL vs cv2 解码像素对照")
    p.add_argument("--dataset", default="columbia", choices=sorted(DATASETS))
    p.add_argument("--per-class", type=int, default=50)
    p.add_argument("--limit", type=int, default=0)
    p.set_defaults(func=cmd_decode)

    p = sub.add_parser("samples", help="0917 版 vs 当前版抽样清单对照")
    p.add_argument("--old-script", required=True)
    p.add_argument("--dataset", choices=sorted(DATASETS))
    p.add_argument("--per-class", type=int, default=50)
    p.set_defaults(func=cmd_samples)

    args = ap.parse_args()
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
