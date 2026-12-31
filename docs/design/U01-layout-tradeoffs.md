# U01 两类布局样板与三视口取舍记录

> 状态：候选样板与候选截图，尚未经独立确认，不得冒充已确认的正式视觉基准。

## 交付范围
- 实现入口：`foundation/web/design/src/HHBrandFrame.tsx`，样式 `HHBrandFrame.css`，纯布局模型 `layoutModel.ts`，测试 `tests/layoutModel.test.ts`。
- 两类布局：
  1. 工作台布局：`ProLayout` + `PageContainer`，侧边导航在 1024px 以上展开，390px 宽收起为抽屉；品牌切换仅替换资产与配色，字段顺序 `orgName → role → reason` 保持一致。
  2. 托管布局：品牌头部 + 可信认证端槽位（`data-auth-form-origin="trusted"`），凭据表单始终由可信认证端渲染，本地组件不渲染密码输入。

## 三视口取舍
| 视口 | 断点 | 导航 | 内容留白 | 长组织名与操作 |
| --- | --- | --- | --- | --- |
| 1440×900 | wide（≥1440） | 侧栏展开 | `clamp(16px, 2vw, 24px)` | 单行优先、过宽自动换行，操作区固定不压缩 |
| 1280×720 | medium（1024–1439） | 侧栏展开 | 同上（随视口伸缩） | 同上 |
| 390×844 | narrow（<1024） | 抽屉/收起 | 12px | 组织名整行换行（`overflow-wrap:anywhere`），操作按钮整行等分且最小高度 40px，避免遮挡保存/返回 |

## 状态与安全规则
- 状态：空列表、无权账号、200 字长错误、保存中/拒绝/成功、旧请求迟到丢弃、品牌切换前后字段顺序一致。
- 写入：保存中双击不发起第二次请求；服务端拒绝清除敏感值并保留错误现场；迟到旧请求响应不覆盖新状态。
- 无障碍：键盘 `Tab` 可达，`:focus-visible` 显示品牌色描边；错误使用 `role="alert"` 与 `aria-live="assertive"`。
- 样式：统一 CSS 变量与 `clamp()`，无固定宽度导致页面横向溢出；`min-width:0`、`overflow-x:hidden` 兜底。

## 候选截图（非确认基线）
- `screenshots/candidate-1440x900.svg`：1440×900 工作台候选样板。
- `screenshots/candidate-1280x720.svg`：1280×720 工作台候选样板。
- `screenshots/candidate-390x844.svg`：390×844 窄屏候选样板（长组织名换行、操作整行可见）。
- 以上均为结构示意候选图，仅用于评审取舍；确认与签收由独立验证方完成。
