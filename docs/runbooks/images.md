# K04 镜像构建与拉取交付记录

- 实测时间：2026-12-30
- 构建入口：`build/images/Dockerfile.server`
- 最小 JRE 辅助：`engineering/k8s/images/build-jre.sh`（Linux JDK 21 jlink，`java.se,jdk.unsupported,jdk.crypto.ec,jdk.zipfs,jdk.httpserver`）
- 测试 Pod 模板：`engineering/k8s/images/test-pod.yaml`
- 导入清单：`engineering/k8s/images/import-manifest.json`
- 凭据说明：构建机与节点访问信息从显式交接包在进程内读取，未写入仓库或证据；未使用其他项目 registry-pull 凭据或 ACR 令牌。

## 构建器与制品摘要

| 项目 | 实测值 |
|---|---|
| 构建器 | `192.168.213.129` 现有 Docker 29.10.2（离线构建，`DOCKER_BUILDKIT=0`，本地已有 `postgres:15` 的 glibc 运行库作为多阶段来源 + jlink 最小 JRE，`FROM scratch` 最终镜像） |
| 镜像仓库别名 | `hh-framework/hh-server`（专用路径，不可变标签） |
| 镜像引用 | `hh-framework/hh-server:0.1.0-k04-c67cb6de2751` |
| JAR SHA-256 | `sha256:5a1541b61e24337c94b43b872562dba50b9f239c17e240a1d81070ab394ee73c` |
| 静态包 SHA-256 | `sha256:3aba0f041a7f8e1ca96303368057f10d28c13a52a1f28b47361433968f7db2d0` |
| 组合输入摘要 | `sha256:c67cb6de2751ee74fa79167770c5eb84e47a3045b078ace7ec9c50c880ea9944` |
| Docker 镜像 ID / manifest digest | `sha256:a54cfad4bceb9272b91a3f7e8658ff486cd39f04ab8d4f8d1ef6e2804a646014` |
| containerd config ID（Pod imageID） | `sha256:ed6a03ced457da84b6ab0fc21b31c05ad8f3563e8f98f5dd349967cee44eb94d` |
| 导出镜像包 SHA-256 | `sha256:fba74e25ee76a7e1fa7f8ec2fa19a3aa9f89c5c572f57615f47650def1ce4b19` |
| 镜像标签 | `hh.jar.sha256`、`hh.static.sha256`、`hh.repo.alias`、`hh.image.version` 均与输入一致 |
| 镜像内内容核对 | `docker cp` 读回 `/app/hh-server.jar` 与 `/app/web/index.html` 的 SHA-256 与输入一致 |

## 交付路径与拉取事件（脱敏）

1. 在构建机构建后 `docker save` 生成镜像包；本地导入路径经 `ctr -n k8s.io images import` 导入三台节点：
   - `k8s-master01`：导入退出 0，`docker.io/hh-framework/hh-server:0.1.0-k04-c67cb6de2751` 存在
   - `k8s-node01`：导入退出 0，存在
   - `k8s-node02`：导入退出 0，存在
2. 在 `hh-test` 创建测试 Pod（`imagePullPolicy: Never`，ServiceAccount `hh-runtime`，`automountServiceAccountToken: false`，runAsUser 65532）：
   - Pod phase Running，容器镜像引用 `docker.io/hh-framework/hh-server:0.1.0-k04-c67cb6de2751`，Pod imageID 与 containerd config ID 一致；
   - 容器内 `/opt/jre/bin/java -version`：OpenJDK `21.0.13.1`（Temurin 21.0.13.1+2）；
   - 节点容器运行时：`containerd://2.4.1`；
   - 删除并重建测试 Pod 后 imageID 相同，说明本地导入路径镜像仍可用。
3. 说明：本地导入路径不涉及远端仓库认证，因此没有产生远端 registry 拉取事件/凭据交互；未借用其他项目 `registry-pull` 或 ACR 凭据。

## 错误与保护验证

- **镜像版本不符**：创建 `hh-framework/hh-server:0.1.0-k04-missing` 测试 Pod，得到 `ErrImageNeverPull`；诊断定位 `IMAGE_VERSION_MISMATCH` → `spec.containers[0].image`，Pod 已清理。
- **缺拉取授权**：离线夹具事件 `failed to authorize: unauthorized` 经诊断定位 `PULL_AUTH_MISSING` → `spec.imagePullSecrets/registry-auth`；因使用本地导入路径，此项为夹具校验，真实远端仓库授权路径未验证。
- **已有标签不覆盖**：使用临时保留标签验证现有标签内容不一致时 `TAG_CONFLICT` 停止，验证前后镜像 ID 相同，未覆盖原标签，临时标签已清理。
- **非本项目路径**：`other-project/hh-server:0.1.0` 返回 `REPO_PATH_NOT_ALLOWED`，只允许 `hh-framework/hh-server` 专用别名。

## 实测命令与限制

- `HH_K8S_HANDOFF=<交接目录> HH_K04_JRE_TAR=<最小JRE归档> python -B engineering/checks/K04/check.py`：退出 0，17 项通过（AC01 12、AC02 5）。
- 未验证项：真实远程镜像仓库 push/pull 与认证失败在线路径（因禁止借用其他项目凭据，采用本地导入路径）；仅验证导入后 Pod 运行与重建；未执行 K8s Deployment 滚动发布（留待 K09/K10）。
- 回退路径：删除 `hh-test` 测试 Pod（已清理）、删除三台节点 containerd 中该不可变标签镜像及构建机同名镜像；不影响其他项目镜像和标签。
- 应用镜像采用 `FROM scratch` + 最小 JRE，仅包含运行最小 Java 服务和静态 Web 所需文件；未修改已有源码、数据库迁移或正式基线。