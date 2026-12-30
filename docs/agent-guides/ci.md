# 本地与 CI 同入口检查指南（F09）

## 入口

`python engineering/ci/changed.py --root . --changes <changes.json> --affected-units <unit,...> --executed-checks <check,...>`

- 输入为 `changes[]`（路径、状态、是否已执行）、显式受影响单元和已执行检查。先解析真实改动，再按 `build/units/units.json` 的产物消费关系展开受影响单元。
- 输出为 `G1–G5` 检查清单：G1 接口/OpenAPI 契约，G2 迁移归属，G3 清单/动作/平台引用，G4 写路径/审计，G5 必跑检查与规则覆盖。
- 任何错误按 `{code,path,message}` 定位来源，退出码非零；不隐式发布、不写业务数据。

## 规则来源与保护

- 示例规则位于 `build/ci/approved-rules.json`。生产 CI 必须从任务分支之外的批准版本（受保护引用/独立仓库）加载规则；任务分支修改规则源或放置同名 `approved-rules.json` 时返回 `RULES_FROM_TASK_BRANCH`，规则源缺失返回 `RULES_SOURCE_MISSING`。
- 按实际改动的规则并集执行必跑检查，缺少任一必跑项返回 `REQUIRED_CHECK_SKIPPED`，列出缺失编号。
- 离线检查注册表位于 `engineering/ci/registry.json`，本地和 CI 使用同一组命令。

## 已覆盖的负例

- 平台引用应用私有类、越界写入、缺清单引用、跳过必跑检查。
- 未分类接口、方法错配、孤立按钮、内部路径混入公开契约、漏审计、旧迁移修改。

## 待接入的远程保护设置

以下由治理任务接入，F09 只给出样本与清单，不修改仓库托管平台设置：
1. 要求 `required_status_checks` 来自受保护分支上的 CI 入口，禁止分支内规则覆盖。
2. 强制 `force push` / 分支删除保护，至少一名独立复核人批准。
3. 规则源从保护标签或独立受控仓库读取，记录规则版本与摘要。
4. 将 `engineering/ci/changed.py` 输出摘要作为必需检查上下文；失败时不合并。
5. 受保护环境凭据只注入 CI 运行器，不写入仓库和证据。
