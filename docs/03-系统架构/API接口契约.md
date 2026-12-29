# API接口契约

## 个人安全入口

H11 在认证域提供受保护的服务端页面 GET /account。按当前认证会话的池和主体查询本人会话摘要，隐藏令牌、真实会话键和其他主体信息，响应禁止缓存。未登录时发起认证，禁止通过查询参数切换主体。复用既有退出契约和 CSRF 校验，全设备撤销另验权限。此入口为 HTML 页面，不改变现有 JSON 会话响应。

## 总则

这是供实现与联调的目标合同，尚无部署端点。[OpenAPI 3.1 文件](openapi.json)按操作编号检索。结构遵循 [OpenAPI 3.1.0](https://spec.openapis.org/oas/v3.1.0.html)。HH IAM 自研 OIDC 协议面由 P01 单列契约，H04、H06、H07 实现发现、JWKS、授权、换码与用户信息，H09 实现刷新轮换，P16 实现退出和撤销。配置对账仅走内部端口。CLI、Java 用例和事件不是额外 HTTP 地址。

- 字段不带 ? 必填，? 可省略且默认不筛选或不提供，拒绝 null 与未知字段。请求示例只列查询键值或正文。默认 id 为 1–64 字符串，code、state、csrf、context_ref 最长 2048。s 为 1–2048 字符串，u/url 为 HTTPS，n 为 0 到 2^53−1 整数，b 布尔，t 为带时区的 RFC3339 时间，bin 文件，* 为最多 100 项数组，等号后为枚举。page 从 1 开始，size 1–100，默认 20，total 是鉴权后总数，稳定排序追加 id。写入列表禁止重复，增撤、步骤、接收人、导出字段至少一项。示例为合成形状，业务关联值须按夹具建立。
- cookie 对应同源 __Host-hh，bootstrap 为受限引导会话，probe 只供隔离探针或其同源代理附 X-Probe-Ref，bearer 为服务间凭证，均不从页面参数获取。X-HH-Context 由当前会话签发。写入另校验来源和绑定的 X-CSRF-Token。Idempotency-Key 为每次意图固定的随机引用，按主体、租户、入口和动作隔离。预览与执行分键。expected_version 创建为 0，更新取读回值，批次使用聚合版本。正文含 version 时须一致。冲突重读，超时先查 API-079 或 API-086，尚无上下文的操作通过原入口重读。查证也要复核权限。禁止记录原始请求。
- API-004 只接受登记回跳键，API-005 成功时有 code、失败有 error，严格二选一，失败不换码。先比对 state 和 iss，再验证 nonce 和令牌。回调成功 303 时写安全 Cookie，API-007 清除。API-008 的全设备操作需再认证。API-009 仅引用已由认证端核实的 MFA。API-035 以 multipart 上传，示例表示合成文件正文。API-037 仅返回二进制，禁止共享缓存。API-061 用带上下文头的流式 fetch，SSE 仅提示序号，按 API-059 补读。断流不得视作已读。
- API-028 每条变更绑定同角色，PREVIEW 返回 preview_ref，APPLY 必传原引用，身份、上下文、变更或版本不一致返回 409，新增分配稳定 id，撤回引用已有 id。预览只返回有权查看的主体差异，确认重算并同事务写入。API-026 的 role.version 为授予批次版本，策略版本单独从 API-084 取得。API-031 的字段保存独立版本确认，禁止借一次授权把两个提交伪装为原子操作。API-041 RESTORE 必传 revision，服务端读历史值并核所给类型和值。API-050 计划错过可跳过或合并一次。API-073 traffic 0–100。API-076 至 078 只读，status 筛选支持 MIXED、UNVERIFIED、ROLLED_BACK，overdue 按服务端时钟判定。API-036 UNBIND 必传 ref_id。API-064 仅授权调用入口发起，PAGE-022 只办件和查历史。写操作均按资源、用途、记录和字段复核，角色标签不是管理员通行证。
- HTTP 失败映射 400 INVALID_INPUT、401 SESSION_REQUIRED、403 DENIED、404 NOT_VISIBLE、409 CONFLICT、413 TOO_LARGE、429 QUOTA、503 UNAVAILABLE。错误对象含 code、request_id、message、retryable，示例见机器契约 components.responses。成功 JSON 另含 request_id。协议失败不可回显 token。授权无法核实时 503 拒绝。404 隐藏越域对象，409 包括旧版本与同键异参。

## 共享结构

| 类型 | 字段 |
| --- | --- |
| Entry | entry_id app_id tenant_id member_id org_id name:s launch_key |
| ResourceView | Resource 的只读投影，另含 generation:n grantable:b |
| Resource | resource_id name:s kind parent_id? action_id? method? path:s? enabled:b |
| Tenant | tenant_id name:s status step reason:s? version:n |
| Org | id parent_id? name:s kind version:n |
| Member | id pool_id user_id display_name:s status version:n group_ids:*id |
| Assignment | id member_id org_id post_id primary_flag:b starts_at:t ends_at:t? version:n |
| App | app_id name:s owner_id enabled:b version:n |
| Client | entry_id client_id env kind=BFF,PUBLIC,SERVICE app_id callbacks:*url logout_uris:*url audience scopes:*id pool_ids:*id grants:*id |
| Role | role_id name:s app_id ceiling:*id conflicts:*id version:n enabled:b |
| Grant | id principal_kind=MEMBER,GROUP principal_id org_id starts_at:t ends_at:t? policy_id operation=ADD,REMOVE role_id status? |
| Scope | policy_id action_id scope=SELF,NONE,ORG,TREE,SET,TENANT org_ids:*id |
| Field | policy_id field usage=READ,WRITE,SORT,FILTER,EXPORT effect=ALLOW,MASK,DENY action_id |
| Audit | request_id actor_id object_id action outcome occurred_at:t diff:s app_id |
| Item | app_id kind code label:s ordinal:n enabled:b revision:n |
| File | object_id ref_id? owner_ref? bytes:n mime:s status ref_count:n version:n purpose? |
| Job | job_id status handler generation:n owner_id lease_owner? last_renewed:t? attempts:n reason:s? result_ref? version:n updated_at:t created_at:t |
| Plan | schedule_id handler expression:s zone missed=SKIP,ONCE status version:n kind=PERIODIC,ONCE |
| Template | code revision:n variables:*id body:s id |
| Pair | key value:s |
| Message | id summary:s seq:n read:b |
| Definition | id code revision:n steps:*Step status version:n |
| Step | ordinal:n type=MEMBER,POST assignee_id |
| Approval | instance_id definition_id object_ref step:n status version:n definition_version:n |
| History | step:n action actor_id reason:s? occurred_at:t seq:n |
| Capability | code semver status contract_ref dependencies:*id app_id visibility |
| Receipt | app_id env batch digest config_ver migration traffic:n healthy:b observed_at:t |
| Target | app_id env baseline owner_id capabilities:*id revision_id status |
| Build | digest revision_id resolved:*Pair evidence_ref built_at:t |
| Upgrade | upgrade_id status decision rule_id owner_id deadline:t? reason:s target verification? rollback_ref? affected:*id evidence_ref? |
| Pool | pool_id issuer:u |


## 调用表

| 操作 | 主责 | 用途 | HTTP | 权限 | 调用方 | 模型 | 测试 |
| --- | --- | --- | --- | --- | --- | --- | --- |
| API-001 | F04 | 存活 | GET /v1/health/live | 探针 | PAGE-001 | — | TEST-API-001 |
| API-002 | F04 | 就绪 | GET /v1/health/ready | 探针 | PAGE-001 | — | TEST-API-002 |
| API-003 | F04 | 服务版本 | GET /v1/version | 隔离探针 | PAGE-001 | — | TEST-API-003 |
| API-004 | P02 | 登录跳转 | GET /v1/auth/start | 匿名 | PAGE-002、PAGE-026 | DB-017 | TEST-API-004 |
| API-005 | P02 | 核验回调 | GET /v1/auth/callback | 协议 | PAGE-002 | DB-017、DB-018 | TEST-API-005 |
| API-006 | P02 | 读取会话 | GET /v1/session | 会话 | PAGE-003、PAGE-010、PAGE-026 | DB-018 | TEST-API-006 |
| API-007 | P02 | 本端退出 | POST /v1/auth/logout | 会话 | PAGE-003、PAGE-026 | DB-018 | TEST-API-007 |
| API-008 | P16 | 扩展退出 | POST /v1/auth/revoke | 会话 | PAGE-003、PAGE-026 | DB-018、DB-022 | TEST-API-008 |
| API-009 | P13 | 激活平台管理员 | POST /v1/activation | 引导 | PAGE-004 | DB-020 | TEST-API-009 |
| API-010 | P06 | 可选入口 | GET /v1/entries | 会话 | PAGE-003、PAGE-026 | DB-013、DB-009 | TEST-API-010 |
| API-011 | P06 | 创建标签上下文 | POST /v1/contexts | 会话 | PAGE-003、PAGE-026 | DB-019 | TEST-API-011 |
| API-012 | P06 | 当前可见菜单 | GET /v1/navigation | 成员 | PAGE-003 | DB-014、DB-019 | TEST-API-012 |
| API-013 | P03 | 企业进度 | GET /v1/tenants | 平台 | PAGE-005 | DB-006、DB-007 | TEST-API-013 |
| API-014 | P03 | 开通或流转 | POST /v1/tenants/change | 平台 | PAGE-005 | DB-006、DB-007 | TEST-API-014 |
| API-015 | P03 | 组织成员任职 | GET /v1/directory | 组织管理 | PAGE-006 | DB-008、DB-009、DB-010 | TEST-API-015 |
| API-016 | P03 | 保存组织 | POST /v1/directory/org | 组织管理 | PAGE-006 | DB-008 | TEST-API-016 |
| API-017 | P03 | 维护成员 | POST /v1/directory/member | 组织管理 | PAGE-006 | DB-009 | TEST-API-017 |
| API-018 | P03 | 任职调岗 | POST /v1/directory/assign | 组织管理 | PAGE-006 | DB-010 | TEST-API-018 |
| API-019 | P04 | 产品和客户端 | GET /v1/apps | 接入管理 | PAGE-007 | DB-011、DB-012、DB-013 | TEST-API-019 |
| API-020 | P04 | 登记或开通 | POST /v1/apps/save | 接入管理 | PAGE-007 | DB-011、DB-012、DB-013、DB-058 | TEST-API-020 |
| API-021 | P04 | 资源与绑定 | GET /v1/resources | 接入管理或授权管理（仅候选） | PAGE-008、PAGE-009 | DB-014 | TEST-API-021 |
| API-022 | P04 | 预览或同步 | POST /v1/resources/sync | 接入管理 | PAGE-008 | DB-014 | TEST-API-022 |
| API-023 | P15 | 比对池配置 | GET /v1/bindings | 接入管理 | PAGE-007 | DB-015 | TEST-API-023 |
| API-024 | P15 | 收窄或同步池 | POST /v1/bindings/sync | 接入管理 | PAGE-007 | DB-015 | TEST-API-024 |
| API-025 | P12 | 发布入口主题 | POST /v1/themes | 接入管理 | PAGE-007 | DB-016 | TEST-API-025 |
| API-026 | P05 | 查询角色与授予 | GET /v1/roles | 授权管理 | PAGE-009 | DB-023、DB-025、DB-024、DB-071 | TEST-API-026 |
| API-027 | P05 | 保存角色 | POST /v1/roles/save | 授权管理 | PAGE-009 | DB-023、DB-071 | TEST-API-027 |
| API-028 | P05 | 预览或提交增撤 | POST /v1/grants | 授权管理 | PAGE-009 | DB-025、DB-023、DB-024 | TEST-API-028 |
| API-029 | P07 | 按动作决策 | POST /v1/decisions | 服务 | 服务端授权适配器 | DB-026、DB-025 | TEST-API-029 |
| API-030 | P08 | 按行解析字段 | POST /v1/field-policies | 服务 | 仓储字段适配器 | DB-027 | TEST-API-030 |
| API-031 | P08 | 保存范围和字段 | POST /v1/policies/save | 授权管理 | PAGE-009 | DB-026、DB-027、DB-023 | TEST-API-031 |
| API-032 | P09 | 我的有效权限 | GET /v1/permissions/me | 成员 | PAGE-010、PAGE-026 | DB-028、DB-025 | TEST-API-032 |
| API-033 | P09 | 权限来源 | GET /v1/diagnostics | 诊断 | PAGE-011 | DB-028、DB-025 | TEST-API-033 |
| API-034 | P10 | 审计检索 | GET /v1/audit | 审计 | PAGE-012 | DB-029 | TEST-API-034 |
| API-035 | P11 | 临时上传 | POST /v1/uploads | 文件上传 | PAGE-015、PAGE-018、PAGE-026 | DB-030 | TEST-API-035 |
| API-036 | P11 | 确认或解除引用 | POST /v1/references | 文件管理 | PAGE-015、PAGE-026 | DB-031、DB-030 | TEST-API-036 |
| API-037 | P11 | 按引用下载 | GET /v1/downloads | 文件下载 | PAGE-015、PAGE-017、PAGE-018、PAGE-026 | DB-031、DB-030 | TEST-API-037 |
| API-038 | S01 | 字典批量读取 | GET /v1/dictionary | 成员 | PAGE-013、PAGE-026 | DB-033 | TEST-API-038 |
| API-039 | S01 | 发布字典条目 | POST /v1/dictionary/save | 字典管理 | PAGE-013 | DB-033 | TEST-API-039 |
| API-040 | S02 | 当前参数与来源 | GET /v1/settings | 配置读取 | PAGE-014 | DB-034 | TEST-API-040 |
| API-041 | S02 | 参数变更及回退 | POST /v1/settings/change | 配置管理 | PAGE-014 | DB-034 | TEST-API-041 |
| API-042 | S03 | 按规则取号 | POST /v1/numbers | 服务 | Java SDK | DB-036、DB-035 | TEST-API-042 |
| API-043 | S04 | 附件与清理预览 | GET /v1/files | 文件管理 | PAGE-015 | DB-030、DB-031、DB-032 | TEST-API-043 |
| API-044 | S05 | 审计保留预览 | GET /v1/retention/preview | 审计 | PAGE-012 | DB-029 | TEST-API-044 |
| API-045 | S05 | 更新保留策略 | POST /v1/retention | 审计管理 | PAGE-012 | DB-057 | TEST-API-045 |
| API-046 | S06 | 提交任务 | POST /v1/jobs | 服务 | 注册作业调用方 | DB-037 | TEST-API-046 |
| API-047 | S06 | 查询任务与回执 | GET /v1/jobs | 任务读取 | PAGE-016、PAGE-017、PAGE-018 | DB-037 | TEST-API-047 |
| API-048 | S06 | 请求取消 | POST /v1/jobs/cancel | 任务运维 | PAGE-016 | DB-037 | TEST-API-048 |
| API-049 | S07 | 计划及执行历史 | GET /v1/schedules | 任务运维 | PAGE-016 | DB-038、DB-037 | TEST-API-049 |
| API-050 | S07 | 调度控制 | POST /v1/schedules/update | 任务运维 | PAGE-016 | DB-038 | TEST-API-050 |
| API-051 | S08 | 受限导出 | POST /v1/exports | 导出 | PAGE-017 | DB-039、DB-037 | TEST-API-051 |
| API-052 | S08 | 重验导出结果 | GET /v1/exports/result | 导出 | PAGE-017 | DB-039、DB-031 | TEST-API-052 |
| API-053 | S09 | 读取模板 | GET /v1/imports/template | 导入 | PAGE-018 | — | TEST-API-053 |
| API-054 | S09 | 试校验 | POST /v1/imports/validate | 导入 | PAGE-018 | DB-040 | TEST-API-054 |
| API-055 | S09 | 确认整批提交 | POST /v1/imports/confirm | 导入 | PAGE-018 | DB-040 | TEST-API-055 |
| API-056 | M02 | 模板列表 | GET /v1/templates | 模板管理 | PAGE-019 | DB-042 | TEST-API-056 |
| API-057 | M02 | 发布模板 | POST /v1/templates/save | 模板管理 | PAGE-019 | DB-042 | TEST-API-057 |
| API-058 | M02 | 投递站内信 | POST /v1/messages/send | 服务 | 消息事件适配器 | DB-043、DB-042 | TEST-API-058 |
| API-059 | M02 | 收件箱补读 | GET /v1/messages | 成员 | PAGE-020 | DB-043 | TEST-API-059 |
| API-060 | M02 | 标记已读 | POST /v1/messages/read | 成员 | PAGE-020 | DB-043 | TEST-API-060 |
| API-061 | M03 | 通知游标 | GET /v1/stream | 成员 | PAGE-020 | DB-043 | TEST-API-061 |
| API-062 | M04 | 定义版本 | GET /v1/definitions | 流程管理 | PAGE-021 | DB-044 | TEST-API-062 |
| API-063 | M04 | 草稿发布或停用 | POST /v1/definitions/change | 流程管理 | PAGE-021 | DB-044 | TEST-API-063 |
| API-064 | M05 | 按版本发起 | POST /v1/approvals/start | 申请 | 受权申请入口与 M07 测试端 | DB-045、DB-046 | TEST-API-064 |
| API-065 | M05 | 本人申请及待办 | GET /v1/approvals | 成员 | PAGE-022 | DB-045、DB-046 | TEST-API-065 |
| API-066 | M05 | 审批历史 | GET /v1/approvals/history | 参与者 | PAGE-022 | DB-045、DB-047 | TEST-API-066 |
| API-067 | M05 | 办理当前节点 | POST /v1/approvals/act | 参与者 | PAGE-022 | DB-046、DB-045、DB-047 | TEST-API-067 |
| API-068 | R01 | 公开能力查询 | GET /v1/catalog | 服务 | 目录校验器 | DB-048 | TEST-API-068 |
| API-069 | R02 | 单能力只读 | GET /v1/open/capability | 机器 | 独立机器客户端 | DB-049、DB-048 | TEST-API-069 |
| API-070 | V01 | 登记版本对象 | POST /v1/registry | 发布集成 | 制品登记器 | DB-050 | TEST-API-070 |
| API-071 | V02 | 导入声明 | POST /v1/declarations | 发布集成 | 声明导入器 | DB-051 | TEST-API-071 |
| API-072 | V02 | 登记构建 | POST /v1/builds | 发布集成 | CI | DB-052 | TEST-API-072 |
| API-073 | V02 | 写入部署回执 | POST /v1/receipts | 发布集成 | 部署核验器 | DB-053 | TEST-API-073 |
| API-074 | V03 | 跟踪补扫 | POST /v1/upgrades/reconcile | 发布集成 | 周期补扫器 | DB-054 | TEST-API-074 |
| API-075 | V04 | 候选兼容判定 | POST /v1/compatibility | 发布集成 | 发布预检器 | DB-055、DB-056 | TEST-API-075 |
| API-076 | V05 | 接入清单 | GET /v1/versions | 版本查询 | PAGE-023 | DB-051 | TEST-API-076 |
| API-077 | V05 | 三方核对 | GET /v1/versions/detail | 版本查询 | PAGE-024 | DB-051、DB-052、DB-053 | TEST-API-077 |
| API-078 | V05 | 升级跟踪 | GET /v1/versions/upgrades | 版本查询 | PAGE-025 | DB-054、DB-056 | TEST-API-078 |
| API-079 | P06 | 按原键查证 | GET /v1/operations | 服务 | Java SDK | DB-003 | TEST-API-079 |
| API-080 | P03 | 迁移导出清理预检 | GET /v1/tenants/preflight | 平台 | PAGE-005 | DB-006 | TEST-API-080 |
| API-081 | P05 | 维护成员组 | POST /v1/groups | 授权管理 | PAGE-009 | DB-024 | TEST-API-081 |
| API-082 | P15 | 可选池与签发方 | GET /v1/pools | 接入管理 | PAGE-007 | DB-004 | TEST-API-082 |
| API-083 | P12 | 主题读回 | GET /v1/themes | 接入管理 | PAGE-007 | DB-016 | TEST-API-083 |
| API-084 | P08 | 读取范围与字段 | GET /v1/policies | 授权管理 | PAGE-009 | DB-026、DB-027 | TEST-API-084 |
| API-085 | H10 | 登记服务身份 | POST /v1/service-clients | 平台 | PAGE-007 | DB-021 | TEST-API-085 |
| API-086 | P06 | 本人写入查证 | GET /v1/results | 成员 | PAGE-003、PAGE-008、PAGE-016、PAGE-022、PAGE-009 | DB-003 | TEST-API-086 |

## API-001 存活

`GET /v1/health/live` · F04 · 探针 · 调用方 PAGE-001 · — · TEST-API-001

认证 probe。必填头 —。查询 `无`。成功 200 `status=UP`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"status":"UP","request_id":"req-1"}`

## API-002 就绪

`GET /v1/health/ready` · F04 · 探针 · 调用方 PAGE-001 · — · TEST-API-002

认证 probe。必填头 —。查询 `无`。成功 200 `status=READY`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"status":"READY","request_id":"req-1"}`

