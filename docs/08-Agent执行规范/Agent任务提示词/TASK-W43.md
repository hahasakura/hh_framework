# TASK-W43 独立提示词

只执行 HH Framework 的 TASK-W43《检测批次与复验》。先读 AGENTS.md 和 docs/04-后端开发/后端任务包/TASK-W43.md，只补读第 4 节及直接上游报告结论。运行 python docs/plan/plan.py check、python docs/plan/plan.py ready、python docs/plan/plan.py prompt W43。

核对 W39、W42 的有效签收、显式启用、本人正式领取与 claim_id。按第 5 节和 F03 核对真实路径。未满足只报告阻塞。实现超时、取消、重验和代次隔离，验证依赖失效传播。迟到结果不得改变当前判定，未测不得计通过。真实现场步骤须有隔离目标授权和脱敏读回。未获授权只可运行独立夹具，不得视作现场通过。

按第 7 至 13 节执行与自检，逐项验证 TEST-151-AC01 至 TEST-151-AC05。按第 15 节在 .hh-evidence/W43/ 提交脱敏证据，未验证明示。不代签、不改进度、不自动继续下一卡。
