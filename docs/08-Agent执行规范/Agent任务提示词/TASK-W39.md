# TASK-W39 独立提示词

只执行 HH Framework 的 TASK-W39《草稿持久化》。先读 AGENTS.md 和 docs/04-后端开发/后端任务包/TASK-W39.md，只补读第 4 节及直接上游报告结论。运行 python docs/plan/plan.py check、python docs/plan/plan.py ready、python docs/plan/plan.py prompt W39。

核对 W37、W38 的有效签收、显式启用、本人正式领取与 claim_id。按第 5 节和 F03 核对真实路径。未满足只报告阻塞。由工程记录所有者在单一事务保存修订和审计事实，支持跨会话重开。同键异参或并发旧修订不得覆盖最新值。真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。

按第 7 至 13 节执行与自检，逐项验证 TEST-147-AC01 至 TEST-147-AC05。按第 15 节在 .hh-evidence/W39/ 提交脱敏证据，未验证明示。不代签、不改进度、不自动继续下一卡。
