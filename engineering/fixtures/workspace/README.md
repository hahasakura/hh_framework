# F07 工作区夹具

- 有效工作区由 `engineering/checks/F07/check.py` 在临时目录复制 F06 正例清单后生成，包含显式 inputs、可写目录与旧锁/手写冲突场景。
- `workspace-invalid.yaml` 引用 `invalid-module.json`（未知清单版本）作为非法模块夹具；组合命令必须拒绝且不写任何文件。
- 夹具只包含脱敏合成内容，不含真实密钥、集群地址或业务数据。
