"""forensics 算法包：kernels（可插拔定位内核）+ traditional（传统取证线索）。

分层（契约 v1）：
    app/（Flask 编排）→ forensics.kernels（统一内核接口）→ 具体内核实现
    融合决策层 forensics/fusion.py 消费 kernel 输出 + traditional 输出（Issue #6）
"""
