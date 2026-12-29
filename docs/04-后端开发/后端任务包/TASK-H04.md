# TASK-H04 管理签发密钥、发现文档与公钥集

## 1. 任务基本信息

TASK-H04 · REQ-100 · V0.2 · BC-002 · P0 · R3 · 推荐 L3，决策与复核分别由身份负责人和独立安全复核人承担，均独立于执行人。

## 2. 任务目标

通过受控密钥端口为每池初始化独立签发引用，按固定 issuer 生成发现文档与 JWKS。先发布公钥再切签，保留验证窗口。管理与签发权限分离，密钥不可用停止签发。

## 3. 前置条件

H01 已签收。定义摘要为 `f0fbb86786866a1254007017cc6cbf589d74441994872c8751ec070db349d9f9`。在根目录核对 check、ready、prompt H04 与领取身份、时间和 claim_id，缺项即停。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

- docs/plan/03.md 中 H04 及直接上游签收结论
- docs/03-系统架构/V3.2模块化单体与认证契约.md 的相关边界与测试
- docs/03-系统架构/数据库设计.md 和 docs/03-系统架构/API接口契约.md 的关联项
- docs/07-测试与验收/需求追踪矩阵.md 与 docs/07-测试与验收/测试用例.md 的 REQ-100
- docs/plan/v3-acceptance.md 的本卡场景及 docs/08-Agent执行规范/Agent总执行规范.md

## 5. 文件修改范围

仅允许 `platform/identity/keys/`、`engineering/checks/H04/`。首个实现入口 `platform/identity/keys/src/main/java/hh/keys/application/Keys.java`，增改、重命名两端逐项 scope。已有文件先核对他人修改，冲突暂停。

## 6. 已确定的技术方案

通过受控密钥端口为每池初始化独立签发引用，按固定 issuer 生成发现文档与 JWKS。先发布公钥再切签，保留验证窗口。管理与签发权限分离，密钥不可用停止签发。 仅在所属服务和聚合内写入。事务与迁移独立，消费端通过公开接口调用，PostgreSQL 保存权威状态。

## 7. 详细执行步骤

1. 先按第 13 节逐项编写失败测试，记录双池、两租户及不同权限的初态。
2. 实现本卡端口，先跑首条用例，再验证授权失败和幂等重试。只为本卡持有的表新增向前迁移。
3. 在 engineering/checks/H04/check.py 汇总逐项真实结果。轮换时间线、紧急停用与恢复记录。

## 8. 输入输出契约

REQ-100 | H04 | — | — | — | DB-062。遵循第 4 节端口、受众、错误与回执约束。引用不扩大写权限。

## 9. 业务规则

按池、主体与用途校验。V3-E02 两副本轮换前后验证一致，旧公钥在窗口内可用，过期或紧急停用后拒绝，跨池不可用。

## 10. 异常与边界条件

公开文档只含可用能力，JWKS 不含私钥，未知 kid 不回退到其他池。 超时先读回，拒绝不能产生未授权状态变化，缺环境禁止以模拟冒充实测。

## 11. 禁止事项

不修改上游、已执行迁移、进度、基线与其他检查器，不输出秘密，不自签收。禁止引入第三方认证服务器。

## 12. 自检步骤

~~~powershell
python docs/plan/plan.py scope H04 platform/identity/keys/src/main/java/hh/keys/application/Keys.java engineering/checks/H04/check.py
python engineering/verify.py H04
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template H04
~~~

涉及页面另跑 pnpm -r typecheck、lint、test、build 与三视口键盘回归。数据库核对空库和升级。零测试、漏测、非零退出或签名缺失均不可通过。

## 13. 验收清单

- [ ] AC01 · TEST-100-AC01 V3-E02 两副本轮换前后验证一致，旧公钥在窗口内可用，过期或紧急停用后拒绝，跨池不可用。
- [ ] AC02 · TEST-100-AC02 恢复时校验引用版本与公钥，缺失或过期不得继续签发，运行身份不能管理密钥。
- [ ] AC03 · TEST-100-AC03 公开文档只含可用能力，JWKS 不含私钥，未知 kid 不回退到其他池。
- [ ] V3-E02 逐项提交跨模块场景的真实证据。

关联专项 TEST-100-AC01、TEST-100-AC02、TEST-100-AC03、TEST-V3-E02、TEST-OI01、TEST-OI02。轮换时间线、紧急停用与恢复记录。

- [ ] OI01 GET /.well-known/openid-configuration。匿名，返回 issuer、端点、实际支持算法和能力。未开放池拒绝，不能宣告未交付能力。独立记录版本、状态差异和脱敏证据。
- [ ] OI02 GET /oauth2/jwks。匿名，按 kid 返回公开签名键及缓存窗口。禁止私钥和跨池公钥，紧急停用同步失效。独立记录版本、状态差异和脱敏证据。

## 14. 失败处理

保留脱敏现场。仅修复本卡范围，冲突按异常规范报告 BLOCKED。重跑失败、关联正例及恢复场景。

## 15. 交付报告

按统一模板报告实际差异、命令、用例数、退出码、风险和未验证项。在 .hh-evidence/H04/ 提交 result.json、report.md、tests.json，独立方核对源码快照与 run.sig、approval.sig。仅维护人登记，禁止自行继续下一卡。
