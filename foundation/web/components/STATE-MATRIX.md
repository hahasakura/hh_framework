# U04 组件状态矩阵

合成样本：长部门名、空集合、无权账号、200 字错误与双击。三视口（1440×900、1280×720、390×844）均要求无横向溢出、键盘可达；本矩阵为本地复核证据，待独立评审，不自行签收。

## HHForm（CMP-005 · 控件高 36、标签 14、行距 18）

| 状态 | 触发 | 展示与行为 | 可恢复路径 |
| --- | --- | --- | --- |
| idle | 初始/编辑 | 草稿受控；只读字段仅展示源值 | 继续编辑 |
| invalid | 提交校验失败 | 逐字段错误 + 首个无效字段自动聚焦 | 修正字段后重新提交 |
| submitting | 校验通过提交 | 同步忙碌锁，按钮禁用并显示“提交中…”，双击只产生一次意图 | 等待结果 |
| rejected | onSubmit 拒绝 | 显示 200 字内错误（含请求号），保留合法输入；忙锁释放 | 修改后重试 |
| unauthorized | authorized=false 或拒绝码 FORBIDDEN/UNAUTHORIZED/SESSION_EXPIRED | 控件禁用、不触发请求；清空 sensitive 字段，正文不展示旧敏感值 | 重新授权后重填敏感项 |
| conflict | 版本冲突（外部 conflict 或 VERSION_CONFLICT） | 显示“数据版本冲突，请刷新后重试”，禁止提交，可重新加载 | onReload 刷新后重试 |
| cancelled | 点击取消 | 仅调用 onCancel，不调用 onSubmit，零写入 | 返回列表 |

## HHStatus（CMP-003 · 图标 16、正文 14、间距 8）

| phase | 展示 | 数据约束 |
| --- | --- | --- |
| loading | “加载中…” | 保留标题由页面负责，操作禁用 |
| ready | 渲染 children | 无 |
| empty | “暂无数据”（可自定义），可选返回/重试 | 空集合不伪装为错误 |
| unauthorized | “无权访问，已隐藏正文内容。”+ 请求编号 | 不渲染 children，不显示原数据 |
| error | 错误文案（200 字内裁切）+ 请求编号 + 重新读取 | 可重试恢复 |

## HHConfirmDiff（CMP-008 · 宽 520、页脚 64）

| 状态 | 触发 | 展示与行为 |
| --- | --- | --- |
| normal | 有差异且无冲突 | 逐项展示原值 → 新值，原因必填输入 |
| empty | changes 为空 | “暂无变更内容”，确认按钮禁用 |
| blocked | blocked=true | 提示操作被阻塞，确认按钮禁用，取消零写 |
| conflict | 任一项 conflict=true | 标注版本冲突并禁止提交 |
| reason-missing | 原因为空点击确认 | 提示“请填写变更原因”，焦点移到原因输入，不调用 onConfirm |
| submitting | 原因合法提交 | 忙碌锁防连点，失败保留原因并显示 200 字内错误 |
| cancelled | 点击取消 | 只调用 onCancel，不调用 onConfirm |

## HHUpload（CMP-011 · 按钮高 36、行距 8）

| 状态 | 展示 | 行为 |
| --- | --- | --- |
| empty | “暂无上传文件” | 可选择文件 |
| pending/uploading | 进度百分比与进度条 | 仅同源回调，不直连对象存储 |
| interrupted | “上传中断，可重试” | 重试按钮调用 onRetry(id) |
| failed | “上传失败：原因”（200 字内裁切） | 重试按钮可恢复 |
| done | “已完成” | 无重试按钮 |
| disabled | 禁用选择与重试 | 不触发 onSelect / onRetry |
