# Web 接入包（@hh/web-platform-sdk）

TASK-R04 交付：把 U06 同源会话 SDK、U06 权限组件、U02 主题令牌与 CMP-004/007/011 公共组件整合为可独立发布的静态包，供客户应用在干净目录中构建两个最小入口。

## 公开能力

- `createPlatformSdk(options)`：消费公开运行配置 `/runtime-config.json` 和同源 BFF，提供登录、会话、入口/上下文、权限、字典、上传、引用、下载、统一错误与显式资源映射。
- `WebPlatformConsumer` / `mountConsumer`：PAGE-026 接入页（标题「接入方 A 与 B」），卡片宽上限 960、操作区高 56、小屏单列换行，复用 CMP-004 `HHLauncher`、CMP-007 `HHDetail`、CMP-011 `HHUpload` 与 `HHStatus`。
- `PLATFORM_API_MAP` / `ACTION_REGISTRY` / `PLATFORM_FIELD_MAP` / `getResourceMap()`：显式资源、动作和页面字段映射；未登记动作默认拒绝。
- 不提供读取令牌、CSRF 或会话机密的公开接口；敏感值只在内存中持有，不写入浏览器存储，也不写入静态产物。
- 不依赖管理端私有路由或页面，禁止在浏览器复制领域聚合或策略。

## 发布包构建

在仓库根使用 `engineering/fixtures/web-consumer/build-sdk.mjs --out <目录>` 生成 `dist/hh-platform-sdk.js` 与 `dist/hh-platform-sdk.css`；React/antd/ProComponents 作为 peer 依赖由消费入口统一解析，保证每个入口只有一份 React 运行时。

## 最小示例与验证

`engineering/fixtures/web-consumer/` 提供 A/B 两个独立入口、各自 BFF 夹具、三视口真实 Chromium 工作台与依赖树输出；`engineering/checks/R04/check.py` 生成并校验 AC01/AC02/AC03 真实用例证据。验证命令：`python engineering/verify.py R04`。