## API-003 服务版本

`GET /v1/version` · F04 · 隔离探针 · 调用方 PAGE-001 · — · TEST-API-003

认证 probe。必填头 —。查询 `无`。成功 200 `version digest`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"version":"1.0.0","digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","request_id":"req-1"}`

## API-004 登录跳转

`GET /v1/auth/start` · P02 · 匿名 · 调用方 PAGE-002、PAGE-026 · DB-017 · TEST-API-004

认证 公开协议入口。必填头 —。查询 `entry_id pool_id return_key`。成功 303 `redirect`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"entry_id":"webA","pool_id":"P","return_key":"home"}`  
返回示例 `{"Location":"https://id.example.invalid/P/authorize"}`

## API-005 核验回调

`GET /v1/auth/callback` · P02 · 协议 · 调用方 PAGE-002 · DB-017、DB-018 · TEST-API-005

认证 公开协议入口。必填头 —。查询 `state iss:u code? error?`。成功 303 `redirect`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"state":"sample1","iss":"https://id.example.invalid/P","code":"one-use"}`  
返回示例 `{"Location":"/switch"}`

## API-006 读取会话

`GET /v1/session` · P02 · 会话 · 调用方 PAGE-003、PAGE-010、PAGE-026 · DB-018 · TEST-API-006

认证 cookie。必填头 —。查询 `无`。成功 200 `pool_id user_id expires_at:t csrf`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"pool_id":"P","user_id":"u1","expires_at":"2027-01-01T00:00:00Z","csrf":"sample1","request_id":"req-1"}`

