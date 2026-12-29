# 当前系统主题颜色与样式提取

- 提取对象：`docs/ui/hh-iam-react-prototype`（React 19 + Ant Design 6 + Umi Max 4 交互原型）
- 提取日期：2026-12-29
- 依据文件：`src/theme.ts`、`src/theme-mode.tsx`、`src/styles.css`、`src/design/theme.ts`、`src/styles/*.css`、`src/design/design.css`
- 同目录产物：`tokens.json`（机器可读）、`theme.css`（可直接引用的 CSS 变量）

## 1. 色彩体系（浅色 / 深色）

| 语义 | 变量 | 浅色 | 深色 |
| --- | --- | --- | --- |
| 主色 | `--brand` | `#245BE7` | `#6C91FF` |
| 链接 | `--link` | `#245BE7` | `#8FB0FF` |
| 链接悬浮 | `--hover-link` | `#5B84ED` | `#B3C8FF` |
| 主文字 | `--ink` | `#141C30` | `rgba(255,255,255,.88)` |
| 次文字 | `--secondary` | `#475168` | `rgba(255,255,255,.65)` |
| 弱文字 | `--muted` | `#596277` | `rgba(255,255,255,.45)` |
| 禁用/占位 | `--subtle` | `#8993A5` | `rgba(255,255,255,.3)` |
| 画布 | `--canvas` | `#F5F7FB` | `#0B1020` |
| 容器 | `--surface` | `#FFFFFF` | `#141A2A` |
| 填充 | `--fill` | `#F7F9FD` | `#1A2236` |
| 悬浮底 | `--hover` | `#F5F8FC` | `rgba(255,255,255,.06)` |
| 选中底 | `--selected` | `#EAF0FF` | `#1E2D55` |
| 强调底 | `--highlight` | `#EAF0FF` | `#1B2A55` |
| 分隔线 | `--line` / `--divider` | `#E9EBF0` | `#2A3247` / `rgba(255,255,255,.09)` |
| 控件描边 | `--outline` | `#CBCEDA` | `#3B4660` |
| 成功 | `--success` | `#047857` | `#34D399` |
| 危险 | `--danger` | `#BF2037` | `#FF6B7A` |
| 警告 | `--warning` | `#B45309` | `#FBBF24` |
| 品牌底文字 | `--on-brand` | `#FFFFFF` | `#FFFFFF`（V3 提案改 `#0B1020`） |
| 毛玻璃 | `--glass` | `rgba(255,255,255,.72)` | `rgba(20,26,42,.74)` |

补充色：轨道 `--brand-track #DBE4FF`、`--brand-track-strong #C7D6FF`（深色未覆盖，V3 提案为 `#23335F / #2C4078`）。

Ant Design 映射：`colorPrimary/colorInfo→primary`，`colorPrimaryBg→highlight`，`colorBgLayout→canvas`，`colorBgContainer→surface`，`colorBorder→outline`，`colorBorderSecondary/colorSplit→line`，`colorText→ink`，`colorTextSecondary→secondary`，`colorTextTertiary/Placeholder→muted`，`colorTextDisabled→disabled`，`colorSuccess→success`，`colorError→danger`。

## 2. 字体与字阶

- 正文：`AlibabaSans, sans-serif`（`src/fonts` 内 Regular 400、Bold 500–700 两个 woff2，中文由系统字体补全）
- 等宽：`SFMono-Regular, Consolas, 'Liberation Mono', Menlo, Courier, monospace`
- 可选字体：Alibaba Sans / 微软雅黑 / 系统字体 / 宋体
- 基准字号 14px，可选 13 / 14 / 16 / 18；行高 22px（1.57142857）；全站通过 `--type-scale = 基准字号/14` 等比缩放
- 实际角色（字号/行高/字重）：页面标题 20/28/600；品牌 18/32/600；登录品牌 28；区块与卡片标题 16/25.14/600；页签 16/24/400；菜单 14/40/400；正文 14/22/400；辅助说明 12/18.86/400（弱文字色）；代码 12/19/400

## 3. 尺寸、间距、圆角、阴影

- 布局：侧栏 256（折叠 64）、顶栏 56、菜单项 40、控件 32、卡片内边距 24、区块间距 12、页签间隔 32
- 页面留白：上下 `clamp(8px, 1.111vw, 24px)`，左右 `clamp(8px, 1.389vw, 32px)`
- 间距阶：4 / 8 / 12 / 16 / 20 / 24
- 圆角：小标签 4、控件/菜单 6、卡片与按钮 8（V3 提案卡片改 12、按钮 8）
- 阴影（浅）：`0 1px 2px rgba(0,0,0,.03), 0 1px 6px -1px rgba(0,0,0,.02), 0 2px 4px rgba(0,0,0,.02)`
- 阴影（深）：`0 1px 2px rgba(0,0,0,.24), 0 1px 6px -1px rgba(0,0,0,.22), 0 2px 4px rgba(0,0,0,.2)`
- 焦点：`2px solid var(--brand)`，偏移 2px
- 断点：运行时 1199 / 767 / 374；设计稿 1200 / 1020 / 760；文档 token 768 / 1200
- 层级：顶栏 30、侧栏 20、背景装饰 -1

