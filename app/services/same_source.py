"""同源版本对照：把「同一张原图的多个篡改版本」归到一起，对照各自结论。

用途（2026-11-07 Owner）：档案里的「新版本判定」原来只按文件名判版本，
看不到「同一张图改不同地方，结论差多少」。这里按图像内容分组，组内列出各版本的检出结论。

判定依据（三条同时满足才算同源）：

1. 像素尺寸完全相同
2. pHash（8×8 DCT，64 位）汉明距离 ≤ `PHASH_MAX_DIST` —— 粗筛，挡住完全不相干的图
3. 逐像素差异率（灰度差 > 12 记为差异）≤ `DIFF_MAX_RATE` —— 主判据

阈值来自实测（2026-11-07，演示样本 8 个变体 + 2 张独立手机截图）：
同源 pHash 0–6、差异率 0.19%–1.00%；不同源 pHash 29–35、布局不同时差异率 5.87%。
差异率是真正定夺的一条，pHash 只用来先排除明显不同的图。

阈值保守：宁可把同源拆成两组（用户看得见两份），也不把不相干的两张并成一组。
已知缺口：**同尺寸但内容完全不同的两张手机截图**（同为 1080×2400 这类）缺真实样本验证，
在补样本之前不放开阈值；界面上按「自动判定，仅供参考」标注。
"""
from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from forensics.traditional.io_utils import read_image_bgr

PHASH_MAX_DIST = 20     # 粗筛。真实样本：同源 0–6、不同源 29–35；内容极简的图（纯色块）
                        # 上同源变体也可能到 16，故粗筛放宽，最终由差异率定夺
DIFF_MAX_RATE = 0.02    # 主判据。真实样本：同源 0.19%–1.00%，不同布局 5.87%
DIFF_PIXEL_TOL = 12     # 单个像素灰度差超过该值才算「不同」
MAX_GROUP_FOR_PAIRING = 32   # 同尺寸组超过这个数不做两两比较（防 O(n²) 解码）

_UNREADABLE = "无法读取"


def phash(img, hash_size: int = 8, highfreq: int = 4) -> np.ndarray:
    """pHash：缩到 32×32 灰度 → DCT → 取左上 8×8 低频 → 与中位数比较成 64 位。"""
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    g = cv2.resize(g, (hash_size * highfreq, hash_size * highfreq), interpolation=cv2.INTER_AREA)
    d = cv2.dct(np.float32(g))
    low = d[:hash_size, :hash_size]
    med = np.median(low[1:].flatten())
    return (low > med).flatten()


def hamming(a: np.ndarray, b: np.ndarray) -> int:
    return int(np.count_nonzero(a != b))


def pixel_diff_rate(a, b) -> float | None:
    """同尺寸下逐像素差异占比；尺寸不同返回 None。"""
    if a.shape[:2] != b.shape[:2]:
        return None
    ga = cv2.cvtColor(a, cv2.COLOR_BGR2GRAY).astype(np.int16)
    gb = cv2.cvtColor(b, cv2.COLOR_BGR2GRAY).astype(np.int16)
    return float(np.mean(np.abs(ga - gb) > DIFF_PIXEL_TOL))


def is_same_source(a_img, a_hash, b_img, b_hash) -> bool:
    """三条判据同时满足才算同源。"""
    if a_img.shape[:2] != b_img.shape[:2]:
        return False
    if hamming(a_hash, b_hash) > PHASH_MAX_DIST:
        return False
    rate = pixel_diff_rate(a_img, b_img)
    return rate is not None and rate <= DIFF_MAX_RATE


def _group_files(files: list[dict]) -> tuple[list[list[dict]], list[str]]:
    """把文件按同源关系分组。

    files: [{filename, path, analysis?}]
    返回 (groups, unreadable)；groups 内按文件名排序，组间按组内文件数降序。
    贪心比对「组代表」而非传递闭包：宁可少聚，不做过并。
    """
    unreadable: list[str] = []
    loaded: list[dict] = []
    for f in files:
        try:
            img = read_image_bgr(str(f["path"]))
        except Exception:
            img = None
        if img is None:
            unreadable.append(f["filename"])
            continue
        loaded.append({**f, "img": img, "hash": phash(img)})

    groups: list[list[dict]] = []
    for item in loaded:
        placed = False
        for g in groups:
            rep = g[0]
            if is_same_source(rep["img"], rep["hash"], item["img"], item["hash"]):
                g.append(item)
                placed = True
                break
        if not placed:
            groups.append([item])

    # 组内按文件名排序；差异率相对组内第一个（基准）
    for g in groups:
        g.sort(key=lambda x: x["filename"])
        base = g[0]
        for v in g:
            v["pixel_diff_rate"] = 0.0 if v is base else pixel_diff_rate(base["img"], v["img"])

    groups.sort(key=lambda g: (-len(g), g[0]["filename"]))
    return groups, unreadable


def list_groups(case_dir, files: list[dict]) -> dict:
    """对给定文件列表做同源分组，返回可直接下发的结构。

    files 由调用方给出（含 filename / path / analysis），保持与 storage 的职责边界。
    """
    case_dir = Path(case_dir)
    groups, unreadable = _group_files(files)

    payload = []
    for idx, g in enumerate(groups, start=1):
        h, w = g[0]["img"].shape[:2]
        versions = []
        for i, v in enumerate(g):
            versions.append({
                "filename": v["filename"],
                "size": v.get("size"),
                "is_base": i == 0,
                "pixel_diff_rate": None if v["pixel_diff_rate"] is None
                                   else round(v["pixel_diff_rate"], 6),
                "analysis": v.get("analysis"),
            })
        payload.append({
            "group_id": idx,
            "width": w,
            "height": h,
            "count": len(versions),
            "versions": versions,
        })

    # 单张一组没有对照意义：只保留 2 张以上的组，单张单独列出文件名
    multi = [g for g in payload if g["count"] >= 2]
    single = [g["versions"][0]["filename"] for g in payload if g["count"] == 1]

    return {
        "success": True,
        "data": {
            "groups": multi,
            "single_files": single,
            "unreadable": unreadable,
            "criteria": {
                "phash_max_dist": PHASH_MAX_DIST,
                "diff_max_rate": DIFF_MAX_RATE,
                "note": "自动判定，仅供参考：尺寸相同 + pHash ≤ 20（粗筛）+ 像素差异 ≤ 2%",
            },
        },
    }


def case_dir_for(case_id: str, upload_dir=None) -> Path:
    """按 case_id 解析案例目录（与 storage 的目录规则一致）。"""
    from . import storage

    upload_dir = Path(upload_dir) if upload_dir is not None else storage.DEFAULT_UPLOAD_DIR
    return upload_dir / storage.sanitize_case_id(case_id)