## API-007 本端退出

`POST /v1/auth/logout` · P02 · 会话 · 调用方 PAGE-003、PAGE-026 · DB-018 · TEST-API-007

认证 cookie。必填头 X-CSRF-Token、Idempotency-Key。JSON 正文 `intent=LOCAL`。成功 200 `status=ENDED`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"intent":"LOCAL"}`  
返回示例 `{"status":"ENDED","request_id":"req-1"}`

## API-008 扩展退出

`POST /v1/auth/revoke` · P16 · 会话 · 调用方 PAGE-003、PAGE-026 · DB-018、DB-022 · TEST-API-008

认证 cookie。必填头 X-CSRF-Token、Idempotency-Key。JSON 正文 `scope=SSO,ALL_DEVICES return_key`。成功 200 `receipt_id pending:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"scope":"SSO","return_key":"home"}`  
返回示例 `{"receipt_id":"sample1","pending":1,"request_id":"req-1"}`

## API-009 激活平台管理员

`POST /v1/activation` · P13 · 引导 · 调用方 PAGE-004 · DB-020 · TEST-API-009

认证 bootstrap。必填头 X-CSRF-Token、Idempotency-Key。JSON 正文 `installation_id challenge_ref mfa_ref`。成功 200 `status=BOUND version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"installation_id":"sample1","challenge_ref":"sample1","mfa_ref":"sample1"}`  
返回示例 `{"status":"BOUND","version":1,"request_id":"req-1"}`

## API-010 可选入口

`GET /v1/entries` · P06 · 会话 · 调用方 PAGE-003、PAGE-026 · DB-013、DB-009 · TEST-API-010

认证 cookie。必填头 —。查询 `app_id?`。成功 200 `entries:*Entry`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"entries":[{"entry_id":"webA","app_id":"A","tenant_id":"T1","member_id":"m1","org_id":"o1","name":"研发组","launch_key":"sample1"}],"request_id":"req-1"}`

## API-011 创建标签上下文

`POST /v1/contexts` · P06 · 会话 · 调用方 PAGE-003、PAGE-026 · DB-019 · TEST-API-011

认证 cookie。必填头 X-CSRF-Token、Idempotency-Key。JSON 正文 `entry_id tenant_id member_id org_id`。成功 200 `context_ref expires_at:t revision:n app_id`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"entry_id":"webA","tenant_id":"T1","member_id":"m1","org_id":"o1"}`  
返回示例 `{"context_ref":"sample1","expires_at":"2027-01-01T00:00:00Z","revision":1,"app_id":"A","request_id":"req-1"}`

## API-012 当前可见菜单

`GET /v1/navigation` · P06 · 成员 · 调用方 PAGE-003 · DB-014、DB-019 · TEST-API-012

认证 cookie。必填头 X-HH-Context。查询 `无`。成功 200 `actions:*id menus:*Resource fields:*Field`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"actions":["sample1"],"menus":[{"resource_id":"docList","name":"研发组","kind":"MENU","enabled":true}],"fields":[{"policy_id":"pol1","field":"title","usage":"READ","effect":"ALLOW","action_id":"document.read"}],"request_id":"req-1"}`

## API-013 企业进度

`GET /v1/tenants` · P03 · 平台 · 调用方 PAGE-005 · DB-006、DB-007 · TEST-API-013

