# UI 样式与组件约束规则（U09）

本目录保存受保护的 UI 静态规则数据，由 `engineering/governance/ui/rules.ts` 解释执行，CI 接口位于 `engineering/ci/ui/check_ui_constraints.py`。

## 目录分区

| 区域 | 路径 | 规则 |
| --- | --- | --- |
| HH 框架封装 | `foundation/web/**` | 允许白名单内的 `antd`、`@ant-design/pro-components`、`@ant-design/icons` 导入；禁止额外 UI 库 |
| 标准业务页 | `platform/**`、`products/**`、`modules/**`、`applications/**`（沙箱除外） | 只能使用登记白名单基础控件与 HH 模板；禁止硬编码视觉常量、全局样式、绕过模板 |
| 登记扩展区 | `build/web/rules/ui-extensions.json` 中登记的 `path` | 允许白名单控件；禁止额外 UI 库、硬编码视觉常量、全局样式 |
| 演示沙箱 | `applications/sandbox-web/**` | F05 原型验证区，仅检查额外 UI 库与白名单导入，不作为正式视觉基准 |
| 未登记扩展 | `extensions/**` 中未登记路径 | 直接阻断 `UNREGISTERED_UI_ZONE` |

## 阻断码

- `EXTRA_UI_LIBRARY`：引入额外 UI 库。
- `BYPASS_HH_TEMPLATE`：标准页面绕过 HH 模板或公共交互。
- `CONTROL_NOT_ALLOWLISTED`：封装/扩展导入了未列入白名单的控件。
- `HARDCODED_VISUAL_CONSTANT`：硬编码颜色、尺寸或内联样式常量。
- `GLOBAL_STYLE_OVERRIDE`：全局选择器、`!important` 或 `createGlobalStyle` 覆盖。
- `BASELINE_MODIFIED` / `BASELINE_MISSING` / `BASELINE_DIGEST_MISMATCH`：修改、缺失或摘要不一致的受保护基准。

所有违规均报告 `file`、`line`、`column`、`replacement`，便于直接定位和替换。

## 基准维护

`ui-baseline.json` 记录 `ui-policy.json` 的 SHA-256 摘要以及受保护路径。禁止由候选截图或候选规则自动更新基准；策略修改需经独立评审后同步更新摘要。
