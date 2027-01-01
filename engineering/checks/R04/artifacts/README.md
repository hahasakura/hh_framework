# R04 验收证据说明

- `acceptance-report.json`：真实 Chromium 三视口工作台与 Node SDK 契约测试的脱敏验收记录。
- `dependency-tree.json`：发布包与 A/B/干净应用的依赖树摘要（每入口仅一份 React 19.3.1 运行时、无平台后台内部导入）。
- `screenshots/manifest.json`：三视口 24 张截图的尺寸、路径、SHA-256 与 base64 文本副本摘要。
- `screenshots/**/*.png.b64`：真实 Chromium 截图的 base64 文本副本，用于纯文本传输通道同步；校验器解码后按 PNG 校验尺寸与 SHA-256。工作台运行时仍生成原始 PNG。
