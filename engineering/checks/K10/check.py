#!/usr/bin/env python3
"""K10 验收本地 K8s 最小发布：调用真实集群/浏览器 smoke 入口并输出测试结果。"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engineering.acceptance.k8s import smoke  # noqa: E402


if __name__ == "__main__":
    sys.exit(smoke.main())
