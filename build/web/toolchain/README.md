# Web 工具链与公开运行配置

- Node.js：22.23.2（要求 `>=22`）
- pnpm：10.34.10（根 `package.json` 固定 `packageManager` 与 `engines.pnpm`）
- 模板来源：Ant Design Pro v6 最小工作区，来源 `ant-design/ant-design-pro` 标签 `v6.0.3`（提交 `adfd44085738ca953573a13322c1ba84aca8b9e3`），仅按公开依赖组装最小应用，不复制演示路由、模拟登录与默认模拟接口。
- 构建入口：`pnpm install --frozen-lockfile`、`pnpm -r typecheck`、`pnpm -r lint`、`pnpm -r test`、`pnpm -r build`。
- 公开运行配置唯一 Schema：`foundation/web/core/schema/runtime-config.schema.json`（版本 `1.0`，摘要见 `toolchain.json`）。
- 运行配置字段：`schemaVersion`、`appId`、`configVersion`、`apiBase`、`loginPath`、`featureFlags`。应用与允许路径来自 `foundation/web/core/src/entry-manifest.ts` 受控入口清单，配置不能自我授权。
- 外置配置由 `RuntimeConfigGate` 在页面与认证挂载前读取 `/runtime-config.json` 并校验；失败只显示可重试错误与请求标识。