# Java 消费方夹具（R03）

干净临时项目仅依赖发布包坐标 `hh:hh-platform-sdk:1.0.0`，不引用平台内部模块或源码路径：

```xml
<dependency>
  <groupId>hh</groupId>
  <artifactId>hh-platform-sdk</artifactId>
  <version>1.0.0</version>
</dependency>
```

- 受限查询：`PlatformClient.restrictedQuery`
- 重复文件确认：`PlatformClient.confirmDuplicateFile`
- BFF 登录：`PlatformClient.startLogin` / `handleCallback` / `refresh` / `logout`
- 用户上下文：仅接受服务端验证后的 `UserContext`；不接受客户端传入的 `X-User-Id`、`X-Forwarded-User` 等身份头。
