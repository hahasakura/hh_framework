# TASK-P02 同源 BFF 登录与协议互操作

## 1. 任务基本信息

TASK-P02 · REQ-025 · V0.2 · BC-002 · P0 · R3 · 推荐 L3，决策与复核分别由身份负责人和独立安全复核人承担，均独立于执行人。

## 2. 任务目标

只交付同源 BFF Starter 与两个独立机密客户端，接入 H06、H07。实现登录事务、PKCE S256、换码前强制匹配响应 iss、nonce 与令牌验证、同源会话、防 CSRF、退出和可信代理。预置 H09 续期协同端口，敏感令牌只保存在服务端。

## 3. 前置条件

P01、P04、K09、H07 已签收。定义摘要为 `a74243c5a41ebaf21bc95fc38fdd07df83db1d94bce90b8e5278f4f1d2942f6a`。在根目录核对 check、ready、prompt P02 与领取身份、时间和 claim_id，缺项即停。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

- docs/plan/03.md 中 P02 及直接上游签收结论
- docs/03-系统架构/V3.2模块化单体与认证契约.md 的相关边界与测试
- docs/03-系统架构/数据库设计.md 和 docs/03-系统架构/API接口契约.md 的关联项
- docs/07-测试与验收/需求追踪矩阵.md 与 docs/07-测试与验收/测试用例.md 的 REQ-025
- docs/plan/v3-acceptance.md 的本卡场景及 docs/08-Agent执行规范/Agent总执行规范.md

## 5. 文件修改范围

仅允许 `foundation/java/hh-auth-bff-starter/`、`engineering/fixtures/bff/`、`engineering/checks/P02/`。首个实现入口 `foundation/java/hh-auth-bff-starter/src/main/java/hh/hhauthbffstarter/application/BffSession.java`，增改、重命名两端逐项 scope。已有文件先核对他人修改，冲突暂停。

## 6. 已确定的技术方案

只交付同源 BFF Starter 与两个独立机密客户端，接入 H06、H07。实现登录事务、PKCE S256、换码前强制匹配响应 iss、nonce 与令牌验证、同源会话、防 CSRF、退出和可信代理。预置 H09 续期协同端口，敏感令牌只保存在服务端。 仅在所属服务和聚合内写入。事务与迁移独立，消费端通过公开接口调用，PostgreSQL 保存权威状态。

## 7. 详细执行步骤

1. 先按第 13 节逐项编写失败测试，记录双池、两租户及不同权限的初态。
2. 实现本卡端口，先跑首条用例，再验证授权失败和幂等重试。只为本卡持有的表新增向前迁移。
3. 在 engineering/checks/P02/check.py 汇总逐项真实结果。脱敏的 HH IAM 认证模块策略读回、真实回调、每项拒绝结果、Cookie 属性及会话契约。

## 8. 输入输出契约

REQ-025 | FR-25 | PAGE-002、PAGE-003、PAGE-010、PAGE-026 | CMP-001、CMP-002、CMP-003、CMP-004、CMP-007、CMP-011 | API-004、API-005、API-006、API-007 | DB-017、DB-018。遵循第 4 节端口、受众、错误与回执约束。引用不扩大写权限。

## 9. 业务规则

按池、主体与用途校验。无外置认证服务时通过独立 OIDC 客户端核验 P/Q 发现、签名及用户信息，错误密码和跨池凭据被拒。真实浏览器登录回到允许的原始入口，回调后地址无授权码。两次并行登录的事务相互隔离。过期会话无法访问受限接口。

## 10. 异常与边界条件

双池回调混用、iss 缺失或不匹配均在换码前终止，拒绝前端自报池归属。 超时先读回，拒绝不能产生未授权状态变化，缺环境禁止以模拟冒充实测。

## 11. 禁止事项

不修改上游、已执行迁移、进度、基线与其他检查器，不输出秘密，不自签收。禁止引入第三方认证服务器。

## 12. 自检步骤

~~~powershell
python docs/plan/plan.py scope P02 foundation/java/hh-auth-bff-starter/src/main/java/hh/hhauthbffstarter/application/BffSession.java engineering/checks/P02/check.py
python engineering/verify.py P02
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P02
~~~

涉及页面另跑 pnpm -r typecheck、lint、test、build 与三视口键盘回归。数据库核对空库和升级。零测试、漏测、非零退出或签名缺失均不可通过。

## 13. 验收清单

- [ ] AC01 · TEST-025-AC01 无外置认证服务时通过独立 OIDC 客户端核验 P/Q 发现、签名及用户信息，错误密码和跨池凭据被拒。真实浏览器登录回到允许的原始入口，回调后地址无授权码。两次并行登录的事务相互隔离。过期会话无法访问受限接口。
- [ ] AC02 · TEST-025-AC02 V3-A03 分别验证缺少挑战、plain、缺少或错误 verifier、授权码重复使用、未登记回调、错误 state 和 nonce。授权服务器或 BFF 在对应步骤拒绝，不能产生新应用会话。
- [ ] AC03 · TEST-025-AC03 Cookie 属性、同源写请求保护和代理目标白名单符合定稿。前端产物、浏览器存储与日志均无令牌、verifier 或客户端机密。
- [ ] AC04 · TEST-025-AC04 双池回调混用、iss 缺失或不匹配均在换码前终止，拒绝前端自报池归属。
- [ ] V3-A03 逐项提交跨模块场景的真实证据。

关联专项 TEST-025-AC01、TEST-025-AC02、TEST-025-AC03、TEST-025-AC04、TEST-API-004、TEST-API-005、TEST-API-006、TEST-API-007、TEST-V3-A03。脱敏的 HH IAM 认证模块策略读回、真实回调、每项拒绝结果、Cookie 属性及会话契约。

## 14. 失败处理

保留脱敏现场。仅修复本卡范围，冲突按异常规范报告 BLOCKED。重跑失败、关联正例及恢复场景。

## 15. 交付报告

按统一模板报告实际差异、命令、用例数、退出码、风险和未验证项。在 .hh-evidence/P02/ 提交 result.json、report.md、tests.json，独立方核对源码快照与 run.sig、approval.sig。仅维护人登记，禁止自行继续下一卡。
