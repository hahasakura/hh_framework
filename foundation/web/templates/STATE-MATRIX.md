# U05 列表与详情模板状态矩阵

合成样本：长部门名、空集合、无权账号、200 字错误、双击与迟到响应。三视口（1440×900、1280×720、390×844）要求键盘可达、长文换行、无页面横向溢出；截图均为候选页面状态截图（合成样本，非视觉基准，待独立评审），本卡只做本地复核，不自行签收。

## 共享 schema 规则（`foundation/web/schema/templateSchema.ts`）

- 字段类型仅允许 `text / textarea / select / readonly`；错误字段类型在 `validateTemplateFields` 阶段返回 `INVALID_FIELD_TYPE` 并拒绝渲染。
- 带 `component` 的扩展字段必须命中 `componentRegistry` 中已注册 React 组件，未注册返回 `UNREGISTERED_COMPONENT`，不执行配置脚本、不使用 `eval` / `new Function` / `dangerouslySetInnerHTML`。
- 操作标识必须匹配 `^[a-z][a-z0-9-]{0,31}$` 且在 `allowedActionIds`（默认 `view/create/edit/enable/disable/export`）内；非法或重复标识进入拒绝列表，不渲染按钮也不触发回调。
- 同一份 `TemplateField[]` 传给 `HHList` 与 `HHDetail`；`HHList` 查询栏与 `HHDetail` 编辑模式均通过 `toFormFields` 交给 U04 `HHForm`。
- 切换查询条件时 `queryWithFilters` 强制 `page=1`；`buildQuerySearch` / `readQueryFromSearch` 只序列化非敏感筛选，`sensitive` 字段与 token/password/secret/credential 名称不进入 URL。
- 请求序号守卫 `createRequestGuard` 丢弃迟到响应；写操作回调返回 Promise 或同步回调都设置忙碌锁防同帧双击。

## HHList（CMP-006 · 工具栏 48、表行 45、基于 ProTable）

| 状态 | 触发 | 展示与行为 | 可恢复路径 |
| --- | --- | --- | --- |
| loading | loading=true 且无行 | `HHStatus` 加载态，aria-busy=true | 等待结果 |
| ready | 有数据 | ProTable 展示列与分页；行操作仅显示白名单动作 | 翻页/查询 |
| empty | 无行且非加载/错误/无权 | `HHStatus` 空态“暂无数据”（可自定义），保留查询栏便于清空条件 | 重置筛选 |
| unauthorized | unauthorized=true | 仅显示“无权访问，已隐藏正文内容。”，不渲染查询栏、行数据与操作 | 重新授权 |
| error | error 非空 | `HHStatus` 错误态显示 200 字内文案与请求编号，可重试；不伪装为空集合 | onRetry |
| rejected-action | 传入未登记或非法操作 id | 拒绝该操作并显示拒绝数量，不渲染对应按钮 | 修正操作配置 |

## HHDetail（CMP-007 · 抽屉宽 560、内边距 20、基于 ProDescriptions）

| 状态 | 触发 | 展示与行为 |
| --- | --- | --- |
| readOnly | 默认 | 同一 schema 生成只读描述项；空值显示“—”，长文换行 |
| edit | readOnly=false 且提供 onSave | 复用 U04 HHForm 与同一 schema，保存/取消沿用校验、防连点与敏感字段清理 |
| unauthorized-field | unauthorizedFields 命中 | 该字段完全不进入 DOM 与 ProDescriptions |
| unregistered-component | 扩展组件未注册 | 配置被拒绝并显示“模板配置被拒绝”，不渲染半配置详情 |
| closed | 点击关闭或 Escape | 归还打开前焦点并调用 onClose |
| empty | item 为空 | 显示“未选择记录” |

## HHTreePane（CMP-009 · 栏宽 288、行高 36）

| 状态 | 触发 | 展示与行为 |
| --- | --- | --- |
| default | 初始 | 根节点折叠，选中 active 节点 |
| expanded/collapsed | ArrowRight / ArrowLeft 或双击 | 展开/收起子节点，焦点保持可见 |
| keyboard | ArrowUp/ArrowDown/Home/End/Enter/Space | 移动焦点或选择节点；Space/Enter 调用 onPick(id) |
| searching | 输入关键字 | 过滤命中节点并保留祖先路径，展开命中层级 |
| switch | 选择不同节点 | `switchTreeSelection` 清空旧详情并置 loading，再调用 onPick(id) |
| no-match | 搜索无结果 | 显示“未找到匹配节点” |

## HHHistory（CMP-012 · 节点 12、行距 20、只读）

| 状态 | 触发 | 展示与行为 |
| --- | --- | --- |
| sorted | 输入乱序 events | 按服务端 seq 升序，reverse=true 时降序；不修改入参 |
| empty | events 为空 | 显示“暂无历史记录” |
| inspect | 点击查看 | 只调用 onInspect(id)，不提供编辑/删除按钮 |
| long-label | 超长文案 | 200 字内裁剪并换行，不横向溢出 |

## 视口与证据

- 1440×900、1280×720、390×844 候选页面状态截图见 `screenshots/`，由 `generate_screenshots.py` 生成并以“候选页面状态截图（合成样本，非视觉基准，待独立评审）”标注。
- 两个示例仅使用模板内置样式，无需业务 CSS；示例字段来自共享 schema。
- 键盘、长文、空态、拒绝均由 `engineering/checks/U05/check.py` 的真实 vitest 交互用例与静态检查覆盖。
- 本卡不领取、不签收、不改 `progress.json`；正式签收链与独立评审仍受治理阻塞（见 Issue #51/#52）。
