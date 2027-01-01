# Java 接入包发布说明（R03）

- 发布坐标：`hh:hh-platform-sdk:1.0.0`（`foundation/java/platform-sdk`）。
- 消费方仅依赖发布包即可完成受限查询与重复文件确认，不需要引用平台内部模块。
- BFF 接入通过 SDK 内置 `PlatformClient.startLogin` / `handleCallback` / `refresh` / `logout` 完成 PKCE S256、CSRF、防重复刷新与注销，不在业务应用复制平台登录代码。
- 机密配置（`ServerSecrets` / `client_secret`）只应由服务端环境提供；公开配置 `PublicConfig` 不得包含机密。
- 干净临时消费项目示例与验证方式见 `engineering/fixtures/java-consumer/README.md`。
