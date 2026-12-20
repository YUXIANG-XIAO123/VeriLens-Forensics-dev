"""运行状态 / 自检路由（2026-12-20）。

路由：
    GET /api/status   运行状态：版本、检测时间、内核就绪清单（含 note / scope_note）、
                      运行环境检查（目录、权重、PyTorch/CUDA、结果缓存）

只读；每次实时探测。统一返回结构：{"success": true, "data": {...}}。
"""
from __future__ import annotations

from flask import Blueprint, jsonify

from ..services import selfcheck

status_bp = Blueprint("status", __name__)


@status_bp.get("/api/status")
def api_status():
    return jsonify({"success": True, "data": selfcheck.build_status()}), 200
