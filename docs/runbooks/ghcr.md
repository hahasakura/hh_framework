# GHCR 镜像与 K8s 拉取

工作流 `.github/workflows/publish-image.yml` 会在推送 `v*` 标签或手动触发时构建并推送：

```text
ghcr.io/hahasakura/hh-server:<version>
ghcr.io/hahasakura/hh-server:latest
```

其中 `<version>` 为去掉前缀 `v` 的版本号，例如 `v0.1.0` 对应 `0.1.0`。工作流使用 `GITHUB_TOKEN` 的 `packages: write` 权限，不需要在仓库中保存 PAT。

## 本地验证镜像

```bash
docker pull ghcr.io/hahasakura/hh-server:0.1.0
docker run --rm -p 8080:8080 ghcr.io/hahasakura/hh-server:0.1.0
```

GHCR 包默认可能为私有。首次拉取前可以在 GitHub 个人设置 → **Packages** 中把 `hh-server` 的可见性调整为 Public，或在集群中创建拉取凭据。

## 在 Kubernetes 中创建拉取凭据

不要在仓库、Issue 或命令历史中粘贴长期令牌。使用只读 `read:packages` 的令牌创建 Secret：

```bash
kubectl -n hh-test create secret docker-registry ghcr-pull \
  --docker-server=ghcr.io \
  --docker-username=hahasakura \
  --docker-password="<read:packages token>" \
  --docker-email="<email>"
```

后续在需要拉取 GHCR 镜像的工作负载中使用该 Secret；当前 K02 Chart 的 `image.repository` / `image.tag` / `image.digest` 可直接指向 `ghcr.io/hahasakura/hh-server` 及对应版本摘要。若集群使用节点级镜像预拉取，也要确保节点已按 K04 流程导入或完成 GHCR 登录。

## 部署流水线建议

1. 推送 `v*` 标签，触发 Release 上传构建产物、SBOM 和 Helm Chart 包。
2. 触发 Publish container image，生成并推送 GHCR 镜像。
3. 运维人员在受控环境中更新目标值文件中的镜像 `repository`、`tag`、`digest`，执行 Helm 升级。
4. 后续接入集群发布时，优先使用 GitHub Environments 审批和短期凭据，不要把 kubeconfig 直接保存为仓库 Secret。
