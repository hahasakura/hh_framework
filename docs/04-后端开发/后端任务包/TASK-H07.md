# TASK-H07 签发身份和访问令牌并提供用户信息

## 1. 任务基本信息

TASK-H07 · REQ-103 · V0.2 · BC-002 · P0 · R3 · 推荐 L3，决策与复核分别由身份负责人和独立安全复核人承担，均独立于执行人。

## 2. 任务目标

实现机密客户端认证、授权码换令牌、用户信息和本域撤销端口。区分令牌类型及受众，校验客户端与会话存活，不签业务角色。通过公开端口消费授权码，不直接改其他聚合。

## 3. 前置条件

H06、H04 已签收。定义摘要为 `25d47f8f5126b8856a31c14745d9af9b2ab745a82f723620f6d9abf1dc1b3e2e`。在根目录核对 check、ready、prompt H07 与领取身份、时间和 claim_id，缺项即停。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

- docs/plan/03.md 中 H07 及直接上游签收结论
- docs/03-系统架构/V3.2模块化单体与认证契约.md 的相关边界与测试
- docs/03-系统架构/数据库设计.md 和 docs/03-系统架构/API接口契约.md 的关联项
- docs/07-测试与验收/需求追踪矩阵.md 与 docs/07-测试与验收/测试用例.md 的 REQ-103
- docs/plan/v3-acceptance.md 的本卡场景及 docs/08-Agent执行规范/Agent总执行规范.md

## 5. 文件修改范围

仅允许 `platform/identity/tokens/`、`engineering/checks/H07/`。首个实现入口 `platform/identity/tokens/src/main/java/hh/tokens/application/Tokens.java`，增改、重命名两端逐项 scope。已有文件先核对他人修改，冲突暂停。

## 6. 已确定的技术方案

实现机密客户端认证、授权码换令牌、用户信息和本域撤销端口。区分令牌类型及受众，校验客户端与会话存活，不签业务角色。通过公开端口消费授权码，不直接改其他聚合。 仅在所属服务和聚合内写入。事务与迁移独立，消费端通过公开接口调用，PostgreSQL 保存权威状态。

## 7. 详细执行步骤

1. 先按第 13 节逐项编写失败测试，记录双池、两租户及不同权限的初态。
2. 实现本卡端口，先跑首条用例，再验证授权失败和幂等重试。只为本卡持有的表新增向前迁移。
3. 在 engineering/checks/H07/check.py 汇总逐项真实结果。独立客户端交互、声明差异和拒绝矩阵。

## 8. 输入输出契约

REQ-103 | H07 | — | — | — | DB-060、DB-061、DB-062。遵循第 4 节端口、受众、错误与回执约束。引用不扩大写权限。

## 9. 业务规则

按池、主体与用途校验。V3-E03 独立客户端验证发现、换码、签名、nonce、受众、期限和用户信息主体一致，拒绝替代令牌。

## 10. 异常与边界条件

注册范围外声明不返回，停用主体无法凭旧会话获取新令牌。 超时先读回，拒绝不能产生未授权状态变化，缺环境禁止以模拟冒充实测。

## 11. 禁止事项

不修改上游、已执行迁移、进度、基线与其他检查器，不输出秘密，不自签收。禁止引入第三方认证服务器。

## 12. 自检步骤

~~~powershell
python docs/plan/plan.py scope H07 platform/identity/tokens/src/main/java/hh/tokens/application/Tokens.java engineering/checks/H07/check.py
python engineering/verify.py H07
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template H07
~~~

涉及页面另跑 pnpm -r typecheck、lint、test、build 与三视口键盘回归。数据库核对空库和升级。零测试、漏测、非零退出或签名缺失均不可通过。

## 13. 验收清单

- [ ] AC01 · TEST-103-AC01 V3-E03 独立客户端验证发现、换码、签名、nonce、受众、期限和用户信息主体一致，拒绝替代令牌。
- [ ] AC02 · TEST-103-AC02 签发失败不得返回部分凭据，旧码不能重复获益，错误响应及日志脱敏。
- [ ] AC03 · TEST-103-AC03 注册范围外声明不返回，停用主体无法凭旧会话获取新令牌。
- [ ] V3-E03 逐项提交跨模块场景的真实证据。

关联专项 TEST-103-AC01、TEST-103-AC02、TEST-103-AC03、TEST-V3-E03、TEST-OI04、TEST-OI05。独立客户端交互、声明差异和拒绝矩阵。

- [ ] OI04 POST /oauth2/token。表单，机密客户端认证，authorization_code、code、redirect_uri、code_verifier，返回 ID 与访问令牌、类型和时限。invalid_client、invalid_grant，过期或重复不产生新授权。独立记录版本、状态差异和脱敏证据。
- [ ] OI05 GET /oauth2/userinfo。Bearer 访问令牌，按范围返回 sub 等声明。401 无效或过期，403 范围不足，禁止 ID Token 替代。独立记录版本、状态差异和脱敏证据。

## 14. 失败处理

保留脱敏现场。仅修复本卡范围，冲突按异常规范报告 BLOCKED。重跑失败、关联正例及恢复场景。

## 15. 交付报告

按统一模板报告实际差异、命令、用例数、退出码、风险和未验证项。在 .hh-evidence/H07/ 提交 result.json、report.md、tests.json，独立方核对源码快照与 run.sig、approval.sig。仅维护人登记，禁止自行继续下一卡。
