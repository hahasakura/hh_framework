# TASK-F01 盘点本地环境与 V3.3.5 技术基线

## 1. 任务基本信息

TASK-F01 · 盘点本地环境与 V3.3.5 技术基线 · 工程与契约 · P0 · 工程准备与交付 · 复杂度 低  
REQ-001 / FR-01 · V0.1 · R1 · 框架负责人 / 模块评审人（决策 / 复核）  
推荐 L1，输入、版式或清单固定，按样本逐项验证。风险级别不因模型成本降低。

## 2. 任务目标

盘点本地环境与 V3.3.5 技术基线，交付离线报告、决策文件、用户池映射、专用数据库与隔离空间三项假设及替代路径。

## 3. 前置条件

仅需可读规划工作区和 Python ≥3.10。在根目录运行 `python docs/plan/plan.py check` 与 `python docs/plan/plan.py prompt F01`。可开始时仅申请领取，实施前核对本人领取登记和 claim_id，定义摘要为 `49a1bb1e906595236225dee15b0f3ce202abcef310f693db2b88c317a7377ca6`。确认执行人、工具和脱敏证据位置，未满足只报告差距。

## 4. 最小必要上下文

按 docs/03-系统架构/V3.3.5正式冻结基线候选.md 核对需求、架构和公共契约的实际正文，旧摘要失效须重验。

按 docs/03-系统架构/V3.3.4冻结前一致性修订.md 校验样例和执行证据。 执行 docs/04-后端开发/接口实现规范.md 的 DEV-08 至 DEV-10。

先读 AGENTS.md，随后只加载以下段落及直接上游报告的结论。

- docs/plan/README.md 第一节和第四节开发基线
- docs/platform-v3.md 第 1–4 节及 5.1–5.3 的认证约束
- docs/plan/cluster.md 交接快照与待验证信息，仅文档
- docs/00-项目总览/技术决策记录.md 的 ADR-01 至 ADR-04

- docs/03-系统架构/V3.2模块化单体与认证契约.md 中本任务边界与验收项

## 5. 文件修改范围

- 需创建的主文件与测试入口为 `engineering/preflight/doctor.py`、`engineering/preflight/test_doctor.py`、`docs/decisions/0001-baseline.md`。若上游已建同名文件，原位增补，保留已有修改。
- 允许新增与修改本卡实现、契约、测试及配套说明的范围为 `docs/decisions/`、`engineering/preflight/`。实际提交须逐个文件预检。
- 只读为第 4 节来源、docs/plan/、直接上游实现与证据。同路径有交集时只按前述许可增补本卡部分。
- 禁改其他源码、签收登记、正式视觉基准、已执行迁移及归档。证据只写 .hh-evidence/F01/ 下的 result.json、report.md、tests.json，独立验证方提供 run.sig 和 approval.sig，独立于源码白名单。

## 6. 已确定的技术方案

读取总计划、综合设计与本地集群说明，按已确认的一个工作区和六个构建单元盘点，标出候选 Java 21 与当前实际版本的差距，编写只读 doctor 脚本与 0001-baseline.md。分别检测 Git 仓库、JDK/Javac、Node.js、pnpm、Python、Maven Wrapper、kubectl、Helm、镜像构建器。按 React 19 + Ant Design Pro v6 的工程要求核对 Node.js 和 pnpm，架构所引 v6.0.3 样本要求 Node.js ≥ 22，实际组合由 F05 验证。给出版本选择、缺口与解决路径。将工具可用性按离线构建、集群访问和镜像交付分别记录。明确框架 V3.3.5 规范与交付里程碑版本号分开维护。

只实现工程能力、适配或验收，不建业务聚合，不反向调用业务内部包。

## 7. 详细执行步骤

1. 在 engineering/preflight/ 用 Python 标准库实现 collect、probe、render 和 main，命令参数仅 --offline。先检查根目录 .git、mvnw、mvnw.cmd 和 .mvn/wrapper 文件存在性，不运行可能触发下载的 Wrapper。
2. 固定只读命令清单。git --version、java -version、javac -version、node --version、python --version、kubectl version --client、helm version --short、docker --version、podman --version、buildah --version。pnpm 仅确定为本地已安装的非下载代理时读版本，Corepack 代理和不明程序记未验证。可执行文件先查位置，再参数数组调用，禁 shell 拼接，单项限 5 秒，只取白名单版本片段。
3. 工具对象含 name、group、required、status、version、reason。group 取 offline、cluster、image。status 取 found、missing、timeout、unverified、incompatible。输出 stdout 仅一个 UTF-8 JSON，stderr 给中文摘要。盘点完整即退出 0，参数错误或报告生成失败非零。缺工具是报告内容。禁止打印环境变量、用户名和绝对路径。
4. 记录 JDK 21、Spring Boot + Spring JDBC、PostgreSQL + Flyway、HH IAM 自研认证中心双 issuer 验证（A 允许 P，B 允许 P 和 Q）、前端基线及本机缺口。说明双池、专库、隔离空间假设，替代方案分别为经复核的自研签发端配置、外置专库和另行授权的独立空间。记录 DDD、六单元九中心、V3.3 与交付版本区别，以及 P02/P13/P15/P16 的实测责任。
5. 在 test_doctor.py 注入查找器和进程运行器，覆盖无 Git、遗漏 kubectl、版本写到 stderr、超时、Corepack 代理和秘密样本脱敏。另在真实工作区跑一次离线命令。用 plan.py template F01 的结构整理两项 AC 的真实证据，禁止用模拟检测值填现场版本。

