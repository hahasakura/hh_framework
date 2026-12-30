# 模块与工作区清单格式 v1.0

TASK-F06 定义 `platform.yaml`、`hh-module.json`、`workspace.yaml`、`workspace.lock.json` 的版本化格式。本文是格式定义与错误定位表；JSON Schema 位于 `engineering/schemas/`，正反例位于 `engineering/fixtures/manifests/`，只读校验入口为 `python -B engineering/checks/F06/check.py`。

## 版本规则

- 四类清单的 `schemaVersion` 固定为 `1.0`；主版本不兼容时直接拒绝，并以 `UNSUPPORTED_SCHEMA_VERSION` 定位到 `$.schemaVersion`。
- 能力版本、模块版本与契约版本使用语义化版本 `MAJOR.MINOR.PATCH`；能力引用与锁定版本不一致时拒绝。
- 新增必填字段必须提升主版本；旧包继续消费旧版本配置。F05 公开运行配置 Schema 在 `foundation/web/core/schema/runtime-config.schema.json` 唯一维护，本卡仅登记引用与摘要，不复制第二份定义。

## 清单职责

| 清单 | 维护者 | 内容 |
| --- | --- | --- |
| `platform.yaml` | 接入方 | `appId`、产品、入口、能力引用、IAM、公开契约、F05 运行配置引用、部署、测试、可写目录、制品摘要、目标基线、规则版本 |
| `hh-module.json` | 模块/应用维护人 | `moduleId`、`semver`、责任人、唯一维护 `paths`、`sources`、统一能力登记项、单源资源树、接口分类、动作及审计策略、迁移归属与方言需求、测试、可写目录与制品摘要 |
| `workspace.yaml` | 工作区维护人 | 应用与模块索引、显式 `inputs` 输入清单、允许修改的 `allowedWritePaths`、框架与模板目标版本 |
| `workspace.lock.json` | 生成器/离线组装 | 框架、模板、契约版本与摘要，输入清单与模块摘要，能力锁定索引，F05 运行配置引用，制品摘要 |

### 统一能力登记项

每个 `capabilities[]` 项必须声明：`id`、`version`、`owner`、`delivery`（`API`、`SDK`、`STARTER`、`UI`、`SERVER` 五个布尔交付适用面）、`contract`（公开契约类型、路径、版本、摘要）、`authorization`（动作与数据范围）、`errors`（错误码及可重试性）、`idempotency`（幂等模式与语义）、`timeoutMs`、`optionalDependencies`、`compatibilitySamples`、`health`。纯 API 能力可声明 `delivery.UI=false` 且不提供 UI 资源/制品。

### 单源资源树与接口

- `resources[]` 按 `MENU -> PAGE -> FEATURE` 组织，每个 `resourceId` 只允许出现一次，`parentId` 必须为空或指向同模块已声明资源，禁止目录环。
- `interfaces[]` 区分 `PUBLIC_PROTOCOL`、`USER_OPERATION`、`INTERNAL_CAPABILITY`、`OPEN_CAPABILITY`，并用 `protocol: HTTP | INTERNAL_PORT` 分开登记协议端点与内部端口；HTTP 接口按规范化后的方法与路径唯一。
- `actions[]` 的 `source` 必须列入模块 `sources` 且在模块 `paths` 内；带副作用的动作 `kind: SIDE_EFFECT` 必须声明审计策略（`mode`、`owner`、`resource`、按需 `fields`），其能力必须提供非空幂等 `semantics`；存在 UI 资源或 `delivery.UI=true` 时至少有一个 `primary: true` 主动作。
- 迁移归属记录 `owner`、`directory`、`historyTable` 与 `requiredDialect`（首期仅 `postgresql`，含最低版本、驱动与模式）；同一归属内脚本版本不可重复。

## 错误定位表

路径使用 `$` JSONPath 风格；列表从 0 开始。每项拒绝都只读，不产生清单或工作区写入。