认证 cookie。必填头 —。查询 `tenant_id? page:n? size:n?`。成功 200 `items:*Tenant version:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"items":[{"tenant_id":"T1","name":"研发组","status":"ACTIVE","step":"ACTIVATED","version":1}],"version":1,"total":1,"request_id":"req-1"}`

## API-014 开通或流转

`POST /v1/tenants/change` · P03 · 平台 · 调用方 PAGE-005 · DB-006、DB-007 · TEST-API-014

认证 cookie。必填头 X-CSRF-Token、Idempotency-Key。JSON 正文 `tenant_id name:s action=CREATE,RETRY,SUSPEND,RESTORE,CLOSE,ARCHIVE expected_version:n`。成功 200 `status version:n step`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"tenant_id":"T1","name":"研发组","action":"CREATE","expected_version":0}`  
返回示例 `{"status":"ACTIVE","version":1,"step":"ACTIVATED","request_id":"req-1"}`

## API-015 组织成员任职

`GET /v1/directory` · P03 · 组织管理 · 调用方 PAGE-006 · DB-008、DB-009、DB-010 · TEST-API-015

认证 cookie。必填头 X-HH-Context。查询 `org_id? member_id? page:n? size:n?`。成功 200 `orgs:*Org members:*Member assignments:*Assignment history:*Assignment version:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"orgs":[{"id":"o1","name":"研发组","kind":"DEPARTMENT","version":1}],"members":[{"id":"m1","pool_id":"P","user_id":"u1","display_name":"测试成员","status":"ACTIVE","version":1,"group_ids":["g1"]}],"assignments":[{"id":"sample1","member_id":"m1","org_id":"o1","post_id":"sample1","primary_flag":true,"starts_at":"2027-01-01T00:00:00Z","version":1}],"history":[],"version":1,"total":1,"request_id":"req-1"}`

## API-016 保存组织

`POST /v1/directory/org` · P03 · 组织管理 · 调用方 PAGE-006 · DB-008 · TEST-API-016

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `org:Org expected_version:n`。成功 200 `id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"org":{"id":"sample1","name":"研发组","kind":"DEPARTMENT","version":1},"expected_version":1}`  
返回示例 `{"id":"sample1","version":2,"request_id":"req-1"}`

## API-017 维护成员

`POST /v1/directory/member` · P03 · 组织管理 · 调用方 PAGE-006 · DB-009 · TEST-API-017

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `member:Member expected_version:n`。成功 200 `id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"member":{"id":"sample1","pool_id":"P","user_id":"u1","display_name":"测试成员","status":"ACTIVE","version":1,"group_ids":["g1"]},"expected_version":1}`  
返回示例 `{"id":"sample1","version":2,"request_id":"req-1"}`

## API-018 任职调岗

`POST /v1/directory/assign` · P03 · 组织管理 · 调用方 PAGE-006 · DB-010 · TEST-API-018

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `assignment:Assignment expected_version:n`。成功 200 `id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"assignment":{"id":"sample1","member_id":"m1","org_id":"o1","post_id":"sample1","primary_flag":true,"starts_at":"2027-01-01T00:00:00Z","version":1},"expected_version":1}`  
返回示例 `{"id":"sample1","version":2,"request_id":"req-1"}`

## API-019 产品和客户端

`GET /v1/apps` · P04 · 接入管理 · 调用方 PAGE-007 · DB-011、DB-012、DB-013 · TEST-API-019

认证 cookie。必填头 X-HH-Context。查询 `app_id? page:n? size:n?`。成功 200 `items:*App clients:*Client total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"items":[{"app_id":"A","name":"研发组","owner_id":"team1","enabled":true,"version":1}],"clients":[{"entry_id":"webA","client_id":"c1","env":"test","kind":"BFF","app_id":"A","callbacks":["https://a.example.invalid/callbacks"],"logout_uris":["https://a.example.invalid/logout_uris"],"audience":"hh-api","scopes":["openid"],"pool_ids":["P"],"grants":["authorization_code"]}],"total":1,"request_id":"req-1"}`

## API-020 登记或开通

`POST /v1/apps/save` · P04 · 接入管理 · 调用方 PAGE-007 · DB-011、DB-012、DB-013、DB-058 · TEST-API-020

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `app:App client:Client enable:b expected_version:n tenant_id`。成功 200 `version:n status`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app":{"app_id":"A","name":"研发组","owner_id":"team1","enabled":true,"version":1},"client":{"entry_id":"webA","client_id":"c1","env":"test","kind":"BFF","app_id":"A","callbacks":["https://a.example.invalid/callbacks"],"logout_uris":["https://a.example.invalid/logout_uris"],"audience":"hh-api","scopes":["openid"],"pool_ids":["P"],"grants":["authorization_code"]},"enable":true,"expected_version":1,"tenant_id":"T1"}`  
返回示例 `{"version":2,"status":"ACTIVE","request_id":"req-1"}`

## API-021 资源与绑定

`GET /v1/resources` · P04 · 接入管理或授权管理（仅候选） · 调用方 PAGE-008、PAGE-009 · DB-014 · TEST-API-021

认证 cookie。必填头 X-HH-Context。查询 `app_id view? page:n? size:n?`。成功 200 `items:*ResourceView version:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A"}`  
返回示例 `{"items":[{"resource_id":"docList","name":"研发组","kind":"MENU","enabled":true,"generation":1,"grantable":false}],"version":1,"total":1,"request_id":"req-1"}`

view 缺省 CATALOG 限接入管理。PAGE-009 用 GRANTABLE，仅返回当前租户和应用、操作者上限内的 ACTIVE FEATURE，含当前 generation 和 grantable=true。目录版本跨页改变须重新加载。

## API-022 预览或同步

`POST /v1/resources/sync` · P04 · 接入管理 · 调用方 PAGE-008 · DB-014 · TEST-API-022

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `app_id mode=PREVIEW,APPLY entries:*Resource removed:*id expected_version:n preview_ref? manifest_digest?`。成功 200 `added:*id removed:*id changed:*id blocked:*id affected_grants:n version:n manifest_digest mode preview_ref? expires_at?`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","mode":"PREVIEW","entries":[{"resource_id":"docList","name":"研发组","kind":"MENU","enabled":true}],"removed":[],"expected_version":1}`  
返回示例 `{"added":["docList"],"removed":[],"blocked":[],"version":1,"request_id":"req-1","preview_ref":"pv_sample_1","manifest_digest":"sha256:075a43de35907c2ce948216b2107a2e424b48bbc000f633b9a8814853cf61600","changed":[],"affected_grants":0,"mode":"PREVIEW","expires_at":"2030-01-01T00:05:00Z"}`

总变更数为 1 至 100，超限 413。mode 随响应返回，PREVIEW 必返 expires_at，APPLY 禁返 expires_at 和 preview_ref。PREVIEW 禁传绑定字段，返回 preview_ref 和 manifest_digest。APPLY 必传两字段及原始输入，用不同意图键。无引用、字段格式错误为 400，无权为 403，过期、重用、差异或版本冲突为 409。blocked 非空时不得提交。added、removed、changed、blocked 两两互斥，affected_grants 是受影响授权的去重数。不得泄露主体明细。摘要与并发规则见[V3.3 资源同步](V3.3工程能力增强.md#资源同步)。

确认示例 `{"app_id":"A","mode":"APPLY","entries":[{"resource_id":"docList","name":"研发组","kind":"MENU","enabled":true}],"removed":[],"expected_version":1,"preview_ref":"pv_sample_1","manifest_digest":"sha256:075a43de35907c2ce948216b2107a2e424b48bbc000f633b9a8814853cf61600"}`


## API-023 比对池配置

`GET /v1/bindings` · P15 · 接入管理 · 调用方 PAGE-007 · DB-015 · TEST-API-023

认证 cookie。必填头 X-HH-Context。查询 `app_id client_id env`。成功 200 `desired:*id observed:*id version:n checked_at:t?`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","client_id":"c1","env":"test"}`  
返回示例 `{"desired":["P"],"observed":["P"],"version":1,"request_id":"req-1"}`

## API-024 收窄或同步池

`POST /v1/bindings/sync` · P15 · 接入管理 · 调用方 PAGE-007 · DB-015 · TEST-API-024

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `app_id env client_id pools:*id client_pools:*id mode=PREVIEW,APPLY expected_version:n`。成功 200 `status version:n diff:*id`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","env":"test","client_id":"c1","pools":["P"],"client_pools":["P"],"mode":"PREVIEW","expected_version":1}`  
返回示例 `{"status":"MATCHED","version":1,"diff":[],"request_id":"req-1"}`

## API-025 发布入口主题

`POST /v1/themes` · P12 · 接入管理 · 调用方 PAGE-007 · DB-016 · TEST-API-025

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `entry_id brand_id login_mode theme_version? login_entry_url? fallback_mode layout logo_ref primary:s copy:s expected_version:n app_id`。成功 200 `version:n status`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"entry_id":"webA","brand_id":"brandA","layout":"default","logo_ref":"brandA-logo","primary":"#245BE7","copy":"企业工作台","expected_version":1,"app_id":"A","login_mode":"THEME","theme_version":"brandA-v1","fallback_mode":"DEFAULT"}`  
返回示例 `{"version":2,"status":"ACTIVE","request_id":"req-1"}`

## API-026 查询角色与授予

读取模型为 Role 加 bindings 和 binding_total，写入 Role 不携带只读字段。BindingChange 字段见 API-027。

每个角色的 bindings 返回 resource_id、generation、status。分页读回不允许静默截断，超过 100 个绑定时指定 role_id 与 binding_page（从 1 起，每页 100），返回 binding_total。续读期间角色版本变化则重读。

`GET /v1/roles` · P05 · 授权管理 · 调用方 PAGE-009 · DB-023、DB-025、DB-024、DB-071 · TEST-API-026

认证 cookie。必填头 X-HH-Context。查询 `app_id role_id? binding_page:n? page:n? size:n?`。成功 200 `roles:*Role grants:*Grant groups:*Pair total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A"}`  
返回示例 `{"roles":[{"role_id":"r1","name":"研发组","app_id":"A","ceiling":["sample1"],"conflicts":[],"version":1,"enabled":true,"bindings":[],"binding_total":0}],"grants":[{"id":"sample1","principal_kind":"MEMBER","principal_id":"m1","org_id":"o1","starts_at":"2027-01-01T00:00:00Z","policy_id":"pol1","operation":"ADD","role_id":"r1"}],"groups":[{"key":"name","value":"on"}],"total":1,"request_id":"req-1"}`

