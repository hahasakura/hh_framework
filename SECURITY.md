# 安全策略

## 支持的版本

HH Framework 当前处于持续开发阶段，默认只对 `main` 分支的最新代码和最新预发布版本提供安全修复。历史任务卡快照、归档文档和已停止维护的分支不保证修复。

## 报告安全问题

请不要通过公开 Issue、Pull Request 或 Discussions 披露漏洞细节。

优先使用 GitHub 的私密漏洞报告：

- 打开仓库的 **Security** 页签，点击 **Report a vulnerability**；
- 或访问：<https://github.com/hahasakura/hh_framework/security/advisories/new>

如果不方便使用 GitHub Security Advisory，请通过维护者 GitHub 主页 <https://github.com/hahasakura> 提供的联系方式私下沟通。

报告时请尽量包含：

- 受影响的版本、分支或提交；
- 漏洞类型和影响范围；
- 最小复现步骤或 PoC（不要在公开渠道上传真实密钥或生产数据）；
- 可能的修复建议（如有）。

## 处理流程

我们会在收到报告后尽快确认，并根据影响程度安排修复和发布。修复完成前，请不要公开披露漏洞细节，也不要访问或修改不属于你的系统与数据。

## 范围

适用范围包括本仓库中的源代码、配置、构建脚本、Helm Chart、任务检查脚本和依赖声明。第三方依赖本身的问题请同时反馈给对应上游项目；本地 K8s、Docker 主机、云账号和外部服务凭据不属于本仓库公开内容，请通过各自的管理渠道处理。

## 凭据泄露

如果发现凭据、令牌、kubeconfig、证书私钥或真实用户数据被提交到仓库，请立即按上述私密渠道报告，并尽快轮换相关凭据。不要在 Issue 中粘贴完整凭据。
