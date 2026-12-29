# TASK-F05 建立前端工作区

## 1. 任务基本信息

TASK-F05 · 建立前端工作区 · 工程与契约 · P0 · 前端与交互 · 复杂度 中  
REQ-006 / FR-06 · V0.1 · R2 · 框架负责人 / 受影响模块维护人（决策 / 复核）  
推荐 L2，需组织多个端口、联调或处理恢复分支。风险级别不因模型成本降低。

## 2. 任务目标

建立前端工作区，交付Pro 模板来源与修订、工具及依赖解析版本、锁文件、构建清单、页面截图和兼容性测试记录。

## 3. 前置条件

F11 已签收。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt F05`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `928c7aa9c86b793cbc2b54a76de747ab11915efd5603ebe4a353077fca4d8964`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/05-前端开发/API调用规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/01.md 的 F05 段（也可直接使用 prompt 命令输出）
- docs/prd.md §3.3.1 FR-06
- docs/03-系统架构/API接口契约.md 的总则和本任务包第 8 节所列操作（按编号检索）
- docs/02-UI设计规范/Design-Tokens.md 的映射段与 docs/02-UI设计规范/页面详细设计.md 的相关 PAGE 段，组件实现查 docs/05-前端开发/组件接口契约.md 的对应 CMP

- docs/03-系统架构/V3.3工程能力增强.md 的 F05 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 F05 行。

- docs/03-系统架构/V3.3.1工程一致性修订.md 的 配置与数据 及 F05 行。

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `applications/sandbox-web/src/pages/Home.tsx`、`engineering/checks/F05/check.py`、`package.json`、`pnpm-workspace.yaml`、`pnpm-lock.yaml`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `package.json`、`pnpm-workspace.yaml`、`pnpm-lock.yaml`、`build/web/toolchain/`、`foundation/web/core/`、`applications/sandbox-web/`、`engineering/checks/F05/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据，优先 `build/units/units.json`。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/F05/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

以 React 19 + Ant Design Pro v6 建立 pnpm 工作区。在 `applications/sandbox-web/` 落地精简的 Pro 应用，登记模板标签或提交。核对 Node.js 要求，固定 pnpm、`react` 和 `react-dom` 19、TypeScript（TSX）、Umi Max 4（`@umijs/max`）、`antd` 6、`@ant-design/icons` 6 和 `@ant-design/pro-components` 3 的兼容版本。应用脚本提供 `max dev`、`max build`、类型检查与组件测试。采用公开运行配置，移除演示路由、模拟登录和默认模拟接口。使用 Umi Max 构建外置公开运行配置加载器，在挂载和首次认证前校验版本、应用、相对路径与开关白名单。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

可用组件 原生 Pro/antd 基线或可信认证端原生控件。只复用前置已交付的主题、模板和同源会话端口，未交付能力按只读类型和合成契约测试，不能假装已联调。URL 只存非敏感筛选，标签内存持有上下文，表单本地草稿。旧请求丢弃，写入禁连点，拒绝后清敏感值。
 
- PAGE-001 基础运行页 /，刷新后显示版本和摘要，未就绪时禁止继续演示。

## 7. 详细执行步骤

1. 先以空工作区副本和一份无效输入建立独立测试夹具，记录初态和拒绝时不得改变的事实。
2. 在 `applications/sandbox-web/src/pages/Home.tsx` 定义入口。revision, apiBase=同源 → 静态入口和服务版本。
3. 按组件数据契约组织受控状态，覆盖空、错误、无权和迟到响应，验收卡只操作既有页面和测试夹具。
4. 固定 Pro 模板提交，建立 pnpm 脚本 typecheck、lint、test、build，移除示例。无服务时显示不可用，K09 做真实连通。
5. 使用 Umi Max 构建外置公开运行配置加载器，在挂载和首次认证前校验版本、应用、相对路径与开关白名单。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
6. 接入本卡 check.py，分别收集成功、拒绝和重跑结果，任何必测项未执行均非零。按第 13 节顺序归档验证。

## 8. 输入输出契约

`revision, apiBase=同源 → 静态入口和服务版本`。合成样本为空工作区副本和一份无效输入。
| 操作 | 方法与路径 | 参数 → 返回字段 | 权限 |
| --- | --- | --- | --- |
| API-001 | GET /v1/health/live | `无 → status=UP` | 探针 |
| API-002 | GET /v1/health/ready | `无 → status=READY` | 探针 |
| API-003 | GET /v1/version | `无 → version digest` | 隔离探针 |

API-001 合成请求 `{}` → `{"status":"UP","request_id":"req-1"}`。# 表示 page=1、size=20，? 可选，* 数组。类型、枚举、请求头和失败结构按同编号契约。未就绪的上游只检验契约，不提前消费其部署。

页面 PAGE-001 · 组件 CMP-003 · 接口 API-001、API-002、API-003 · 模型 —。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

用 React 19 + Ant Design Pro v6 建立最小应用。记录模板修订，使用 pnpm 锁定依赖，通过 Umi Max 4 构建。验证中文表单、表格、消息和弹窗，交付类型检查、组件测试和可访问的静态产物。

## 10. 异常与边界条件

固定 Pro 模板提交，建立 pnpm 脚本 typecheck、lint、test、build，移除示例。无服务时显示不可用，K09 做真实连通。任何拒绝都需核对没有越权增量。写结果未知先查原键，旧版本不得覆盖，缺权限不降级。主要反例见 AC 清单。

## 11. 禁止事项

禁止依赖下游私有实现。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope F05 applications/sandbox-web/src/pages/Home.tsx engineering/checks/F05/check.py package.json pnpm-workspace.yaml pnpm-lock.yaml
python engineering/verify.py F05
pnpm install --frozen-lockfile
pnpm -r typecheck
pnpm -r lint
pnpm -r test
pnpm -r build
python docs/plan/plan.py check
python docs/plan/plan.py template F05
~~~

verify.py 与本卡检查须运行真实用例。缺工具、测试数为零、跳过必测或返回非零一律不得提请通过。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof F05`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-006-AC01 从干净目录运行 `pnpm install --frozen-lockfile`、`pnpm -r typecheck`、`pnpm -r test` 和 `pnpm -r build`。确认最小 Pro 应用实际参与检查、测试与生产构建，静态产物可独立打开首页并加载资源。
- [ ] AC02 · TEST-006-AC02 验证 Pro 布局、ProTable、ProForm 的中文校验、消息提示和确认弹窗。控制台无版本兼容性警告，产物无模拟登录、示例路由或测试接口。
- [ ] AC03 · TEST-006-AC03 用夹具引入类型错误和未声明依赖，校验失败。检查发布产物不含测试密钥或硬编码集群地址。
- [ ] AC04 · TEST-006-AC04 同一静态包加载两份合规配置，产物摘要不变。缺配置、未知键、外域、凭据字段及版本不符时停在错误页，无请求发往外域。

- [ ] Pro 模板来源与修订、工具及依赖解析版本、锁文件、构建清单、页面截图和兼容性测试记录。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。在 1440×900、1280×720、390×844 验证键盘、长文、空态与拒绝，无页面横向溢出，截图不得自批。

- [ ] 另核对 TEST-006-UI01。按对应阶段验证，后续联调项列出复验责任，不冒充实测。

- [ ] EC331 发布唯一公开配置 Schema，旧版本可复现，未知必填字段拒绝。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