## API-027 保存角色


`POST /v1/roles/save` · P05 · 授权管理 · 调用方 PAGE-009 · DB-023、DB-071 · TEST-API-027

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `mode role:Role expected_version:n binding_changes:*BindingChange? preview_ref?`。成功 200 `mode version:n role_id`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"role":{"role_id":"r1","name":"研发组","app_id":"A","ceiling":["sample1"],"conflicts":[],"version":1,"enabled":true},"expected_version":1,"mode":"PREVIEW","binding_changes":[{"operation":"ADD","resource_id":"sample1","expected_generation":2}]}`  
返回示例 `{"version":1,"role_id":"r1","request_id":"req-1","mode":"PREVIEW","added":["sample1"],"removed":[],"blocked":[],"reauthorized":[],"affected_member_count":5,"preview_ref":"pv1","expires_at":"2026-12-29T09:00:00Z"}`

所有保存先 PREVIEW 后 APPLY。binding_changes 缺省保留，按 resource_id 唯一，operation 为 ADD、REMOVE 或 REAUTHORIZE。仅 APPLY 带 preview_ref。预览返回当前版本、added、removed、blocked、reauthorized、affected_member_count、preview_ref、expires_at，提交返回新版本。详见 V3.3.3 授权专题。

## API-028 预览或提交增撤

`POST /v1/grants` · P05 · 授权管理 · 调用方 PAGE-009 · DB-025、DB-023、DB-024 · TEST-API-028

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `role_id mode=PREVIEW,APPLY changes:*Grant expected_version:n reason:s preview_ref?`。成功 200 `added:*id removed:*id blocked:*id version:n unchanged:*id preview_ref?`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"role_id":"r1","mode":"PREVIEW","changes":[{"id":"sample1","principal_kind":"MEMBER","principal_id":"m1","org_id":"o1","starts_at":"2027-01-01T00:00:00Z","policy_id":"pol1","operation":"ADD","role_id":"r1"}],"expected_version":1,"reason":"调岗"}`  
返回示例 `{"added":["m1"],"removed":[],"blocked":[],"version":1,"unchanged":[],"request_id":"req-1","preview_ref":"preview1"}`

## API-029 按动作决策

`POST /v1/decisions` · P07 · 服务 · 调用方 服务端授权适配器 · DB-026、DB-025 · TEST-API-029

认证 bearer。必填头 —。JSON 正文 `context_ref resource_id action object_ref`。成功 200 `allowed:b decision_id revision:n scopes:*Scope reason:s`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"context_ref":"sample1","resource_id":"docList","action":"document.read","object_ref":"doc1"}`  
返回示例 `{"allowed":true,"decision_id":"sample1","revision":1,"scopes":[{"policy_id":"pol1","action_id":"document.read","scope":"SELF","org_ids":[]}],"reason":"命中本人范围","request_id":"req-1"}`

## API-030 按行解析字段

`POST /v1/field-policies` · P08 · 服务 · 调用方 仓储字段适配器 · DB-027 · TEST-API-030

认证 bearer。必填头 —。JSON 正文 `decision_id object_ref usage=READ,WRITE,SORT,FILTER,EXPORT`。成功 200 `visible:*id masked:*id rejected:*id revision:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"decision_id":"sample1","object_ref":"doc1","usage":"READ"}`  
返回示例 `{"visible":["title"],"masked":["phone"],"rejected":["privateNote"],"revision":1,"request_id":"req-1"}`

## API-031 保存范围和字段

`POST /v1/policies/save` · P08 · 授权管理 · 调用方 PAGE-009 · DB-026、DB-027、DB-023 · TEST-API-031

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `role_id rules:*Scope fields:*Field mode=PREVIEW,APPLY expected_version:n reason:s`。成功 200 `version:n blocked:*id`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"role_id":"r1","rules":[{"policy_id":"pol1","action_id":"document.read","scope":"SELF","org_ids":[]}],"fields":[{"policy_id":"pol1","field":"title","usage":"READ","effect":"ALLOW","action_id":"document.read"}],"mode":"PREVIEW","expected_version":1,"reason":"调岗"}`  
返回示例 `{"version":1,"blocked":[],"request_id":"req-1"}`

## API-032 我的有效权限

`GET /v1/permissions/me` · P09 · 成员 · 调用方 PAGE-010、PAGE-026 · DB-028、DB-025 · TEST-API-032

认证 cookie。必填头 X-HH-Context。查询 `无`。成功 200 `actions:*id revision:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"actions":["sample1"],"revision":1,"request_id":"req-1"}`

## API-033 权限来源

`GET /v1/diagnostics` · P09 · 诊断 · 调用方 PAGE-011 · DB-028、DB-025 · TEST-API-033

认证 cookie。必填头 X-HH-Context。查询 `member_id action object_ref`。成功 200 `allowed:b reason:s sources:*id revision:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"member_id":"m1","action":"sample1","object_ref":"doc1"}`  
返回示例 `{"allowed":true,"reason":"命中有效授予","sources":["sample1"],"revision":1,"request_id":"req-1"}`

## API-034 审计检索

`GET /v1/audit` · P10 · 审计 · 调用方 PAGE-012 · DB-029 · TEST-API-034

认证 cookie。必填头 X-HH-Context。查询 `app_id? action? object_id? request_id? from:t? to:t? page:n? size:n? actor_id?`。成功 200 `items:*Audit total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"items":[{"request_id":"req-1","actor_id":"u1","object_id":"file1","action":"sample1","outcome":"SUCCESS","occurred_at":"2027-01-01T00:00:00Z","diff":"sample1","app_id":"A"}],"total":1,"request_id":"req-1"}`

## API-035 临时上传

`POST /v1/uploads` · P11 · 文件上传 · 调用方 PAGE-015、PAGE-018、PAGE-026 · DB-030 · TEST-API-035

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。多段表单 `file:bin`。成功 200 `object_id expires_at:t version:n`。失败 400、401、403、404、409、413、429、503 按总则解释。

请求示例 `{"file":"hello"}`  
返回示例 `{"object_id":"file1","expires_at":"2027-01-01T00:00:00Z","version":1,"request_id":"req-1"}`

## API-036 确认或解除引用

`POST /v1/references` · P11 · 文件管理 · 调用方 PAGE-015、PAGE-026 · DB-031、DB-030 · TEST-API-036

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `object_id owner_ref purpose action=BIND,UNBIND expected_version:n ref_id?`。成功 200 `ref_id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"object_id":"file1","owner_ref":"doc1","purpose":"view","action":"BIND","expected_version":1}`  
返回示例 `{"ref_id":"ref1","version":2,"request_id":"req-1"}`

## API-037 按引用下载

`GET /v1/downloads` · P11 · 文件下载 · 调用方 PAGE-015、PAGE-017、PAGE-018、PAGE-026 · DB-031、DB-030 · TEST-API-037

