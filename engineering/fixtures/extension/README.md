# R06 样例扩展夹具

本目录是 TASK-R06 的测试模块夹具，用于验证“新增通用能力”的接入工作流，不包含任何业务聚合或行业实体。

- `module.json`：版本化模块清单，声明资源树（MENU→PAGE→FEATURE）、接口分类、动作绑定与审计、迁移校验和、测试与制品来源。
- `contract/`、`src/`、`ui/`、`migrations/`、`tests/`：样例动作的契约、公开入口、页面与字段描述、样式基线、已落库迁移与夹具测试。
- `sample-app/`：外层样例应用的基线状态（导航、清单、契约、授权、字段、审计、入口、迁移账本、测试清单），清单同步在其独立副本上执行。

验收脚本位于 `engineering/acceptance/extension/extension.py`，检查器位于 `engineering/checks/R06/check.py`。
