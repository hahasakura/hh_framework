# TASK-W36 独立提示词

只执行 HH Framework 的 TASK-W36《双环境验收》。先读 AGENTS.md 和 docs/04-后端开发/后端任务包/TASK-W36.md，只补读第 4 节及直接上游报告结论。运行 python docs/plan/plan.py check、python docs/plan/plan.py ready、python docs/plan/plan.py prompt W36。

核对 W35 的有效签收、显式启用、本人正式领取与 claim_id。按第 5 节和 F03 核对真实路径。未满足只报告阻塞。实测新装、重复核验、升级和中断恢复，记录来源前后差异、人工补录和耗时。源环境写入、错库、重复构建或重复迁移阻断。真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。

按第 7 至 13 节执行与自检，逐项验证 TEST-144-AC01 至 TEST-144-AC07。按第 15 节在 .hh-evidence/W36/ 提交脱敏证据，未验证明示。不代签、不改进度、不自动继续下一卡。