认证 cookie。必填头 X-HH-Context。查询 `ref_id purpose`。成功 200 `binary`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"ref_id":"ref1","purpose":"view"}`  
返回示例 `"hello"`

## API-038 字典批量读取

`GET /v1/dictionary` · S01 · 成员 · 调用方 PAGE-013、PAGE-026 · DB-033 · TEST-API-038

认证 cookie。必填头 X-HH-Context。查询 `app_id kind? codes:s? revision:n? page:n? size:n?`。成功 200 `items:*Item total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A"}`  
返回示例 `{"items":[{"app_id":"A","kind":"status","code":"item1","label":"已启用","ordinal":1,"enabled":true,"revision":1}],"total":1,"request_id":"req-1"}`

## API-039 发布字典条目

`POST /v1/dictionary/save` · S01 · 字典管理 · 调用方 PAGE-013 · DB-033 · TEST-API-039

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `item:Item expected_version:n action=UPSERT,DISABLE`。成功 200 `version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"item":{"app_id":"A","kind":"status","code":"item1","label":"已启用","ordinal":1,"enabled":true,"revision":1},"expected_version":1,"action":"UPSERT"}`  
返回示例 `{"version":2,"request_id":"req-1"}`

## API-040 当前参数与来源

`GET /v1/settings` · S02 · 配置读取 · 调用方 PAGE-014 · DB-034 · TEST-API-040

认证 cookie。必填头 X-HH-Context。查询 `app_id key`。成功 200 `value:s type source version:n history:*Pair`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","key":"name"}`  
返回示例 `{"value":"on","type":"STRING","source":"documents","version":1,"history":[{"key":"name","value":"on"}],"request_id":"req-1"}`

## API-041 参数变更及回退

`POST /v1/settings/change` · S02 · 配置管理 · 调用方 PAGE-014 · DB-034 · TEST-API-041

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `app_id key level=DEFAULT,TENANT,APP type=STRING,BOOL,INT value:s mode=PREVIEW,APPLY,RESTORE revision:n? expected_version:n`。成功 200 `version:n previous:s? next:s`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","key":"name","level":"DEFAULT","type":"STRING","value":"on","mode":"PREVIEW","expected_version":1}`  
返回示例 `{"version":1,"next":"on","request_id":"req-1"}`

## API-042 按规则取号

`POST /v1/numbers` · S03 · 服务 · 调用方 Java SDK · DB-036、DB-035 · TEST-API-042

认证 bearer。必填头 Idempotency-Key。JSON 正文 `app_id rule_id`。成功 200 `number period`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","rule_id":"rule1"}`  
返回示例 `{"number":"A-202701-001","period":"202701","request_id":"req-1"}`

## API-043 附件与清理预览

`GET /v1/files` · S04 · 文件管理 · 调用方 PAGE-015 · DB-030、DB-031、DB-032 · TEST-API-043

认证 cookie。必填头 X-HH-Context。查询 `mode=LIST,PREVIEW page:n? size:n?`。成功 200 `items:*File used:n reserved:n quota:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"mode":"LIST"}`  
返回示例 `{"items":[{"object_id":"file1","bytes":1,"mime":"text/plain","status":"BOUND","ref_count":1,"version":1,"ref_id":"ref1","owner_ref":"doc1","purpose":"view"}],"used":1,"reserved":0,"quota":1024,"total":1,"request_id":"req-1"}`

## API-044 审计保留预览

`GET /v1/retention/preview` · S05 · 审计 · 调用方 PAGE-012 · DB-029 · TEST-API-044

认证 cookie。必填头 X-HH-Context。查询 `before:t`。成功 200 `count:n frozen:n version:n days:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"before":"2027-01-01T00:00:00Z"}`  
返回示例 `{"count":1,"frozen":0,"version":1,"days":1,"request_id":"req-1"}`

## API-045 更新保留策略

`POST /v1/retention` · S05 · 审计管理 · 调用方 PAGE-012 · DB-057 · TEST-API-045

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `days:n freeze:b expected_version:n`。成功 200 `version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"days":1,"freeze":true,"expected_version":1}`  
返回示例 `{"version":2,"request_id":"req-1"}`

## API-046 提交任务

`POST /v1/jobs` · S06 · 服务 · 调用方 注册作业调用方 · DB-037 · TEST-API-046

认证 bearer。必填头 Idempotency-Key。JSON 正文 `handler payload_ref business_key`。成功 200 `job_id status`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"handler":"summary","payload_ref":"sample1","business_key":"sample1"}`  
返回示例 `{"job_id":"job1","status":"QUEUED","request_id":"req-1"}`

## API-047 查询任务与回执

`GET /v1/jobs` · S06 · 任务读取 · 调用方 PAGE-016、PAGE-017、PAGE-018 · DB-037 · TEST-API-047

认证 cookie。必填头 X-HH-Context。查询 `job_id? page:n? size:n?`。成功 200 `items:*Job total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"items":[{"job_id":"job1","status":"RUNNING","handler":"summary","generation":1,"owner_id":"team1","attempts":1,"version":1,"updated_at":"2027-01-01T00:00:00Z","created_at":"2027-01-01T00:00:00Z","lease_owner":"workerA","last_renewed":"2027-01-01T00:00:00Z"}],"total":1,"request_id":"req-1"}`

## API-048 请求取消

`POST /v1/jobs/cancel` · S06 · 任务运维 · 调用方 PAGE-016 · DB-037 · TEST-API-048

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `job_id generation:n expected_version:n reason:s`。成功 200 `status version:n generation:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"job_id":"job1","generation":1,"expected_version":1,"reason":"调岗"}`  
返回示例 `{"status":"CANCEL_REQUESTED","version":2,"generation":1,"request_id":"req-1"}`

## API-049 计划及执行历史

`GET /v1/schedules` · S07 · 任务运维 · 调用方 PAGE-016 · DB-038、DB-037 · TEST-API-049

认证 cookie。必填头 X-HH-Context。查询 `schedule_id? page:n? size:n?`。成功 200 `plans:*Plan jobs:*Job version:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"plans":[{"schedule_id":"plan1","handler":"summary","expression":"0 9 * * *","zone":"UTC","missed":"SKIP","status":"ACTIVE","version":1,"kind":"PERIODIC"}],"jobs":[{"job_id":"job1","status":"RUNNING","handler":"summary","generation":1,"owner_id":"team1","attempts":1,"version":1,"updated_at":"2027-01-01T00:00:00Z","created_at":"2027-01-01T00:00:00Z","lease_owner":"workerA","last_renewed":"2027-01-01T00:00:00Z"}],"version":1,"total":1,"request_id":"req-1"}`

## API-050 调度控制

`POST /v1/schedules/update` · S07 · 任务运维 · 调用方 PAGE-016 · DB-038 · TEST-API-050

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `plan:Plan action=SAVE,PAUSE,RESUME,TRIGGER expected_version:n`。成功 200 `status version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"plan":{"schedule_id":"plan1","handler":"summary","expression":"0 9 * * *","zone":"UTC","missed":"SKIP","status":"ACTIVE","version":1,"kind":"PERIODIC"},"action":"SAVE","expected_version":1}`  
返回示例 `{"status":"ACTIVE","version":2,"request_id":"req-1"}`

## API-051 受限导出

`POST /v1/exports` · S08 · 导出 · 调用方 PAGE-017 · DB-039、DB-037 · TEST-API-051

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `source fields:*id filter_ref`。成功 200 `job_id status`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"source":"documents","fields":["title"],"filter_ref":"filter1"}`  
返回示例 `{"job_id":"job1","status":"QUEUED","request_id":"req-1"}`

## API-052 重验导出结果

`GET /v1/exports/result` · S08 · 导出 · 调用方 PAGE-017 · DB-039、DB-031 · TEST-API-052

认证 cookie。必填头 X-HH-Context。查询 `job_id`。成功 200 `status ref_id?`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"job_id":"job1"}`  
返回示例 `{"status":"READY","request_id":"req-1","ref_id":"ref1"}`

## API-053 读取模板

`GET /v1/imports/template` · S09 · 导入 · 调用方 PAGE-018 · — · TEST-API-053

认证 cookie。必填头 X-HH-Context。查询 `source`。成功 200 `version:n columns:*id`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"source":"documents"}`  
返回示例 `{"version":1,"columns":["sample1"],"request_id":"req-1"}`

## API-054 试校验

`POST /v1/imports/validate` · S09 · 导入 · 调用方 PAGE-018 · DB-040 · TEST-API-054

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `file_ref template_ver:n source`。成功 200 `batch_id errors:n error_ref? version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"file_ref":"sample1","template_ver":1,"source":"documents"}`  
返回示例 `{"batch_id":"sample1","errors":0,"version":1,"request_id":"req-1"}`

## API-055 确认整批提交

