# TASK-F01 独立提示词

请在 HH Framework 根目录只执行 TASK-F01《盘点本地环境与 V3.3.5 技术基线》。先读 AGENTS.md、docs/04-后端开发/后端任务包/TASK-F01.md 及包内第 4 节。运行 python docs/plan/plan.py check、python docs/plan/plan.py ready 和 python docs/plan/plan.py prompt F01。核对定义、状态、权限和第 5 节路径。未就绪时只报告阻塞。

按领域驱动设计、六单元九中心及 HH IAM 自研双池验证方案编写离线盘点。只创建 engineering/preflight/doctor.py、engineering/preflight/test_doctor.py 和 docs/decisions/0001-baseline.md。不得联网、安装依赖、初始化 Git、读取凭据、探测集群或写业务代码。

执行第 12 节全部适用检查，实际运行 python engineering/preflight/doctor.py --offline。用隔离测试模拟缺少 kubectl，确认仍输出其他工具结果及 K01 缺口。逐项记录 AC01、AC02、退出码、测试数和未验证项，脱敏证据写 .hh-evidence/F01/。出现冲突停止受影响操作。按第 15 节报告并申请更新状态，不自批，不启动下一卡。

V3.3 直接前置为 —。以新定义摘要、任务包第 4 节及本卡验收为准。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。
