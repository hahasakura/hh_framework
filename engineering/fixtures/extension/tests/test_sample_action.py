"""R06 样例扩展的测试模块夹具测试（纯标准库，供清单 tests 声明引用）。"""
from __future__ import annotations

import importlib.util
from pathlib import Path

HERE = Path(__file__).resolve().parent
ACTION = HERE.parent / "src" / "action.py"


def _load_action():
    spec = importlib.util.spec_from_file_location("r06_sample_action", ACTION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_submit_is_idempotent_by_request_id() -> None:
    """同一 requestId 重放返回相同结果，合成记录数保持三条。"""
    action = _load_action()
    first = action.submit_sample_action({"requestId": "req-1", "note": "synthetic"})
    second = action.submit_sample_action({"requestId": "req-1", "note": "synthetic"})
    assert first == second
    assert len(first["records"]) == 3


def test_missing_request_id_rejected() -> None:
    """缺少 requestId 时拒绝，不产生合成结果。"""
    action = _load_action()
    try:
        action.submit_sample_action({"note": "synthetic"})
    except ValueError:
        return
    raise AssertionError("缺少 requestId 必须拒绝")
