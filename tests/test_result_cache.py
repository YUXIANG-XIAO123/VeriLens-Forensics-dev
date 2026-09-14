"""result_cache 模块单元测试（Issue #24：SHA256 精确缓存兜底）。"""
import json

import pytest

from forensics import result_cache


def test_sha256_of_file_stable(tmp_path):
    p = tmp_path / "a.bin"
    p.write_bytes(b"hello world")
    assert result_cache.sha256_of_file(str(p)) == result_cache.sha256_of_file(str(p))


def test_sha256_differs_by_content(tmp_path):
    a = tmp_path / "a.bin"
    b = tmp_path / "b.bin"
    a.write_bytes(b"hello world")
    b.write_bytes(b"hello worlD")
    assert result_cache.sha256_of_file(str(a)) != result_cache.sha256_of_file(str(b))


def test_get_miss(tmp_path):
    assert result_cache.get("nonexistent", cache_dir=tmp_path) is None


def test_put_get_roundtrip(tmp_path):
    result_cache.put("k1", {"score": 88.5, "status": "ok"}, cache_dir=tmp_path)
    got = result_cache.get("k1", cache_dir=tmp_path)
    assert got == {"score": 88.5, "status": "ok"}


def test_get_corrupted_returns_none(tmp_path):
    # 写入非法 JSON → get 应返回 None（防脏读）
    (tmp_path / "bad.json").write_text("{not valid json", encoding="utf-8")
    assert result_cache.get("bad", cache_dir=tmp_path) is None


def test_clear(tmp_path):
    result_cache.put("k1", {"a": 1}, cache_dir=tmp_path)
    result_cache.put("k2", {"b": 2}, cache_dir=tmp_path)
    result_cache.clear(cache_dir=tmp_path)
    assert result_cache.get("k1", cache_dir=tmp_path) is None
    assert result_cache.get("k2", cache_dir=tmp_path) is None


def test_put_returns_true_on_success(tmp_path):
    """put 成功返回 True（供调用方观测写入状态）。"""
    assert result_cache.put("k1", {"a": 1}, cache_dir=tmp_path) is True
    assert result_cache.get("k1", cache_dir=tmp_path) == {"a": 1}


def test_put_failure_not_silent(tmp_path, caplog):
    """写入失败：返回 False 且记录 warning，不得静默（项目规范：禁止静默失败）。

    构造方式：让缓存目录的父路径是一个**文件**，mkdir 必然失败。
    """
    blocker = tmp_path / "blocker"
    blocker.write_text("i am a file, not a dir", encoding="utf-8")
    bad_dir = blocker / "cache"  # 父路径是文件 → mkdir 抛 NotADirectoryError

    with caplog.at_level("WARNING"):
        ok = result_cache.put("k1", {"a": 1}, cache_dir=bad_dir)

    assert ok is False
    assert any("缓存写入失败" in r.message for r in caplog.records), "must log a warning"