`POST /v1/imports/confirm` · S09 · 导入 · 调用方 PAGE-018 · DB-040 · TEST-API-055

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `batch_id expected_version:n`。成功 200 `job_id status`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"batch_id":"sample1","expected_version":1}`  
返回示例 `{"job_id":"job1","status":"QUEUED","request_id":"req-1"}`

## API-056 模板列表

`GET /v1/templates` · M02 · 模板管理 · 调用方 PAGE-019 · DB-042 · TEST-API-056

认证 cookie。必填头 X-HH-Context。查询 `code? page:n? size:n?`。成功 200 `items:*Template total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"items":[{"code":"item1","revision":1,"variables":["name"],"body":"你好，{name}","id":"sample1"}],"total":1,"request_id":"req-1"}`

## API-057 发布模板

`POST /v1/templates/save` · M02 · 模板管理 · 调用方 PAGE-019 · DB-042 · TEST-API-057

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `template:Template expected_version:n`。成功 200 `version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"template":{"code":"item1","revision":1,"variables":["name"],"body":"你好，{name}","id":"sample1"},"expected_version":1}`  
返回示例 `{"version":2,"request_id":"req-1"}`

## API-058 投递站内信

`POST /v1/messages/send` · M02 · 服务 · 调用方 消息事件适配器 · DB-043、DB-042 · TEST-API-058

认证 bearer。必填头 Idempotency-Key。JSON 正文 `template_id recipients:*id variables:*Pair event_id`。成功 200 `accepted:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"template_id":"tpl1","recipients":["sample1"],"variables":[{"key":"name","value":"on"}],"event_id":"ev1"}`  
返回示例 `{"accepted":1,"request_id":"req-1"}`

## API-059 收件箱补读

`GET /v1/messages` · M02 · 成员 · 调用方 PAGE-020 · DB-043 · TEST-API-059

认证 cookie。必填头 X-HH-Context。查询 `after:n? page:n? size:n?`。成功 200 `items:*Message unread:n cursor:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"items":[{"id":"sample1","summary":"有一项新待办","seq":1,"read":false}],"unread":1,"cursor":1,"total":1,"request_id":"req-1"}`

## API-060 标记已读

`POST /v1/messages/read` · M02 · 成员 · 调用方 PAGE-020 · DB-043 · TEST-API-060

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `message_id`。成功 200 `unread:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"message_id":"sample1"}`  
返回示例 `{"unread":0,"request_id":"req-1"}`

## API-061 通知游标

`GET /v1/stream` · M03 · 成员 · 调用方 PAGE-020 · DB-043 · TEST-API-061

认证 cookie。必填头 X-HH-Context。查询 `after:n?`。成功 200 `sse`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `"data: {\"seq\":1}\n\n"`

## API-062 定义版本

`GET /v1/definitions` · M04 · 流程管理 · 调用方 PAGE-021 · DB-044 · TEST-API-062

认证 cookie。必填头 X-HH-Context。查询 `code? page:n? size:n?`。成功 200 `items:*Definition affected:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"items":[{"id":"sample1","code":"item1","revision":1,"steps":[{"ordinal":1,"type":"MEMBER","assignee_id":"sample1"}],"status":"PUBLISHED","version":1}],"affected":1,"total":1,"request_id":"req-1"}`

## API-063 草稿发布或停用

`POST /v1/definitions/change` · M04 · 流程管理 · 调用方 PAGE-021 · DB-044 · TEST-API-063

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `definition:Definition action=DRAFT,PUBLISH,DISABLE expected_version:n`。成功 200 `version:n status`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"definition":{"id":"sample1","code":"item1","revision":1,"steps":[{"ordinal":1,"type":"MEMBER","assignee_id":"sample1"}],"status":"DRAFT","version":1},"action":"DRAFT","expected_version":1}`  
返回示例 `{"version":2,"status":"DRAFT","request_id":"req-1"}`

## API-064 按版本发起

`POST /v1/approvals/start` · M05 · 申请 · 调用方 受权申请入口与 M07 测试端 · DB-045、DB-046 · TEST-API-064

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `definition_id object_ref business_key`。成功 200 `instance_id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"definition_id":"def1","object_ref":"doc1","business_key":"sample1"}`  
返回示例 `{"instance_id":"approval1","version":1,"request_id":"req-1"}`

## API-065 本人申请及待办

`GET /v1/approvals` · M05 · 成员 · 调用方 PAGE-022 · DB-045、DB-046 · TEST-API-065

认证 cookie。必填头 X-HH-Context。查询 `view=TODO,MINE page:n? size:n?`。成功 200 `items:*Approval total_pending:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"view":"TODO"}`  
返回示例 `{"items":[{"instance_id":"approval1","definition_id":"def1","object_ref":"doc1","step":1,"status":"ACTIVE","version":1,"definition_version":1}],"total_pending":1,"total":1,"request_id":"req-1"}`

## API-066 审批历史

`GET /v1/approvals/history` · M05 · 参与者 · 调用方 PAGE-022 · DB-045、DB-047 · TEST-API-066

认证 cookie。必填头 X-HH-Context。查询 `instance_id`。成功 200 `steps:*History actions:*id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"instance_id":"approval1"}`  
返回示例 `{"steps":[{"step":1,"action":"sample1","actor_id":"u1","occurred_at":"2027-01-01T00:00:00Z","seq":1}],"actions":["APPROVE","REJECT"],"version":1,"request_id":"req-1"}`

## API-067 办理当前节点

`POST /v1/approvals/act` · M05 · 参与者 · 调用方 PAGE-022 · DB-046、DB-045、DB-047 · TEST-API-067

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `instance_id step:n action=APPROVE,REJECT,WITHDRAW reason:s expected_version:n`。成功 200 `status step:n version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"instance_id":"approval1","step":1,"action":"APPROVE","reason":"材料齐全","expected_version":1}`  
返回示例 `{"status":"APPROVED","step":1,"version":2,"request_id":"req-1"}`

## API-068 公开能力查询

`GET /v1/catalog` · R01 · 服务 · 调用方 目录校验器 · DB-048 · TEST-API-068

认证 bearer。必填头 —。查询 `app_id code? page:n? size:n?`。成功 200 `items:*Capability total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A"}`  
返回示例 `{"items":[{"code":"item1","semver":"1.0.0","status":"ACTIVE","contract_ref":"ref1","dependencies":["sample1"],"app_id":"A","visibility":"INTERNAL"}],"total":1,"request_id":"req-1"}`

## API-069 单能力只读

`GET /v1/open/capability` · R02 · 机器 · 调用方 独立机器客户端 · DB-049、DB-048 · TEST-API-069

认证 bearer。必填头 —。查询 `app_id code`。成功 200 `capability:Capability`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","code":"item1"}`  
返回示例 `{"capability":{"code":"item1","semver":"1.0.0","status":"ACTIVE","contract_ref":"ref1","dependencies":["sample1"],"app_id":"A","visibility":"INTERNAL"},"request_id":"req-1"}`

## API-070 登记版本对象

`POST /v1/registry` · V01 · 发布集成 · 调用方 制品登记器 · DB-050 · TEST-API-070

认证 bearer。必填头 Idempotency-Key。JSON 正文 `kind name semver digest source owner_id`。成功 200 `artifact_id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"kind":"SDK","name":"message-sdk","semver":"1.0.0","digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","source":"documents","owner_id":"team1"}`  
返回示例 `{"artifact_id":"sample1","version":1,"request_id":"req-1"}`

## API-071 导入声明

`POST /v1/declarations` · V02 · 发布集成 · 调用方 声明导入器 · DB-051 · TEST-API-071

认证 bearer。必填头 Idempotency-Key。JSON 正文 `app_id env revision_id owner_id baseline capabilities:*id`。成功 200 `id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","env":"test","revision_id":"rev1","owner_id":"team1","baseline":"1.0.0","capabilities":["messages.bulk"]}`  
返回示例 `{"id":"sample1","version":1,"request_id":"req-1"}`

## API-072 登记构建

`POST /v1/builds` · V02 · 发布集成 · 调用方 CI · DB-052 · TEST-API-072

认证 bearer。必填头 Idempotency-Key。JSON 正文 `app_id revision_id digest resolved:*Pair evidence_ref`。成功 200 `id version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","revision_id":"rev1","digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","resolved":[{"key":"name","value":"on"}],"evidence_ref":"sample1"}`  
返回示例 `{"id":"sample1","version":1,"request_id":"req-1"}`

## API-073 写入部署回执

`POST /v1/receipts` · V02 · 发布集成 · 调用方 部署核验器 · DB-053 · TEST-API-073

