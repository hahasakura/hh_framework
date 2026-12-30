# 参与贡献

感谢你关注 HH Framework。提交 Issue 或 Pull Request 前，请先阅读 [AGENTS.md](AGENTS.md)、[Agent 总执行规范](docs/08-Agent执行规范/Agent总执行规范.md) 和 [任务进度表](docs/06-执行计划/任务进度表.md)，了解项目的边界、任务卡和验收要求。

## 开发环境

- Python 3.10+
- JDK 21（Maven Wrapper 见 `mvnw` / `mvnw.cmd`）
- Node.js 与 pnpm（前端工作区）
- Helm 3（Kubernetes Chart 检查）
- PostgreSQL（数据库相关验证可按任务卡使用本地或 Kubernetes 实例）

## 工作方式

1. 先查看或创建 Issue，说明要解决的问题、影响范围和验收标准。
2. 从 `main` 创建分支，例如 `feat/xxx`、`fix/xxx` 或 `docs/xxx`。
3. 涉及任务卡时，先按任务卡确认可写路径、前置依赖和验收命令；不要修改无关模块、公共契约或他人的未提交改动。
4. 不要提交密钥、令牌、kubeconfig、证书私钥、真实用户数据或未脱敏的本地环境信息。
5. 修改代码或文档后，运行与改动相关的检查，并在 PR 中写明命令、退出码和结果。

## 常用只读检查

```bash
python -B docs/check_docs.py
python docs/plan/plan.py check
python docs/plan/plan.py ready
```

涉及具体任务卡时，按任务卡要求运行对应检查，例如：

```bash
python -B engineering/checks/F09/check.py
python -B engineering/checks/F13/check.py
python3 -B engineering/checks/K02/check.py
```

## Pull Request 要求

- 说明背景、改动内容、影响范围和相关 Issue。
- 列出实际运行的验证命令及结果；未验证的内容请明确注明。
- 涉及界面或文档的改动，请附截图或预览说明。
- 保持提交历史清晰，建议使用 Conventional Commits，例如：
  - `feat: add ...`
  - `fix: correct ...`
  - `docs: update ...`
  - `chore: update ...`

## 报告安全问题

请勿在公开 Issue 中披露安全漏洞细节，按 [SECURITY.md](SECURITY.md) 的方式私下报告。
