# TASK-H06 实现认证表单与授权码协议

## 1. 任务基本信息

TASK-H06 · REQ-102 · V0.2 · BC-002 · P0 · R3 · 推荐 L3，决策与复核分别由身份负责人和独立安全复核人承担，均独立于执行人。

## 2. 任务目标

可信域提供默认表单，校验登记客户端、精确回调和池绑定。授权码绑定主体、客户端、回调、nonce、范围、S256 和时限，返回登记的 iss，单事务原子消费。仅用隔离夹具验证，P15 负责正式绑定。

## 3. 前置条件

H04、H05、P04 已签收。定义摘要为 `beb3d572d2b09e8625aa5c4b31252f3f58b2ef8d9588dae73bd8e9deae8c9dc3`。在根目录核对 check、ready、prompt H06 与领取身份、时间和 claim_id，缺项即停。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

- docs/plan/03.md 中 H06 及直接上游签收结论
- docs/03-系统架构/V3.2模块化单体与认证契约.md 的相关边界与测试
- docs/03-系统架构/数据库设计.md 和 docs/03-系统架构/API接口契约.md 的关联项
- docs/07-测试与验收/需求追踪矩阵.md 与 docs/07-测试与验收/测试用例.md 的 REQ-102
- docs/plan/v3-acceptance.md 的本卡场景及 docs/08-Agent执行规范/Agent总执行规范.md

## 5. 文件修改范围

仅允许 `platform/identity/authorization-code/`、`engineering/checks/H06/`。首个实现入口 `platform/identity/authorization-code/src/main/java/hh/authorizationcode/application/AuthorizationCode.java`，增改、重命名两端逐项 scope。已有文件先核对他人修改，冲突暂停。

## 6. 已确定的技术方案

可信域提供默认表单，校验登记客户端、精确回调和池绑定。授权码绑定主体、客户端、回调、nonce、范围、S256 和时限，返回登记的 iss，单事务原子消费。仅用隔离夹具验证，P15 负责正式绑定。 仅在所属服务和聚合内写入。事务与迁移独立，消费端通过公开接口调用，PostgreSQL 保存权威状态。

## 7. 详细执行步骤

1. 先按第 13 节逐项编写失败测试，记录双池、两租户及不同权限的初态。
2. 实现本卡端口，先跑首条用例，再验证授权失败和幂等重试。只为本卡持有的表新增向前迁移。
3. 在 engineering/checks/H06/check.py 汇总逐项真实结果。授权响应、一次消费和错误阶段。

## 8. 输入输出契约

REQ-102 | H06 | — | — | — | DB-060。遵循第 4 节端口、受众、错误与回执约束。引用不扩大写权限。

## 9. 业务规则

按池、主体与用途校验。并发换码仅一个成功，过期、错误客户端、回调或 verifier 均不得产生新授权。

## 10. 异常与边界条件

未经批准的回调不重定向，授权拒绝带原事务关联，禁止隐式、密码授权及 plain。 超时先读回，拒绝不能产生未授权状态变化，缺环境禁止以模拟冒充实测。

## 11. 禁止事项

不修改上游、已执行迁移、进度、基线与其他检查器，不输出秘密，不自签收。禁止引入第三方认证服务器。

## 12. 自检步骤

~~~powershell
python docs/plan/plan.py scope H06 platform/identity/authorization-code/src/main/java/hh/authorizationcode/application/AuthorizationCode.java engineering/checks/H06/check.py
python engineering/verify.py H06
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template H06
~~~

涉及页面另跑 pnpm -r typecheck、lint、test、build 与三视口键盘回归。数据库核对空库和升级。零测试、漏测、非零退出或签名缺失均不可通过。

## 13. 验收清单

- [ ] AC01 · TEST-102-AC01 并发换码仅一个成功，过期、错误客户端、回调或 verifier 均不得产生新授权。
- [ ] AC02 · TEST-102-AC02 未经批准的回调不重定向，授权拒绝带原事务关联，禁止隐式、密码授权及 plain。

关联专项 TEST-102-AC01、TEST-102-AC02、TEST-OI03。授权响应、一次消费和错误阶段。

- [ ] OI03 GET /oauth2/authorize。已登记客户端，code、openid、state、nonce、精确 redirect_uri、S256 挑战，成功带 code、state、iss。回调无效本地拒绝，不跳转。合法回调拒绝时只返回 error、state、iss。独立记录版本、状态差异和脱敏证据。

## 14. 失败处理

保留脱敏现场。仅修复本卡范围，冲突按异常规范报告 BLOCKED。重跑失败、关联正例及恢复场景。

## 15. 交付报告

按统一模板报告实际差异、命令、用例数、退出码、风险和未验证项。在 .hh-evidence/H06/ 提交 result.json、report.md、tests.json，独立方核对源码快照与 run.sig、approval.sig。仅维护人登记，禁止自行继续下一卡。
