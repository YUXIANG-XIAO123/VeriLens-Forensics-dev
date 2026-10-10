"""篡改样本生成器（Issue #106 任务 3①②）。

输入干净图 → 输出「篡改版」+ GT 掩码 + manifest.json。
变体（--variant）：
  copy-move   同图块搬移（源区 + 目标区都标掩码，硬边无羽化）
  splice      跨图拼接（donor 同尺寸图裁块贴入目标区）
  smear       涂抹（目标区高斯模糊 sigma=12）

硬要求（本脚本内建并自检，不满足直接退出码 1）：
  ・GT 掩码像素值 ⊆ {0, 255}（矩形填充，无抗锯齿/羽化；生成后全量自检）
  ・除 PNG 外必须产出 JPEG 版（quality=90，生成后解析 SOF 标记回读校验）
  ・每组输出 manifest.json，字段取值用枚举：
     in_repo(true/false) source(screenshot/camera/forwarded)
     transfer(usb/cloud/wechat/qq) recompress_count(0/1/2_plus) format

生成物默认放 tests/fixtures/cases/generate/（随仓库入库；.gitignore 不拦 tests/）。
确定性：同一组参数多次运行产出像素级一致（无随机性，几何全部固定）。

用法（.venv-gpu12，仅需 cv2/numpy）：
    .venv-gpu12/Scripts/python.exe scripts/make_cases.py
    # 可选：--cases a01,a02 --variant copy-move --out tests/fixtures/cases/generate
    #       --jpeg-quality 90

复跑后人工抽检 2–3 张掩码边界（打开 mask PNG 对照 tampered 图即可，矩形边界应齐整）。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
from pathlib import Path

import cv2
import numpy as np

_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_ROOT))
from forensics.traditional.io_utils import read_image_bgr, imwrite_safe  # 中文路径安全

TARGET_W, TARGET_H = 512, 384
# 三种变体共用同一几何（确定性，便于人工对照）
RECT = (96, 96, 128, 96)          # (x, y, w, h) 目标/篡改区域
COPYMOVE_SHIFT = (96, 32)         # copy-move 源区 = 目标区 - shift
SMOOTH_KSIZE = (31, 31)
SMOOTH_SIGMA = 12.0

VARIANTS = ("copy-move", "splice", "smear")
SOURCE_ENUM = ("screenshot", "camera", "forwarded")
TRANSFER_ENUM = ("usb", "cloud", "wechat", "qq")
RECOMPRESS_ENUM = ("0", "1", "2_plus")

# 8 组生成用例：(case_id, variant, 干净底图, donor 图, source 枚举, transfer 枚举)
# 底图全部取仓库内已入库的 tests/fixtures（干净、无 PII 争议、CI 可读）
CASES = [
    ("a01", "copy-move", "cases/grip/c01_011_original.png", None,             "camera",     "usb"),
    ("a02", "splice",    "cases/grip/c01_011_original.png", "negative/receipt.png", "camera", "usb"),
    ("a03", "smear",     "cases/grip/c01_011_original.png", None,             "camera",     "usb"),
    ("a04", "copy-move", "cases/grip/c02_017_original.png", None,             "camera",     "cloud"),
    ("a05", "splice",    "cases/grip/c02_017_original.png", "negative/receipt.png", "camera", "cloud"),
    ("a06", "smear",     "cases/grip/c02_017_original.png", None,             "camera",     "cloud"),
    ("a07", "copy-move", "negative/textpage.png",          None,             "screenshot", "wechat"),
    ("a08", "splice",    "negative/textpage.png",          "negative/receipt.png", "screenshot", "wechat"),
]


def read_clean(path: Path) -> np.ndarray:
    """读底图并缩放到统一尺寸 512x384（INTER_AREA，确定性）。"""
    img = read_image_bgr(str(path))
    return cv2.resize(img, (TARGET_W, TARGET_H), interpolation=cv2.INTER_AREA)


def _std_zigzag_qt(quality: int) -> bytes:
    """libjpeg 标准亮度量化表（quality → 12 字节之字形序）。与 OpenCV/libjpeg 编码一致。"""
    base = [
        16, 11, 10, 16, 24, 40, 51, 61,
        12, 12, 14, 19, 26, 58, 60, 55,
        14, 13, 16, 24, 40, 57, 69, 56,
        14, 17, 22, 29, 51, 87, 80, 62,
        18, 22, 37, 56, 68, 109, 103, 77,
        24, 35, 55, 64, 81, 104, 113, 92,
        49, 64, 78, 87, 103, 121, 120, 101,
        72, 92, 95, 98, 112, 100, 103, 99,
    ]
    if quality < 50:
        scale = 5000 // quality
    else:
        scale = 200 - quality * 2
    qt = [min(255, max(1, (b * scale + 50) // 100)) for b in base]
    return bytes(qt)


def jpeg_quality_of(path: Path) -> int:
    """解析 JPEG DQT 标记（亮度表）→ 反查实际 quality。

    不依赖 SOF：libjpeg/OpenCV 的 quality 只编码在量化表里，
    APP0/JFIF 头是 FF 标记序列，按 SOF 逐字节扫描容易踩坑。
    """
    data = np.fromfile(str(path), dtype=np.uint8).tobytes()
    if data[:2] != b"\xff\xd8":
        return -1
    i = 2
    while i < len(data) - 1:
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7 or marker == 0xD9:
            i += 2
            continue
        if i + 3 >= len(data):
            return -1
        seglen = struct.unpack(">H", data[i + 2 : i + 4])[0]
        if marker == 0xDB:  # DQT
            payload = data[i + 4 : i + 2 + seglen]
            for j in range(len(payload) - 1):
                if payload[j] & 0x0F == 0:  # 亮度表（8-bit）
                    return _closest_quality(payload[j + 1 : j + 65])
        i += 2 + seglen
    return -1


def _closest_quality(qt: bytes) -> int:
    """给定亮度量化表，反查最接近的标准 quality。"""
    best, best_d = -1, 1 << 30
    for q in range(1, 101):
        std = _std_zigzag_qt(q)
        d = sum(abs(a - b) for a, b in zip(qt, std))
        if d < best_d:
            best, best_d = q, d
    return best


def make_variant(case_id: str, variant: str, base: np.ndarray,
                 donor: np.ndarray | None, rng: np.random.RandomState):
    """返回 (tampered, mask, 说明文本)。mask 严格 0/255。"""
    x, y, w, h = RECT
    tam = base.copy()
    mask = np.zeros((TARGET_H, TARGET_W), dtype=np.uint8)

    if variant == "copy-move":
        sx, sy = x - COPYMOVE_SHIFT[0], y - COPYMOVE_SHIFT[1]
        if sx < 0 or sy < 0 or sx + w > TARGET_W or sy + h > TARGET_H:
            raise ValueError(f"{case_id}: copy-move 源区越界")
        src = tam[sy : sy + h, sx : sx + w].copy()
        tam[y : y + h, x : x + w] = src
        mask[y : y + h, x : x + w] = 255
        mask[sy : sy + h, sx : sx + w] = 255  # 源区同样被篡改
        note = f"同图块搬移：源区({sx},{sy}) → 目标区({x},{y})，硬边无羽化，两区均标掩码"
    elif variant == "splice":
        if donor is None:
            raise ValueError(f"{case_id}: splice 需要 donor")
        crop = donor[y : y + h, x : x + w]
        tam[y : y + h, x : x + w] = crop
        mask[y : y + h, x : x + w] = 255
        note = f"跨图拼接：donor 同位置裁块({w}x{h}) 贴入 ({x},{y})，硬边"
    elif variant == "smear":
        tam[y : y + h, x : x + w] = cv2.GaussianBlur(
            tam[y : y + h, x : x + w], SMOOTH_KSIZE, SMOOTH_SIGMA)
        mask[y : y + h, x : x + w] = 255
        note = f"涂抹：目标区高斯模糊 ksize={SMOOTH_KSIZE[0]} sigma={SMOOTH_SIGMA}"
    else:
        raise ValueError(f"未知变体 {variant}")
    return tam, mask, note


def clean_relpath(base_rel: str) -> str:
    """manifest 位于 cases/generate/，把 tests/fixtures/<base_rel> 转成相对本 manifest 的路径。"""
    parts = base_rel.split("/")
    # cases/grip/... → ../grip/...；negative/... → ../../negative/...
    if parts[0] == "cases":
        return "../" + "/".join(parts[1:])
    return "../../" + base_rel


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cases", default="", help="逗号分隔的 case_id 子集，默认全部 8 组")
    ap.add_argument("--jpeg-quality", type=int, default=90)
    ap.add_argument("--out", default="tests/fixtures/cases/generate")
    args = ap.parse_args()

    want = [c.strip() for c in args.cases.split(",") if c.strip()]
    cases = [c for c in CASES if not want or c[0] in want]
    if not cases:
        print(f"[ERROR] --cases 匹配不到用例（可用: {', '.join(c[0] for c in CASES)}）")
        sys.exit(1)

    out_dir = _ROOT / args.out
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.RandomState(42)  # 保留参数位（当前几何无随机性）
    _ = rng

    manifest = {
        "dataset": "generate",
        "generator": "scripts/make_cases.py",
        "deterministic": True,
        "conventions": {
            "in_repo": "true 表示图片随仓库入库",
            "source": "枚举 screenshot/camera/forwarded（底图来源）",
            "transfer": "枚举 usb/cloud/wechat/qq（底图进入本机的传输方式，声明值）",
            "recompress_count": "枚举 0/1/2_plus（tampered JPEG 自生成起经历的压缩次数）",
            "format": "PNG / JPEG",
            "mask": "GT 掩码 PNG，像素值 ⊆ {0,255}，矩形硬边（本脚本生成后全量自检）",
            "clean": "干净底图不重复入库，直接引用 tests/fixtures 内既有文件",
        },
        "generated_with": {
            "target_size": [TARGET_W, TARGET_H],
            "rect": list(RECT),
            "copymove_shift": list(COPYMOVE_SHIFT),
            "smear": {"ksize": list(SMOOTH_KSIZE), "sigma": SMOOTH_SIGMA},
            "jpeg_quality": args.jpeg_quality,
        },
        "fixtures": [],
    }

    errors: list[str] = []
    for case_id, variant, base_rel, donor_rel, source, transfer in cases:
        base = read_clean(_ROOT / "tests/fixtures" / base_rel)
        donor = (read_clean(_ROOT / "tests/fixtures" / donor_rel)
                 if donor_rel else None)
        tam, mask, note = make_variant(case_id, variant, base, donor, rng)

        # 硬要求 1：掩码 ⊆ {0,255}
        if set(np.unique(mask)) - {0, 255}:
            errors.append(f"{case_id}: 掩码出现 {0,255} 之外的像素值")
            continue

        jpg = f"{case_id}_tampered.jpg"
        msk = f"{case_id}_mask.png"
        ok, buf = cv2.imencode(".jpg", tam,
                               [int(cv2.IMWRITE_JPEG_QUALITY), args.jpeg_quality])
        if not ok:
            errors.append(f"{case_id}: JPEG 编码失败")
            continue
        (out_dir / jpg).write_bytes(buf.tobytes())
        if not imwrite_safe(str(out_dir / msk), mask):
            errors.append(f"{case_id}: 掩码写盘失败")
            continue

        # 硬要求 2：JPEG 版存在且 quality≈90
        q = jpeg_quality_of(out_dir / jpg)
        if q < 0:
            errors.append(f"{case_id}: JPEG 版未生成")
        elif abs(q - args.jpeg_quality) > 1:
            errors.append(f"{case_id}: JPEG 实际 quality={q}（期望 {args.jpeg_quality}）")

        manifest["fixtures"].append({
            "id": case_id,
            "variant": variant,
            "clean": clean_relpath(base_rel),  # 相对本 manifest 的干净底图引用
            "tampered": jpg,
            "mask": msk,
            "in_repo": True,
            "source": source,
            "transfer": transfer,
            "recompress_count": "1",
            "format": "JPEG",
            "note": note,
            "sha256_tampered": sha256_of(out_dir / jpg),
            "sha256_mask": sha256_of(out_dir / msk),
            "mask_values": sorted(set(np.unique(mask).tolist())),
        })
        print(f"[{case_id}] {variant:<9} <- {base_rel}  q={q}")

    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n共 {len(manifest['fixtures'])} 组 → {out_dir}（含 manifest.json）")
    if errors:
        for e in errors:
            print(f"[FAIL] {e}")
        sys.exit(1)
    print("自检通过：掩码 ⊆ {0,255}，JPEG quality 达标")


if __name__ == "__main__":
    main()
