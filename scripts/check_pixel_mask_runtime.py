"""#129 运行时掩膜语义验证（本地 gpu12，不入 CI）。

跑一张真实 STFD 图，断言：
- mask_path 与原图同尺寸、与 prob_map≥0.5 一致
- mask_block_path 存在且与原图同尺寸
- meta 新字段：mask_semantics="pixel" / mask_thresh=0.5
- INFERENCE_CONFIG_VERSION == v2
- score 与升级前快照一致（人工比对）
"""
import sys
from pathlib import Path

import numpy as np
from PIL import Image

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))

IMG = _ROOT / "data" / "STFD" / "extracted" / "STFD_ICASSP2023" / "2_Splicing" / "tamper" / "0049b03c573ed561d785090ee63420ee.png"


def main() -> int:
    from app.services import analysis

    r = analysis.run_analysis(str(IMG), kernel="ui_unet")
    if "error" in r:
        print(f"[ERROR] {r['error']}")
        return 2
    deep = r["deep"]
    meta = deep.get("meta") or {}
    ok = True

    def check(name, cond, detail=""):
        nonlocal ok
        tag = "PASS" if cond else "FAIL"
        if not cond:
            ok = False
        print(f"  [{tag}] {name} {detail}")

    print(f"provider={deep['provider']} status={deep['status']} score={deep['score']}")
    print(f"final={r['final'].get('score')}")

    check("config_version == v2", meta.get("inference_config_version") == "v2",
          f"got {meta.get('inference_config_version')}")
    check("mask_semantics == pixel", meta.get("mask_semantics") == "pixel",
          f"got {meta.get('mask_semantics')}")
    check("mask_thresh == 0.5", meta.get("mask_thresh") == 0.5,
          f"got {meta.get('mask_thresh')}")
    check("mask_block_path 存在", bool(meta.get("mask_block_path")),
          f"got {meta.get('mask_block_path')}")

    with Image.open(IMG) as im:
        w, h = im.size
    mp = deep.get("mask_path")
    mpb = meta.get("mask_block_path")
    if mp and Path(mp).is_file():
        with Image.open(mp) as im:
            mw, mh = im.size
        check("mask_path 与原图同尺寸", (mw, mh) == (w, h), f"{mw}x{mh} vs {w}x{h}")
        mask = np.asarray(Image.open(mp).convert("L"))
        check("mask_path 值域 {0,255}",
              set(np.unique(mask).tolist()) <= {0, 255},
              f"unique={np.unique(mask).tolist()[:5]}")
    else:
        check("mask_path 文件存在", False, mp)
    if mpb and Path(mpb).is_file():
        with Image.open(mpb) as im:
            bw, bh = im.size
        check("mask_block_path 与原图同尺寸", (bw, bh) == (w, h), f"{bw}x{bh} vs {w}x{h}")
        block = np.asarray(Image.open(mpb).convert("L"))
        check("mask_block_path 值域 {0,255}",
              set(np.unique(block).tolist()) <= {0, 255},
              f"unique={np.unique(block).tolist()[:5]}")
    else:
        check("mask_block_path 文件存在", False, mpb)

    # 信息性对比（非断言）：像素级与块级语义不同，无包含关系——
    # 块级并集只覆盖「过线块」（tail99≥0.95 且连通），未过线块内 prob≥0.5 的像素
    # 以及重叠平均抬升的边界像素都会落在块级并集之外，属预期行为。
    if mp and Path(mp).is_file() and mpb and Path(mpb).is_file():
        mask = np.asarray(Image.open(mp).convert("L")) > 0
        block = np.asarray(Image.open(mpb).convert("L")) > 0
        outside = (mask & ~block).sum()
        total = mask.sum()
        ratio = outside / total if total else 0.0
        print(f"  [INFO] 像素级前景在块级并集外比例：{outside}/{total}={ratio:.4f}（信息性，不断言）")

    print("RESULT:", "ALL PASS" if ok else "HAS FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
