# 模板编辑页 UI 设计基准

按[原始截图](../../../字体类型、元素间距、布局参考设计.png)还原桌面视觉。示例用 React 19、Ant Design 6 与 Umi Max 4 实现，保留原图文案方便比较字宽。搜索、筛选、选择字段、切换控件和本地预览可以操作，未接入仿真、保存或账户服务。

## 查看与复用

在 `docs/ui/hh-iam-react-prototype` 下安装依赖（`pnpm install`）后执行 `pnpm dev`，打开 `http://localhost:8000/#/design`（`/design?frame` 沿用原对照模式）。也可 `pnpm build` 后用 `pnpm preview` 预览构建产物。原 Vite 脚本 `build:design` 生成的离线单文件预览（`output/playwright/`）已随 Vite 移除。

- [theme.ts](theme.ts) 输出 `designTheme` 和 `designVars`。将前者传给 `ConfigProvider`，后者传给布局根元素的 `style`，即可共用颜色、字号和尺寸。
- [design.css](design.css) 声明本地字体并设置页面间距、响应式网格和组件细节。[DesignPage.tsx](DesignPage.tsx) 定义导航、标题与页签区，[Workspace.tsx](Workspace.tsx) 提供三栏示例。
- [DesignRoute.tsx](DesignRoute.tsx) 是 Umi 路由 `#/design` 的入口：单独用 `designTheme` 包裹配置与 antd `App` 并加载这套样式；主应用 `#/*` 由 `src/shell/AppShell.tsx` 渲染，避免原型历史样式影响对照。截图只出现在独立对照页，交互页不依赖原图。

## 字体与字阶

参考 [Ant Design 中文官网介绍页](https://ant.design/docs/spec/introduce-cn/) 的页面计算样式与 Chrome 实际使用字体。正文和侧栏先使用 AlibabaSans，再按官网的系统字体顺序回退。顶部导航优先尝试 Avenir。本机 Windows Chrome 中，中文由微软雅黑显示，英文和数字使用 Alibaba Sans。其他操作系统的中文字形和字宽可能不同。

字体文件来自该站点使用的 [AlibabaSans Regular](https://mdn.alipayobjects.com/huamei_iwk9zp/afts/file/A*2zEUQqnPNesAAAAAQtAAAAgAegCCAQ/AlibabaSans-Regular.woff2) 和 [AlibabaSans Bold](https://mdn.alipayobjects.com/huamei_iwk9zp/afts/file/A*E_cxRbMlZqUAAAAAQuAAAAgAegCCAQ/AlibabaSans-Bold.woff2)，放在 `fonts/`。常规体对应 400，粗体对应 500–700。代码字体按[官网字体页](https://ant.design/docs/spec/font-cn/)区分行内标识与代码块，本机分别为 Consolas 和 Lucida Console。示例保留截图的工作台密度。

| 用途 | 字号 / 行高（px） | 字重 |
|---|---|---|
| 页面标题 | 24 / 32 | 700 |
| 品牌 | 18 / 22 | 700 |
| 卡片标题 | 16 / 24 | 600 |
| 一级、二级导航 | 15 / 40、14 / 40 | 600、400，选中 600 |
| 正文、输入框、按钮 | 14 / 22 | 正文 400，按钮 600 |
| 表单标签、字段名 | 14 / 20、13 / 18 | 600、400 |
| 辅助说明、字段标识、代码块 | 12 / 18、13 / 18、12 / 20 | 400 |

## 几何与间距

下表以 1866 × 841 的截图左上角为坐标原点，单位为 CSS px。位置按像素边缘测量并取整。字体、字重和圆角为实现选值。原图右侧和底部不完整，完整视口宽度无法从单张截图确定。对照模式 `/#/design?frame` 使用推算的 1908px 内容画布，在 1866px 宽处裁切。常规页面不裁切操作按钮。

| 区域 | 参考尺寸与位置 |
|---|---|
| 导航与顶栏 | 侧栏可见宽 218，顶栏高 50，标志 30 × 30。子项高 40，相邻间距 4，选中项顶边 y=490 |
| 页面标题 | 左右及顶部留白 24，标题行高 36，按钮间距 8，下一块间距 16 |
| 页签与周期 | 整块从 (242, 126) 开始。双行页签高 58，间隔 28，选中线 2。周期行上下留白 12，开关 44 × 22 |
| 工作区 | 三栏顶边 y=263，左边分别 x=242、674、1317。首栏宽 416，中栏约 627，栏间距 16 |
| 字段列表 | 筛选内边距 12，输入高 36，紧凑分段高 28。双行字段高 45，首行顶边 y=369，嵌套加深 14 |
| 编辑区 | 内边距 20，标签到控件 8，字段组间距 18。选择框顶边 y=577，双列输入框顶边 y=659，分段顶边 y=764 |
| 预览区 | 代码块每行 20，选中行顶边 y=375。缩进 2 个等宽字符 |

菜单图标与文字的水平间距参考 [Ant Design Pro 预览站](https://preview.pro.ant.design/welcome)。一级和二级图标分别为 18px 和 14px，从图标右边缘到文字起点均留 8px。间距由 `Menu.iconMarginInlineEnd` 统一控制。

常用间距为 4、8、12、16、20、24。卡片圆角 12，控件圆角 8。取代表像素近似为主色 `#245BE7`、选中底 `#EAF0FF`、页面底 `#F5F7FB`、卡片底 `#FFFFFF`、分隔线 `#E9EBF0`。

常规页面在 1200px 及以上使用三栏，首栏限于 268–416px，余下两栏按 21:19 分配。低于 1200px 时预览移至编辑区下方，1020px 及以下折叠侧栏，760px 及以下改用单列。这些断点是为其他视口补充的适配规则。
