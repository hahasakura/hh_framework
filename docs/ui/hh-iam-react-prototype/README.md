# HH Framework · V3.1 交互原型

用桌面浏览器直接打开 [dist/index.html](dist/index.html)。保留整个 dist 目录，脚本、样式和字体均使用相对路径。除了主题，样本变更只保存在当前标签页内存中。刷新即可恢复初始状态。请只用合成数据。

## 浏览路线

[规划页面清单](../../02-UI设计规范/页面清单.md)里的路径在原型中加 # 前缀。首页提供运行状态、身份选择、品牌登录与首次激活。右上角头像可随时切换演示身份。应用导航与身份选择分别控制业务入口和演示视角。

| 视角 | 建议操作 |
| --- | --- |
| 租户管理员 · 林晓 | 默认视角。进入角色与授权，选记录维护员，勾选导出记录，预览、填写原因并提交。在审计中心按请求号回查。 |
| 普通成员 · 周宁 | 打开我的权限，比较接入方 A 与 B。切换企业乙，观察成员授权随企业改变。 |
| 平台管理员 · 顾清 | 从失败步骤重试开通企业丙。检查两个应用的回调、允许池和资源目录。平台管理员没有默认业务角色。 |
| 复核成员 · 苏杭 | 林晓先在我的待办中通过第一步，再以苏杭完成第二步。切回周宁查看站内信和业务结果待核实状态。 |
| 普通成员 · Q | 查看接入方 B 的测试动作。用户池 Q 不提供 A 的入口。 |
| 版本核验人 · 许远 | 选择版本清单记录，比较声明、构建、在线批次，查看灰度和阻断原因。 |

## 反例

- 授权时将研发组加入记录维护员。苏杭已有互斥角色，整批不提交。剔除受阻成员后需重新预览。可另外模拟版本过期。
- 编辑应用时重复填写回调，或移除客户端所需的产品允许池。修正前无法确认。模拟读回不一致时，仅原有且仍允许的池可用。
- 平台治理中可模拟最后一位管理员失效。撤权后原企业进入受限恢复，演示不提供自动接替。
- 在站内信中关闭实时提醒，模拟新消息，再刷新补读。关闭提醒不影响待办。
- 文件解除一个引用后重试原引用，再通过剩余引用下载。清理只列出过期且无引用的样本。
- 批量导入提供两列 CSV 示例。试校验错误排除后再提交。可模拟确认前权限变化并核对整批回滚。
- 基础运行页开启 Studio 预览，再点击进入 Studio。三个选做视图不改变项目的选做登记。关闭开关或刷新即可退出预览。

## 本地维护

沿用 React 19、TypeScript、Umi Max 4、antd 6 和 ProComponents 3。使用 Node 22 以上版本和 pnpm。在已有依赖的原型目录运行以下命令。

```powershell
pnpm run dev          # 本地开发
pnpm run typecheck    # 生成 .umi 类型并执行 tsc --noEmit
pnpm run lint         # ESLint（react-hooks + @typescript-eslint）
pnpm run check:routes # 校验懒加载路由、动态 import 目标与各站点 start 可达
pnpm run check        # typecheck + lint + check:routes，一并通过
pnpm run build        # 先校验路由，再构建 dist 并生成各站点 html
pnpm run test:smoke   # 构建后无头浏览器打开 7 个入口做冒烟（可用 CHROME_PATH 指定浏览器）
pnpm run format       # Prettier 格式化 src 与 scripts
```

构建输出到 dist。独立样式样例仍在 #/design。原先 output/playwright 下的单页导出属于较早的演示版本。

### 目录与约定

- `src/shell/views.ts`：所有页面路由的懒加载登记表。`views` 给主入口，`siteViews` 给网关/消息中心站点页，`iamView / siteView / openPlatformView` 为兜底渲染。新增页面时同时登记到 `sites.json` 菜单和 `views.ts`，否则 `check:routes` 会失败。
- `src/pages/<模块>/`：原先的单体大文件（网关、审批、消息、服务、角色、开放目录）已按子页面拆成目录，目录下 `index.ts` 保留原导出名。
- `src/styles/`：样式按模块拆分——`shell-shared.css`（工作台通用）、`console.css`（控制台表格表单）、`security.css`、`approval.css`、`messages.css`、`openplatform.css`、`loading.css`、`roles.css`；全局 token 与外壳样式在 `src/styles.css`。
- 间距与颜色：页面级间距用 `--gap`、`--page-pad-y/x`（值来自 `src/design/theme.ts` 的 `size`，由 `theme-mode.tsx` 在运行时写入，`styles.css` 的 `:root` 只做首屏回退）；组件内边距用 `--space-1..6`（4/8/12/16/20/24px）；颜色统一走 `--brand/--ink/--line/--surface/--warning` 等 CSS 变量，深浅色主题各自定义。
- 数据边界：`src/config/sites.json` 只放 6 个站点的菜单树与 `start`；`navigation.tsx` 由其派生 `pages`，并维护页面准入（`access`）、`menuLinks` 与别名；`mockData.ts` 定义 `State / Workspace` 类型、默认样本与派生函数，是状态种子；`iamSamples.json` 只提供 IAM 目录的静态样例行，被 `mockData.ts` 与 `ApiList.tsx` 读取。
- 公共页与品牌：按 [design-assets/common-pages](design-assets/common-pages/README.md)（hh-iam-common-pages-v2）落地。品牌统一使用 `docs/ui/HH-Framework-IAM.html` 的 HH Framework 资产（`hh-mark / hh-header / hh-header-compact / hh-login / hh-framework`，浅色 / 深色 / 单色三套）：IAM 顶栏为组合标志（< 768px 退化为 24px 主标），切换加载“权限校验”为组合标志，登录位为 30px 主标，favicon / apple-touch-icon 同步为 HH Framework 版本；切换加载（跳转登录 / 登录回调 / 权限校验）与路由占位带 `role="status"`、`aria-live="polite"`、`aria-atomic="true"`；入口异常按“服务未就绪 → 页面不存在 → 访问类型”判定，使用权限受限 / 服务未就绪 / 链接停用三套浅深色插画；侧栏底部状态点区分在线 / 降级 / 异常 / 离线 / 未知并附可读文本；UI 设置提供正常 / 降速 / 静止三档加载动效（`data-motion`）。
- 图标体系：按 [design-assets/platform-icons](design-assets/platform-icons/HH-Platforms.html)（docs/ui/HH-Platform-Icons）与 `docs/ui/HH-Framework-IAM.html` 落地。`src/config/platformIcons.ts` + `src/components/PlatformIcon.tsx` 提供 6 个应用、7 个平台与框架徽记的 32×32 矢量网格（浅 `#1946bd/#3478ff`、深 `#6c91ff/#a7ccff`、单色 `currentColor`）；`SiteMark` 统一取 `apps/*` 站点图标，IAM 顶栏品牌位使用 `BrandLogo`（HH Framework 组合标志 / 主标），与面包屑站点图标分离。`src/config/designIcons.ts` + `src/components/DesignIcon.tsx` 提供 16px 线性菜单与工具栏图标（资产包 26 个 + 同族业务扩展 22 个），一级菜单与能力开放二级菜单统一经 `DesignIcon` 渲染。

本目录仅供交互评审。身份提供方、服务端授权、跨副本撤权、文件存储、实时连接、作业和发布回执均为浏览器样本。详见[演示边界](SYSTEM_BOUNDARIES.md)。不能用于签收真实服务或替代视觉基准。
