"""SHA256 精确结果缓存（R12 精确缓存兜底，Issue #24）。

以输入图片的 SHA256 为 key，把分析结果 dict 缓存到磁盘 JSON。
命中时返回缓存结果并标注 source="cached"，避免重复推理；改图（内容变化）自动失效。

缓存目录默认 `outputs/cache/`（已在 .gitignore 的 `outputs/` 下，不入库）。
"""
from __future__ import annotations

import hashlib
import json
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

_PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CACHE_DIR = _PROJECT_ROOT / "outputs" / "cache"

# 结果来源（Issue #24 / 契约 §13：live / cached / fallback）
SOURCE_LIVE = "live"
SOURCE_CACHED = "cached"
SOURCE_FALLBACK = "fallback"

_CHUNK = 65536


def sha256_of_file(path: str) -> str:
    """计算文件内容的 SHA256（分块读取，避免大文件一次性占内存）。"""
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(_CHUNK), b""):
            h.update(chunk)
    return h.hexdigest()


def _cache_path(key: str, cache_dir: str | Path | None = None) -> Path:
    d = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
    return d / f"{key}.json"


def get(key: str, cache_dir: str | Path | None = None) -> dict | None:
    """命中返回缓存结果 dict；未命中或文件损坏返回 None（防脏读）。"""
    p = _cache_path(key, cache_dir)
    if not p.is_file():
        return None
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def put(key: str, result: dict, cache_dir: str | Path | None = None) -> bool:
    """写入缓存，返回是否成功。

    缓存是兜底优化，写入失败**不影响主流程**，但不允许静默：
    失败时记录 `warning` 日志并返回 `False`，由调用方决定是否透出。
    这样排查者不会误以为缓存已可靠落盘（项目规范：禁止静默失败）。
    """
    p = _cache_path(key, cache_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")
        return True
    except Exception as exc:
        logger.warning("结果缓存写入失败（不影响本次分析结果）：%s | key=%s | path=%s", exc, key, p)
        return False


def clear(cache_dir: str | Path | None = None) -> None:
    """清空缓存目录（测试 / 显式失效）。"""
    d = Path(cache_dir) if cache_dir else DEFAULT_CACHE_DIR
    if d.is_dir():
        for p in d.glob("*.json"):
            p.unlink(missing_ok=True)
