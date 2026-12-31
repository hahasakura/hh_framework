# TASK-W53 独立提示词

只执行 HH Framework 的 TASK-W53《巡检与复核》。先读 AGENTS.md 和 docs/04-后端开发/后端任务包/TASK-W53.md，只补读第 4 节及直接上游报告结论。运行 python docs/plan/plan.py check、python docs/plan/plan.py ready、python docs/plan/plan.py prompt W53。

核对 W21 的有效签收、显式启用、本人正式领取与 claim_id。按第 5 节和 F03 核对真实路径。未满足只报告阻塞。按目标、对象和原因去重，区分确认、恢复和复发。告警源不可读不能标正常。真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。

按第 7 至 13 节执行与自检，逐项验证 TEST-161-AC01 至 TEST-161-AC04。按第 15 节在 .hh-evidence/W53/ 提交脱敏证据，未验证明示。不代签、不改进度、不自动继续下一卡。