| 错误码 | 定位路径 | 触发条件 | 代表夹具/用例 |
| --- | --- | --- | --- |
| `UNSUPPORTED_SCHEMA_VERSION` | `$.schemaVersion` | 清单主版本不是 `1.0` | `invalid-unknown-version.json` |
| `DUPLICATE_ENTRY` | `$.entries[i].entryId` / `.path` | 重复入口标识或重复类型+路径 | `invalid-duplicate-entry.yaml` |
| `MISSING_RESOURCE` | `$.sources[i]`、`*.contract.ref`、`*.manifest`、`$.inputs[i]` | 引用文件或输入不存在 | `invalid-missing-resource.json` |
| `ABSOLUTE_PATH` | 对应路径字段 | 使用绝对路径、盘符或反斜杠 | `invalid-absolute-path.json` |
| `OUT_OF_BOUNDS_REFERENCE` | 对应路径字段 | `..` 遍历、外域 URL 或越过模块 `paths` | `invalid-out-of-bounds.json` |
| `UNDECLARED_PATH` | `$.sources[i]`、`$.writableDirs[i]`、`$.migrations.directory` | 路径未在模块 `paths` 声明 | 路径校验用例 |
| `PLAINTEXT_CREDENTIAL` | 凭据字段或值所在路径 | 字段名疑似凭据，或值命中私钥、云密钥、带口令连接串等明文模式 | `invalid-credentials.json` |
| `DEPENDENCY_CYCLE` | `$.modules[i].manifest` | 能力可选依赖形成模块依赖环 | `invalid-workspace-cycle.yaml` |
| `CAPABILITY_VERSION_MISMATCH` | `*.capabilities[i].version`、可选依赖版本 | 接入声明或可选依赖引用的能力版本与登记/锁定版本不一致 | `invalid-workspace-capability-version.yaml` |
| `DUPLICATE_CAPABILITY` | `$.capabilities[i].id` | 同一清单或工作区内能力标识重复 | 重复能力用例 |
| `OWNER_MISSING` | `*.owner`、`$.capabilities[i].owner` | 清单、模块或能力缺少责任人 | `invalid-missing-owner.json` |
| `WRITE_IDEMPOTENCY_MISSING` | `$.capabilities[i].idempotency.semantics` | `SIDE_EFFECT` 动作对应的能力缺少非空幂等语义 | `invalid-missing-idempotency.json` |
| `WRITE_IDEMPOTENCY_INVALID` | `$.capabilities[i].idempotency.mode` | 带副作用能力错误标注 `READ_ONLY` | 幂等负例 |
| `MISSING_SOURCE` | `$.sources`、`$.interfaces[i].source`、`$.actions[i].source` | 模块或接口/动作缺少来源声明 | `invalid-missing-source.json` |
| `UNDECLARED_SOURCE` | `*.interfaces[i].source`、`*.actions[i].source` | 来源路径未列入模块 `sources` | 来源校验用例 |
| `PRIMARY_ACTION_MISSING` | `$.actions` | 含 UI 资源/交付但无 `primary: true` 主动作 | `invalid-missing-primary.json` |
| `RESOURCE_CYCLE` | `$.resources[i].parentId` | 单源资源树目录环 | `invalid-resource-cycle.json` |
| `UNDECLARED_RESOURCE_PARENT` | `$.resources[i].parentId` | 资源父节点未声明 | 资源树用例 |
| `DUPLICATE_RESOURCE` | `$.resources[i].resourceId` | 同一资源标识重复登记 | 资源树用例 |
| `DUPLICATE_METHOD_PATH` | `$.interfaces[i].path` | HTTP 方法与规范化路径重复（折叠重复 `/`、去尾 `/`） | `invalid-duplicate-method-path.json` |
| `UNDECLARED_INTERNAL_INTERFACE` | `$.actions[i].internalInterfaceId` | 动作引用的内部端口未声明或不是 `INTERNAL_PORT` | `invalid-undeclared-internal.json` |
| `UNDECLARED_INTERFACE` | `$.actions[i].interfaceId` | 动作引用的接口未声明 | 接口引用用例 |
| `WRITE_AUDIT_POLICY_MISSING` | `$.actions[i].audit` / `.audit.mode` | 写操作缺少审计策略或模式非法 | `invalid-write-no-audit.json` |
| `AUDIT_OWNER_MISSING` / `AUDIT_RESOURCE_MISSING` / `AUDIT_FIELDS_MISSING` | `$.actions[i].audit.*` | 审计策略缺少责任人、资源或白名单字段 | 审计策略用例 |
| `CONTRACT_DIGEST_MISMATCH` | `*.contract.digest`、`$.contracts[i].digest` | 公开契约文件实际摘要与声明不一致 | 契约摘要用例 |
| `RUNTIME_CONFIG_REFERENCE_INVALID` | `*.schemaRef` / `.schemaId` / `.schemaVersion` | 运行配置引用未指向 F05 唯一 Schema 或标识/版本不符 | 运行配置引用用例 |
| `RUNTIME_CONFIG_DIGEST_MISMATCH` | `*.digest` | 运行配置摘要与 F05 Schema 实际字节不一致 | `invalid-runtime-digest.yaml` |
| `DUPLICATE_RUNTIME_CONFIG_SCHEMA` | `*.schemaRef` | 仓库出现第二份 `$id=urn:hh:web:runtime-config:1.0` 定义 | EC331 临时副本用例 |
| `PATH_OVERLAP` | `$.modules[i].manifest` | 两个模块声明相同或互相包含的维护路径 | 工作区用例 |
| `UNDECLARED_INPUT` | `$.apps[i].manifest` / `$.modules[i].manifest` | 引用清单未列入显式 `inputs` | 显式输入用例 |
| `WRITABLE_PATH_NOT_ALLOWED` | `modules[id].writableDirs[i]` | 模块可写目录越出 `allowedWritePaths` | 工作区用例 |
| `LOCK_DIGEST_MISMATCH` | `$.inputs[i].digest` / `$.modules[i].digest` | 锁中摘要与实际清单字节不符 | 工作区锁用例 |
| `LOCK_WORKSPACE_MISMATCH` / `LOCK_MODULE_MISMATCH` / `LOCK_CAPABILITY_MISMATCH` | 对应锁字段 | 锁与工作区、模块或能力索引不一致 | 工作区锁用例 |
| `RUNTIME_CONFIG_REF_MISMATCH` | `$.runtimeConfig` | 接入声明与工作区锁引用的运行配置不一致 | 工作区锁用例 |
| `PLAN_WINDOW_MISSING` | `$.observation.windowSeconds` | 验证计划缺少有效观察窗口 | `invalid-plan-missing-window.json` |
| `PLAN_UNIT_MISSING` | `$.metrics[i].unit` | 验证指标缺少单位 | `invalid-plan-missing-unit.json` |
| `PLAN_SOURCE_MISSING` | `$.metrics[i].source`、探针/场景/告警 `.source` | 指标或观测来源缺失 | `invalid-plan-missing-source.json` |
| `PLAN_RECOVERY_MISSING` | `$.recoveryPath` | 缺少恢复路径、负责人或步骤 | `invalid-plan-missing-recovery.json` |
| `SCHEMA_*` | 由 JSON Schema 错误路径生成 | 类型、必填、枚举、模式、唯一性等格式层错误 | 各格式正反例 |

## 显式输入与只读约束

- `workspace.yaml` 只读取 `inputs[]` 列出的清单；未列入的夹具文件（如 `module-unlisted.json`）不会被隐式发现。
- 校验入口只读：运行前后夹具与源码摘要不变；拒绝不产生意图外写入。`workspace.lock.json` 的摘要按实际文件字节计算。
- 运行 `python -B engineering/checks/F06/check.py` 执行全部正反例；`python engineering/verify.py F06` 在 F02 未覆盖该卡前按统一入口返回 2，不影响本卡 check 的本地复核。