## 4. 组件级样式要点

- 顶栏：sticky、高 56、`--glass` 毛玻璃 + `blur(8px)`、底部 1px 分隔线；图标按钮 36×36；用户区高 44、圆角 6
- 侧栏：画布色背景、sticky 于顶栏下、右侧内阴影分隔线；折叠按钮 24×24 圆形浮出
- 菜单：项高 40、圆角 6、选中底 `--selected`、选中文字/图标主色、悬浮底 `--hover`、图标 14（折叠 16）、无右侧激活条
- 卡片：1px 描边或轻阴影、圆角 8、标题 16/600、内边距 24
- 页签：字号 16、间隔 32、选中主色、下划线 2px、字重不加粗
- 表格：表头底 `--fill`、行悬浮底 `--fill`、边框 `--line`、表头圆角 8
- 外壳背景：两处主色低透明径向渐变（`rgba(36,91,231,.055)`）+ 表面到画布的线性渐变 + 左下 30°/150°/90° 主色斜纹网格（`.075`/`.055`）
- 动效：悬浮过渡 0.2s；`prefers-reduced-motion` 下全部过渡与动画归零

## 5. 可配置外观（UI 设置）

- 存储键 `hh.shared.appearance.v1`，支持浅/深色切换、字体、字号、字体颜色、主题色、品牌标志色调（auto/light/dark/mono）
- 预设主题色：设计蓝 `#245BE7`、科技蓝 `#1677FF`、青绿 `#088478`、紫罗兰 `#6751CF`、琥珀橙 `#D46B08`、玫红 `#CF3867`
- 自定义主色派生：强调底 `rgba(accent,.10)`（深色 `.20`）、链接悬浮 `rgba(accent,.75)`；自定义文字色时次文字 `rgba(ink,.75)`、弱文字 `rgba(ink,.62)`

## 6. 品牌标志三套色调（浅色 / 深色 / 单色）

标志与站点图形（`Brand.tsx`、`SiteMark.tsx`、`src/assets/brand/*.svg`）支持四种设置，其中 `auto` 按界面明暗解析为浅色或深色版：

| 色调 | 名称 | 色值 | 使用场景 |
| --- | --- | --- | --- |
| 浅色 `light` | 浅色标准版 | `#1946BD` + `#3478FF` | 浅色背景；标志两段路径分别为深蓝与亮蓝 |
| 深色 `dark` | 深色底版 | `#6C91FF` + `#A7CCFF` | 深色背景；两段路径分别为亮蓝与浅蓝 |
| 单色 `mono` | 单色版 | `currentColor`（两段同色） | 继承文字色：浅色界面 `#141C30`，深色界面 `rgba(255,255,255,.88)` |
| 自动 `auto` | 跟随明暗 | 浅色界面取 light，深色界面取 dark | 默认值 |

- 尺寸：mark 32×32、顶栏 28×28、窄屏 24×24、登录 30×30（原型位 28×28）、横向组合 214×32
- 品牌色只用于标志；按钮、焦点、链接、加载仍使用系统主色（`#245BE7` / `#6C91FF`），不随标志色调切换

## 7. 扩展语义色（图表/状态，未纳入主 token）

- 标签色对（底/字）：蓝 `#EEF4FF/#245BE7`、绿 `#EAF8F2/#0E9F6E`、青 `#E8F7F7/#0D9488`、紫 `#F1EDFF/#7C5CE5`、靛紫 `#F1ECFF/#6D4BD8`、琥珀 `#FFF5DF/#D97706`、橙 `#FFF0E4/#EA6A1F`、靛蓝 `#EDF0FF/#4F46E5`
- 状态点：启用 `#15A56D`、停用 `#9AA3B5`、离线 `#B7BFCD`、待处理 `#F59E0B`、异常 `#E05252`、正常 `#14A38B`、告警 `#D9A514`、排行条 `#5B8FF9`、头像渐变 `linear-gradient(135deg,#FF9A55,#F2663C)`

## 8. 与文档 token 的差异（需注意）

`docs/02-UI设计规范/tokens.json` 为规划候选值，与运行时不一致：

| 项 | 文档 token | 运行时 |
| --- | --- | --- |
| 侧栏 | 218 | 256 |
| 顶栏 | 50 | 56 |
| 控件高 | 36 | 32（顶栏图标按钮/按钮 36） |
| 卡片圆角 | 12 | 8 |
| 控件圆角 | 8 | 6 |

`output/hh-framework-iam-v3/tokens.css` 为 V3 视觉提案，另有差异：描边 `#7E889D/#76819E`、`--hover` 用作主色按下态 `#1B48C4/#8EACFF`、`--subtle` 为 `#F9FAFF/#111827`、深色 `--on-brand #0B1020`、卡片圆角 12、按钮高 36。
