# V05 只读版本管理页（release/web）

## 交付内容

- `HHVersionCompare.tsx`：PAGE-023 接入清单、PAGE-024 版本详情、PAGE-025 升级跟踪与 CMP-014 三方核对组件；使用 React 19 + Ant Design Pro v6，复用 `foundation/web` 的 HHList、HHDetail、HHHistory、HHStatus 模板。
- `app.tsx` / `version.css`：只读页面入口与响应式样式（1440×900、1280×720、390×844）。
- `build.mjs`：独立构建脚本，不依赖平台管理端或 Umi 管理端源码，使用工作区依赖打包静态资源。
- `screenshots/V05/`：三视口真实 Chromium 截图（由真实浏览器检查器生成）。

## 行为与限制

- 仅消费公开只读 DTO：API-076 `GET /v1/versions`、API-077 `GET /v1/versions/detail`、API-078 `GET /v1/versions/upgrades`。
- 只读接口独立鉴权；URL 只保存 `app_id`、`env`、`owner_id`、`capability`、`status`、`overdue` 等非敏感筛选，查询上下文仅驻留内存，不进入 URL。
- 无权限/跨范围时清空正文，仅展示拒绝状态与请求编号；缺失声明和缺失回执显式标待核实，混合批次不关单，缺回执不绘制成功状态。
- 页面和只读身份均无发布、审批、修改策略、豁免或回滚入口；所有查询只发同源 GET。
- 本地夹具为脱敏合成样本（A/test、A/prod、B/test），未接入真实 K8s/版本后端，未写正式视觉基准。
