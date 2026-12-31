# TASK-W14 独立提示词

只执行 HH Framework 的 TASK-W14《更换后复核》。先读 AGENTS.md 和 docs/04-后端开发/后端任务包/TASK-W14.md，只补读第 4 节及直接上游报告结论。运行 python docs/plan/plan.py check、python docs/plan/plan.py ready、python docs/plan/plan.py prompt W14。

核对 W13 的有效签收、显式启用、本人正式领取与 claim_id。按第 5 节和 F03 核对真实路径。未满足只报告阻塞。分别回放替换成功与失败，核对有效引用、记录与三视口。预览不得写入，失败保留原有效引用且无私钥痕迹。真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。

按第 7 至 13 节执行与自检，逐项验证 TEST-122-AC01 至 TEST-122-AC04。按第 15 节在 .hh-evidence/W14/ 提交脱敏证据，未验证明示。不代签、不改进度、不自动继续下一卡。
