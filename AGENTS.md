# HH Framework 执行入口

本工作区按 [V3.3 领域驱动设计](docs/03-系统架构/领域驱动设计.md)、[工程增强](docs/03-系统架构/V3.3工程能力增强.md)及[本轮决策](docs/00-项目总览/技术决策记录.md)执行。单工作区六构建单元、九服务中心。首期 hh-server 模块化单体，八个独立模块，后续按需拆分。只交付通用底座。原型、历史截图及 .archive 不作实施依据。用户明确要求优先。未指派开发任务时不要自行开始首卡。

## 一次一张卡

1. 读[执行规范](docs/08-Agent执行规范/Agent总执行规范.md)，按[任务索引](docs/06-执行计划/任务进度表.md)打开指定 TASK 包，只加载其第 4 节及直接上游报告结论。
2. 在根目录用 Python ≥3.10 运行 python docs/plan/plan.py check、python docs/plan/plan.py ready 和 python docs/plan/plan.py prompt F01。将 F01 替换为本卡原编号。核实定义摘要、前置签收、选做启用和执行身份。
3. 核对实际代码、已有用户修改、环境与工具。用 python docs/plan/plan.py scope F01 engineering/preflight/doctor.py 的形式预检本卡所有路径，改名两端均查。scope 不能代替实际授权和差异核验。
4. 确认维护人已登记本人、领取时间及 claim_id 后按任务包实施，禁止越界、改无关依赖、削弱测试、替换基准、自建第二套 UI、跨域读写或绕过同源 BFF。领域对象保持纯业务，写入只经过聚合和本域事务。前端沿用 React 19、Pro v6、Umi Max 4 和 HH 组件。
5. 需求、契约、架构、授权、上游或公共文件冲突时停止受影响操作，按[异常规范](docs/08-Agent执行规范/Agent异常处理规范.md)记录，不覆盖其他工作。未验证现场不当事实，未经授权不接触集群、凭据或发布目标。
6. 实施后运行包内自检，复查实际差异、测试数和退出码。按 template 与 proof 要求在 .hh-evidence/原编号/ 留脱敏 result.json、report.md、tests.json，按[验签流程](docs/plan/README.md)核对源码快照和独立签名。按[统一模板](docs/08-Agent执行规范/Agent交付报告模板.md)逐项报告，未验证须明示。
7. 仅进度维护人按实际证据通过 docs/plan/register.py 更新 docs/plan/progress.json，保留审计历史。显示状态为 TODO、READY、IN_PROGRESS、BLOCKED、IN_REVIEW、DONE，映射见执行规范。执行人不能自批。R2/R3 的决策人与复核人必须不同。独立验收且签收链有效才 DONE。禁止自行启动下一张卡。

首卡为 [TASK-F01](docs/04-后端开发/后端任务包/TASK-F01.md)。F01 禁联网、安装、初始化 Git、读取凭据或接入集群。F02 才交付 engineering/verify.py。新增文档的核对命令为 python -B docs/check_docs.py。

## F03 工程入口

按[代码归属与四类操作指南](docs/agent-guides/operations.md)补充实际差异预检。使用 `python -B engineering/governance/scope.py 原编号 --actor 执行人 --tool edit --environment local`，按实际工具及场景补齐参数。先核对 F11 单元地图和正式领取，任一拒绝即停，不自动修正路径。预检不授予写入或发布权限。
