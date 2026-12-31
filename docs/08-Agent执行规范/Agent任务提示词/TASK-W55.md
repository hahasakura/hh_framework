# TASK-W55 独立提示词

只执行 HH Framework 的 TASK-W55《审计关联与交接》。先读 AGENTS.md 和 docs/04-后端开发/后端任务包/TASK-W55.md，只补读第 4 节及直接上游报告结论。运行 python docs/plan/plan.py check、python docs/plan/plan.py ready、python docs/plan/plan.py prompt W55。

核对 W01 的有效签收、显式启用、本人正式领取与 claim_id。按第 5 节和 F03 核对真实路径。未满足只报告阻塞。关联配置、拒绝、批准与执行，接收时重新鉴权并独立处理通知。通知失败不得重跑操作，拒绝访问不泄露正文。真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。

按第 7 至 13 节执行与自检，逐项验证 TEST-163-AC01 至 TEST-163-AC04。按第 15 节在 .hh-evidence/W55/ 提交脱敏证据，未验证明示。不代签、不改进度、不自动继续下一卡。
