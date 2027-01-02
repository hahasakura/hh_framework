"""R06 样例扩展的公开 API 入口声明（仅测试模块夹具，不依赖底座内部实现）。

清单同步会读取本文件声明的接口标识，写入外层样例应用的 OpenAPI 契约。
"""
from __future__ import annotations

# 公开接口声明：接口标识必须与 module.json 中的 interfaces 一致。
SAMPLE_INTERFACES = (
    {"interfaceId": "http.sample.read", "method": "GET", "path": "/v1/extension/sample"},
    {"interfaceId": "http.sample.submit", "method": "POST", "path": "/v1/extension/sample/submit"},
)


def describe() -> dict:
    """返回只读能力信息，供样例动作与测试共用。"""
    return {"moduleId": "hh.extension.sample", "actions": ["sample.action.read", "sample.action.submit"]}
