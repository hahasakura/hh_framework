# TASK-P13 首位管理员安全激活与引导恢复

## 1. 任务基本信息

TASK-P13 · REQ-037 · V0.3 · BC-002 · P0 · R3 · 推荐 L3，决策与复核分别由身份负责人和独立安全复核人承担，均独立于执行人。

## 2. 任务目标

安装引导只调用 H02、H03、H08 的受限端口创建首位本地账号、首次设密并验证 MFA。以安装实例绑定短时单次授权，经 P05 原子授予首个管理员并关闭引导。保存可恢复步骤，重复激活不得重置、升级不得重开，禁止默认口令。复核 H09、H10 的跨模块授权行为。

## 3. 前置条件

P06、P09、P10、H08、H09、H10、P05 已签收。定义摘要为 `5cac8c36bdcdbb329f56fa8612edbc48e877015c24af6df0251f521574c6a507`。在根目录核对 check、ready、prompt P13 与领取身份、时间和 claim_id，缺项即停。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

- docs/plan/03.md 中 P13 及直接上游签收结论
- docs/03-系统架构/V3.2模块化单体与认证契约.md 的相关边界与测试
- docs/03-系统架构/数据库设计.md 和 docs/03-系统架构/API接口契约.md 的关联项
- docs/07-测试与验收/需求追踪矩阵.md 与 docs/07-测试与验收/测试用例.md 的 REQ-037
- docs/plan/v3-acceptance.md 的本卡场景及 docs/08-Agent执行规范/Agent总执行规范.md

## 5. 文件修改范围

仅允许 `platform/identity/bootstrap/`、`engineering/k8s/identity/`、`engineering/checks/P13/`。首个实现入口 `platform/identity/bootstrap/src/main/java/hh/bootstrap/application/InstallationActivation.java`，增改、重命名两端逐项 scope。已有文件先核对他人修改，冲突暂停。

## 6. 已确定的技术方案

安装引导只调用 H02、H03、H08 的受限端口创建首位本地账号、首次设密并验证 MFA。以安装实例绑定短时单次授权，经 P05 原子授予首个管理员并关闭引导。保存可恢复步骤，重复激活不得重置、升级不得重开，禁止默认口令。复核 H09、H10 的跨模块授权行为。 仅在所属服务和聚合内写入。事务与迁移独立，消费端通过公开接口调用，PostgreSQL 保存权威状态。

## 7. 详细执行步骤

1. 先按第 13 节逐项编写失败测试，记录双池、两租户及不同权限的初态。
2. 实现本卡端口，先跑首条用例，再验证授权失败和幂等重试。只为本卡持有的表新增向前迁移。
3. 在 engineering/checks/P13/check.py 汇总逐项真实结果。首位账号受控创建、首次设密、MFA、引导关闭和中断恢复回执，附 H09、H10 集成复核。

## 8. 输入输出契约

REQ-037 | FR-37 | PAGE-004、PAGE-007 | CMP-001、CMP-003、CMP-005、CMP-006、CMP-007、CMP-008 | API-009 | DB-020。遵循第 4 节端口、受众、错误与回执约束。引用不扩大写权限。

## 9. 业务规则

按池、主体与用途校验。过期或重放的 MFA 挑战被拒。普通会话进入高要求入口触发补充认证。换班后旧身份失效。测试服务只可调用已授权内部操作。

## 10. 异常与边界条件

V3-D05 两端并发激活只有一个成功。过期、重放和升级重跑不得创建第二管理员。激活后引导身份不可用，失败不留下可重复领取的高权凭证。 超时先读回，拒绝不能产生未授权状态变化，缺环境禁止以模拟冒充实测。

## 11. 禁止事项

不修改上游、已执行迁移、进度、基线与其他检查器，不输出秘密，不自签收。禁止引入第三方认证服务器。

## 12. 自检步骤

~~~powershell
python docs/plan/plan.py scope P13 platform/identity/bootstrap/src/main/java/hh/bootstrap/application/InstallationActivation.java engineering/checks/P13/check.py
python engineering/verify.py P13
.\mvnw.cmd -B verify
python docs/plan/plan.py check
python docs/plan/plan.py template P13
~~~

涉及页面另跑 pnpm -r typecheck、lint、test、build 与三视口键盘回归。数据库核对空库和升级。零测试、漏测、非零退出或签名缺失均不可通过。

## 13. 验收清单

- [ ] AC01 · TEST-037-AC01 过期或重放的 MFA 挑战被拒。普通会话进入高要求入口触发补充认证。换班后旧身份失效。测试服务只可调用已授权内部操作。
- [ ] AC02 · TEST-037-AC02 V3-A06 两个副本同时收到续期需求，只完成一次有效刷新。重用已失效的旧刷新令牌后，对应令牌族不能继续使用，旧会话被拒且有审计，其他用户会话不受影响。
- [ ] AC03 · TEST-037-AC03 机器身份不能打开用户页面，用户令牌不能替代内部授权。撤销后禁止继续调用。
- [ ] AC04 · TEST-037-AC04 V3-D05 两端并发激活只有一个成功。过期、重放和升级重跑不得创建第二管理员。激活后引导身份不可用，失败不留下可重复领取的高权凭证。
- [ ] V3-A06 逐项提交跨模块场景的真实证据。
- [ ] V3-D05 逐项提交跨模块场景的真实证据。

关联专项 TEST-037-AC01、TEST-037-AC02、TEST-037-AC03、TEST-037-AC04、TEST-API-009、TEST-037-UI04、TEST-V3-A06、TEST-V3-D05、TEST-Q27。首位账号受控创建、首次设密、MFA、引导关闭和中断恢复回执，附 H09、H10 集成复核。

## 14. 失败处理

保留脱敏现场。仅修复本卡范围，冲突按异常规范报告 BLOCKED。重跑失败、关联正例及恢复场景。

## 15. 交付报告

按统一模板报告实际差异、命令、用例数、退出码、风险和未验证项。在 .hh-evidence/P13/ 提交 result.json、report.md、tests.json，独立方核对源码快照与 run.sig、approval.sig。仅维护人登记，禁止自行继续下一卡。
