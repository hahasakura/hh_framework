"""R06 样例扩展的样例动作实现（合成样本，仅用于验证接入工作流）。

动作只操作测试模块内的合成资源，不读写业务聚合，也不引用底座内部包。
"""
from __future__ import annotations

# 合成资源标识：五条合成记录与三角色夹具共用同一组标识。
SYNTHETIC_RECORDS = ("rec-1", "rec-2", "rec-3", "rec-4", "rec-5")


def submit_sample_action(request: dict) -> dict:
    """样例写动作：按 requestId 幂等返回合成结果，不产生真实业务副作用。"""
    if not isinstance(request, dict) or not request.get("requestId"):
        raise ValueError("requestId 必填")
    note = str(request.get("note", ""))
    return {"status": "ACCEPTED", "requestId": request["requestId"], "note": note, "records": list(SYNTHETIC_RECORDS[:3])}