认证 bearer。必填头 Idempotency-Key。JSON 正文 `receipt:Receipt`。成功 200 `id status`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"receipt":{"app_id":"A","env":"test","batch":"batch1","digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","config_ver":"cfg1","migration":"V1","traffic":1,"healthy":true,"observed_at":"2027-01-01T00:00:00Z"}}`  
返回示例 `{"id":"sample1","status":"RECORDED","request_id":"req-1"}`

## API-074 跟踪补扫

`POST /v1/upgrades/reconcile` · V03 · 发布集成 · 调用方 周期补扫器 · DB-054 · TEST-API-074

认证 bearer。必填头 Idempotency-Key。JSON 正文 `release_id app_id env target`。成功 200 `upgrade_id status`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"release_id":"sample1","app_id":"A","env":"test","target":"2.0.0"}`  
返回示例 `{"upgrade_id":"sample1","status":"PENDING","request_id":"req-1"}`

## API-075 候选兼容判定

`POST /v1/compatibility` · V04 · 发布集成 · 调用方 发布预检器 · DB-055、DB-056 · TEST-API-075

认证 bearer。必填头 Idempotency-Key。JSON 正文 `app_id env candidate rule_ver:n`。成功 200 `decision reason:s evidence_ref`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","env":"test","candidate":"sample1","rule_ver":1}`  
返回示例 `{"decision":"ALLOW","reason":"已验证兼容组合","evidence_ref":"sample1","request_id":"req-1"}`

## API-076 接入清单

`GET /v1/versions` · V05 · 版本查询 · 调用方 PAGE-023 · DB-051 · TEST-API-076

认证 cookie。必填头 X-HH-Context。查询 `app_id? env? owner_id? capability? status? page:n? size:n?`。成功 200 `items:*Target unknown:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{}`  
返回示例 `{"items":[{"app_id":"A","env":"test","baseline":"1.0.0","owner_id":"team1","capabilities":["messages.bulk"],"revision_id":"rev1","status":"MIXED"}],"unknown":0,"total":1,"request_id":"req-1"}`

## API-077 三方核对

`GET /v1/versions/detail` · V05 · 版本查询 · 调用方 PAGE-024 · DB-051、DB-052、DB-053 · TEST-API-077

认证 cookie。必填头 X-HH-Context。查询 `app_id env`。成功 200 `targets:*Target builds:*Build batches:*Receipt confidence`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","env":"test"}`  
返回示例 `{"targets":[{"app_id":"A","env":"test","baseline":"1.0.0","owner_id":"team1","capabilities":["messages.bulk"],"revision_id":"rev1","status":"VERIFIED"}],"builds":[{"digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","revision_id":"rev1","resolved":[{"key":"name","value":"on"}],"evidence_ref":"sample1","built_at":"2027-01-01T00:00:00Z"}],"batches":[{"app_id":"A","env":"test","batch":"batch1","digest":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","config_ver":"cfg1","migration":"V1","traffic":1,"healthy":true,"observed_at":"2027-01-01T00:00:00Z"}],"confidence":"VERIFIED","request_id":"req-1"}`

## API-078 升级跟踪

`GET /v1/versions/upgrades` · V05 · 版本查询 · 调用方 PAGE-025 · DB-054、DB-056 · TEST-API-078

认证 cookie。必填头 X-HH-Context。查询 `app_id env status? overdue:b? page:n? size:n?`。成功 200 `items:*Upgrade pending:n total:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","env":"test"}`  
返回示例 `{"items":[{"upgrade_id":"sample1","status":"BLOCKED","decision":"BLOCK","rule_id":"rule1","owner_id":"team1","reason":"旧版批量能力已到强制期限","target":"2.0.0","affected":["messages.bulk"],"deadline":"2027-01-02T00:00:00Z","evidence_ref":"proof1"}],"pending":1,"total":1,"request_id":"req-1"}`

## API-079 按原键查证

`GET /v1/operations` · P06 · 服务 · 调用方 Java SDK · DB-003 · TEST-API-079

认证 bearer。必填头 —。查询 `action idem_key`。成功 200 `status result_ref? reason_code?`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"action":"sample1","idem_key":"sample1"}`  
返回示例 `{"status":"APPLIED","request_id":"req-1","result_ref":"op1"}`

## API-080 迁移导出清理预检

`GET /v1/tenants/preflight` · P03 · 平台 · 调用方 PAGE-005 · DB-006 · TEST-API-080

认证 cookie。必填头 —。查询 `tenant_id action=EXPORT,MOVE,CLEAN`。成功 200 `plan_ref blockers:*id`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"tenant_id":"T1","action":"EXPORT"}`  
返回示例 `{"plan_ref":"sample1","blockers":[],"request_id":"req-1"}`

## API-081 维护成员组

`POST /v1/groups` · P05 · 授权管理 · 调用方 PAGE-009 · DB-024 · TEST-API-081

认证 cookie。必填头 X-HH-Context、X-CSRF-Token、Idempotency-Key。JSON 正文 `group_id members:*id expected_version:n`。成功 200 `version:n group_id`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"group_id":"sample1","members":["sample1"],"expected_version":1}`  
返回示例 `{"version":2,"group_id":"sample1","request_id":"req-1"}`

## API-082 可选池与签发方

`GET /v1/pools` · P15 · 接入管理 · 调用方 PAGE-007 · DB-004 · TEST-API-082

认证 cookie。必填头 X-HH-Context。查询 `app_id`。成功 200 `items:*Pool`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A"}`  
返回示例 `{"items":[{"pool_id":"P","issuer":"https://id.example.invalid/P"}],"request_id":"req-1"}`

## API-083 主题读回

`GET /v1/themes` · P12 · 接入管理 · 调用方 PAGE-007 · DB-016 · TEST-API-083

认证 cookie。必填头 X-HH-Context。查询 `entry_id`。成功 200 `brand_id login_mode theme_version? login_entry_url? fallback_mode layout logo_ref primary:s copy:s version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"entry_id":"webA"}`  
返回示例 `{"brand_id":"brandA","layout":"default","logo_ref":"brandA-logo","primary":"#245BE7","copy":"企业工作台","version":1,"request_id":"req-1","login_mode":"THEME","theme_version":"brandA-v1","fallback_mode":"DEFAULT"}`

## API-084 读取范围与字段

`GET /v1/policies` · P08 · 授权管理 · 调用方 PAGE-009 · DB-026、DB-027 · TEST-API-084

认证 cookie。必填头 X-HH-Context。查询 `role_id`。成功 200 `rules:*Scope fields:*Field version:n actions:*Resource`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"role_id":"r1"}`  
返回示例 `{"rules":[{"policy_id":"pol1","action_id":"document.read","scope":"SELF","org_ids":[]}],"fields":[{"policy_id":"pol1","field":"title","usage":"READ","effect":"ALLOW","action_id":"document.read"}],"version":1,"actions":[{"resource_id":"docList","name":"研发组","kind":"MENU","enabled":true}],"request_id":"req-1"}`

## API-085 登记服务身份

`POST /v1/service-clients` · H10 · 平台 · 调用方 PAGE-007 · DB-021 · TEST-API-085

认证 cookie。必填头 X-CSRF-Token、Idempotency-Key。JSON 正文 `app_id client_id audience scopes:*id secret_ref expected_version:n`。成功 200 `version:n`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"app_id":"A","client_id":"c1","audience":"hh-api","scopes":["openid"],"secret_ref":"sample1","expected_version":1}`  
返回示例 `{"version":2,"request_id":"req-1"}`

## API-086 本人写入查证

APPLIED 必返 result_ref，FAILED 必返 reason_code，其余状态见 V3.3.2 契约专题。

RESOURCE_SYNC_APPLY 必验接入管理权、原主体、分区与入口，返回 PROCESSING、APPLIED、FAILED、UNKNOWN 或 EXPIRED。

`GET /v1/results` · P06 · 成员 · 调用方 PAGE-003、PAGE-008、PAGE-016、PAGE-022、PAGE-009 · DB-003 · TEST-API-086

认证 cookie。必填头 X-HH-Context。查询 `action idem_key`。成功 200 `status result_ref? reason_code?`。失败 400、401、403、404、409、429、503 按总则解释。

请求示例 `{"action":"sample1","idem_key":"sample1"}`  
返回示例 `{"status":"APPLIED","request_id":"req-1","result_ref":"op1"}`

角色提交以 ROLE_SAVE_APPLY 及原键查证。仅 APPLIED 返回 result_ref，仅 FAILED 返回 reason_code，其他状态均禁止这两字段。

## V3.2 实施边界

首期由 hh-server 统一装配八个独立模块。六个运行平台及独立发布治理的入口、数据归属、认证端点和验收以[模块化单体与认证契约](V3.2模块化单体与认证契约.md)为准。

API-025 与 API-083 双向约束见模块化单体契约。THEME 要求 theme_version，CUSTOM 要求严格匹配登记的 login_entry_url，fallback_mode 固定 DEFAULT。P04 核准入口，P12 校验并读回版本。
