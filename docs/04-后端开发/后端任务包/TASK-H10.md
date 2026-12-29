# TASK-H10 实现独立机器身份与最小范围

## 1. 任务基本信息

TASK-H10 · REQ-106 · V0.3 · BC-002 · P0 · R3 · 推荐 L3，决策与复核分别由身份负责人和独立安全复核人承担，均独立于执行人。

## 2. 任务目标

实现 API-085 与客户端凭据授权，登记受众、范围、到期、密钥引用和撤销版本。禁用交互登录和用户代理。将机密调用方与受众、能力、动作及撤销代次绑定，服务端从可信登记确定调用范围。

## 3. 前置条件

H07、P06 已签收。定义摘要为 `eaf4edcc4602cbc132412ff61b8db6c056cbb18b96b733e5c481fcb6e00be036`。在根目录核对 check、ready、prompt H10 与领取身份、时间和 claim_id，缺项即停。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

- docs/plan/03.md 中 H10 及直接上游签收结论
- docs/03-系统架构/V3.2模块化单体与认证契约.md 的相关边界与测试
- docs/03-系统架构/数据库设计.md 和 docs/03-系统架构/API接口契约.md 的关联项
- docs/07-测试与验收/需求追踪矩阵.md 与 docs/07-测试与验收/测试用例.md 的 REQ-106
- docs/plan/v3-acceptance.md 的本卡场景及 docs/08-Agent执行规范/Agent总执行规范.md

- docs/03-系统架构/V3.3工程能力增强.md 的 H10 所属专题及 docs/06-执行计划/V3.3任务分解.md 的 H10 行。

## 5. 文件修改范围

仅允许 `platform/identity/service-accounts/`、`engineering/checks/H10/`。首个实现入口 `platform/identity/service-accounts/src/main/java/hh/serviceaccounts/application/ServiceAccounts.java`，增改、重命名两端逐项 scope。已有文件先核对他人修改，冲突暂停。

## 6. 已确定的技术方案

实现 API-085 与客户端凭据授权，登记受众、范围、到期、密钥引用和撤销版本。禁用交互登录和用户代理。将机密调用方与受众、能力、动作及撤销代次绑定，服务端从可信登记确定调用范围。 仅在所属服务和聚合内写入。事务与迁移独立，消费端通过公开接口调用，PostgreSQL 保存权威状态。

## 7. 详细执行步骤

1. 先按第 13 节逐项编写失败测试，记录双池、两租户及不同权限的初态。
2. 实现本卡端口，先跑首条用例，再验证授权失败和幂等重试。只为本卡持有的表新增向前迁移。
3. 将机密调用方与受众、能力、动作及撤销代次绑定，服务端从可信登记确定调用范围。在本卡授权范围内实现下列新增验收，正反例分别记录输入、实际差异和退出码。
4. 在 engineering/checks/H10/check.py 汇总逐项真实结果。登记、轮换、范围及撤销记录。

## 8. 输入输出契约

REQ-106 | H10 | — | — | API-085 | DB-021。遵循第 4 节端口、受众、错误与回执约束。引用不扩大写权限。

## 9. 业务规则

按池、主体与用途校验。仅机密机器客户端可获取登记范围的服务令牌，用户令牌不可替代服务身份。

## 10. 异常与边界条件

轮换和停用跨副本生效，旧凭据与错误受众被拒，不能打开用户管理页面。 超时先读回，拒绝不能产生未授权状态变化，缺环境禁止以模拟冒充实测。

## 11. 禁止事项

不修改上游、已执行迁移、进度、基线与其他检查器，不输出秘密，不自签收。禁止引入第三方认证服务器。

## 12. 自检步骤

~~~powershell
python docs/plan/plan.py scope H10 platform/identity/service-accounts/src/main/java/hh/serviceaccounts/application/ServiceAccounts.java engineering/checks/H10/check.py
python engineering/verify.py H10
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template H10
~~~

涉及页面另跑 pnpm -r typecheck、lint、test、build 与三视口键盘回归。数据库核对空库和升级。零测试、漏测、非零退出或签名缺失均不可通过。

## 13. 验收清单

- [ ] AC01 · TEST-106-AC01 仅机密机器客户端可获取登记范围的服务令牌，用户令牌不可替代服务身份。
- [ ] AC02 · TEST-106-AC02 轮换和停用跨副本生效，旧凭据与错误受众被拒，不能打开用户管理页面。
- [ ] AC03 · TEST-106-AC03 同一服务身份允许登记动作，改受众、超范围或停用后均拒绝。用户凭据不能替代机器凭据。

关联专项 TEST-106-AC01、TEST-106-AC02、TEST-106-AC03、TEST-API-085、TEST-OI07。登记、轮换、范围及撤销记录。

- [ ] OI07 POST /oauth2/token。已登记服务端 client_credentials，受众和范围最小化，仅返回服务访问令牌。非机器客户端或越权 scope 拒绝。独立记录版本、状态差异和脱敏证据。

## 14. 失败处理

保留脱敏现场。仅修复本卡范围，冲突按异常规范报告 BLOCKED。重跑失败、关联正例及恢复场景。

## 15. 交付报告

按统一模板报告实际差异、命令、用例数、退出码、风险和未验证项。在 .hh-evidence/H10/ 提交 result.json、report.md、tests.json，独立方核对源码快照与 run.sig、approval.sig。仅维护人登记，禁止自行继续下一卡。