## 8. 输入输出契约

`--offline → schema=1, tools[], gaps[], candidates, assumptions`。合成样本为空工作区副本和一份无效输入。

~~~json
{"schema":1,"tools":[{"name":"kubectl","group":"cluster","required":true,"status":"missing","version":null,"reason":"not_found"}],"gaps":["K01"],"candidates":{"jdk":21,"identity":"HH-IAM"},"assumptions":["P/Q","dedicated-db","isolated-namespace"]}
~~~

只示范一个缺项。完整报告须含全部工具，required 只对本组而言，镜像构建器为任选其一。版本未知为 null，缺口数组无缺项时为 []。不在 JSON 中写凭据或真实集群目标。

页面 — · 组件 — · 接口 — · 模型 —。— 表示本卡没有直接映射，关联不扩大写权限。

## 9. 业务规则

只读 doctor，工具版本/必需性/缺失清单，JDK、数据访问层、自研认证基线记录。Q-03 HH IAM 自研认证中心验证，P/Q 各自 issuer，A=P，B=P+Q。同手机号不合并，实配未核实不开通。本次确认的领域驱动设计为强制要求，版本和环境仅记实测或候选。

## 10. 异常与边界条件

以 PATH 查找并限时运行只读版本命令，分别记录未发现、不可执行和超时。在测试进程内替换查找器模拟缺少 kubectl，其余项目仍输出。任何拒绝都需核对没有越权增量。分组报告缺失工具，未联网核实的项目保留待验证。主要反例见 AC 清单。

## 11. 禁止事项

不得联网、安装依赖、初始化 Git、读取凭据、探测集群或写业务代码。禁换栈、擅加依赖、超出本卡改公共接口或表、重构无关代码、复制公共组件、另建样式、伪造实测、弱化测试及自签收。只允许原卡明确要求的依赖、契约或本域新增迁移。

## 12. 自检步骤

先核对实际差异。scope 以下列路径为起点，另传全部实际路径和改名两端。除 plan.py 外，下列命令须在本卡或前置实现后执行。

~~~powershell
python docs/plan/plan.py scope F01 engineering/preflight/doctor.py engineering/preflight/test_doctor.py docs/decisions/0001-baseline.md
python -B -m unittest discover -s engineering/preflight -p test_doctor.py -v
python engineering/preflight/doctor.py --offline
python docs/plan/plan.py check
python docs/plan/plan.py template F01
~~~

F01 只用标准库 unittest 和脚本实跑，Java、Web、HTTP 与集群测试不适用。 按 TEST 编号检索 docs/07-测试与验收/测试用例.md 与对应协议用例。交付两份证据后运行 `python docs/plan/plan.py proof F01`，这一步只算摘要。

## 13. 验收清单

- [ ] AC01 · TEST-001-AC01 运行 python engineering/preflight/doctor.py --offline，终端和 JSON 均给出工具版本、必需性和缺失清单。明确 JDK 目标、数据库访问层与HH IAM 自研认证基线。记录 OIDC、PKCE S256、应用 BFF、令牌轮换及三种退出能力的待验证项，由 H01–H12、P02、P13、P16 分阶段实测。
- [ ] AC02 · TEST-001-AC02 模拟缺少 kubectl，输出 K01 的依赖缺口，仍能完成离线报告。不得联网、安装软件、初始化 Git、读取凭据内容或连接集群。

- [ ] 离线报告、决策文件、用户池映射、专用数据库与隔离空间三项假设及替代路径。材料已脱敏，所有实测项有命令、用例数、结果和修订记录。

## 14. 失败处理

可修本范围语法、逻辑和夹具并复跑失败项与关联正例。遇契约漂移、前置失效、权属不清、缺环境或新增公共写入即停受影响步骤，记 BLOCKED、证据和恢复条件。回退仅撤本卡差异，已落库迁移向前修复，不覆盖他人更改。

## 15. 交付报告

任务与修订、执行人、环境和工具授权、风险及复核角色  
完成内容与文件增删改名、公开契约和迁移影响  
逐条 AC / 场景 / TEST｜命令及退出码｜用例数｜预期与实测｜脱敏证据  
未验证项与原因、未解决问题、风险、回退或恢复路径  
是否满足验收、是否可提审、当前状态、后继是否已获放行

由进度维护人按证据更新状态。等独立验收完成才可 DONE，不启动下一卡。
