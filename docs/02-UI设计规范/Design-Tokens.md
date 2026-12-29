# Design-Tokens

候选值可从 [tokens.json](tokens.json) 导入。配色和几何复用原型 src/theme.ts、src/design/theme.ts。层级、断点、动效是本次规划值。由 U02 映射 ConfigProvider 和 CSS variables，业务组件禁止字面量覆盖。

| 变量 | 值 | 类别 |
| --- | --- | --- |
| `--hh-color-primary` | #245BE7 | color |
| `--hh-color-primaryHover` | #3D6FEF | color |
| `--hh-color-primaryActive` | #1B48C4 | color |
| `--hh-color-selected` | #EAF0FF | color |
| `--hh-color-hover` | #F5F8FC | color |
| `--hh-color-canvas` | #F5F7FB | color |
| `--hh-color-panel` | #FFFFFF | color |
| `--hh-color-inset` | #F7F9FD | color |
| `--hh-color-ink` | #141C30 | color |
| `--hh-color-text` | #475168 | color |
| `--hh-color-muted` | #596277 | color |
| `--hh-color-border` | #E9EBF0 | color |
| `--hh-color-outline` | #CBCEDA | color |
| `--hh-color-danger` | #BF2037 | color |
| `--hh-color-success` | #047857 | color |
| `--hh-color-warning` | #B45309 | color |
| `--hh-px-sider` | 218 | px |
| `--hh-px-header` | 50 | px |
| `--hh-px-menu` | 40 | px |
| `--hh-px-control` | 36 | px |
| `--hh-px-row` | 45 | px |
| `--hh-px-page` | 24 | px |
| `--hh-px-panel` | 20 | px |
| `--hh-px-gap` | 16 | px |
| `--hh-px-compact` | 12 | px |
| `--hh-px-space` | 8 | px |
| `--hh-px-tight` | 4 | px |
| `--hh-px-radius` | 12 | px |
| `--hh-px-corner` | 8 | px |
| `--hh-px-tabGap` | 28 | px |
| `--hh-px-title` | 24 | px |
| `--hh-px-brand` | 18 | px |
| `--hh-px-heading` | 16 | px |
| `--hh-px-group` | 15 | px |
| `--hh-px-body` | 14 | px |
| `--hh-px-label` | 13 | px |
| `--hh-px-note` | 12 | px |
| `--hh-z-base` | 0 | z |
| `--hh-z-sticky` | 10 | z |
| `--hh-z-nav` | 100 | z |
| `--hh-z-mask` | 1000 | z |
| `--hh-z-dialog` | 1010 | z |
| `--hh-z-toast` | 1100 | z |
| `--hh-z-hint` | 1200 | z |
| `--hh-ms-hover` | 120 | ms |
| `--hh-ms-drawer` | 200 | ms |
| `--hh-ms-reduce` | 0 | ms |
| `--hh-breakpoint-tablet` | 768 | breakpoint |
| `--hh-breakpoint-wide` | 1200 | breakpoint |


primary→colorPrimary，selected→colorPrimaryBg，canvas→colorBgLayout，panel→colorBgContainer，ink/text/muted→三级文字，outline/border→控件与分隔，success/warning/danger→语义色。hover 与 active 使用 primaryHover/primaryActive。辅助背景 inset，辅助强调 selected。品牌 B 候选主色 #006B68，悬浮 #087E79，按下 #045853，选中底 #E5F6F4。品牌仅替换许可配色、标志、文案。

正文 AlibabaSans（授权与文件可用后），回退 Segoe UI、Microsoft YaHei、sans-serif。标识 Consolas、monospace。标题24/32/600，品牌18/26/600，区块16/24/600，菜单正文14/22/400，标签13/20/500，注释12/18/400，顺序为字号、行高、字重。间距4/8/12/16/20/24/32。小标签圆角4，控件8，卡片12。卡片 1px 描边无阴影，浮层 0 8px 24px rgba(20,28,48,.12)。焦点 2px 主色外环、偏移2。
