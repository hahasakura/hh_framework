# 通用数据与任务服务接入目录（S10）

本目录登记 S10 验收涉及的通用数据与任务服务，作为两个隔离测试调用方（T1/T2）接入的最小契约清单。
合成样本与契约级本地验收入口见 `engineering/acceptance/services/services.py`，检查器见 `engineering/checks/S10/check.py`。

## 服务清单

| 服务 | 公开契约 | 权限目录 | 可选模块 | 最小调用样例 | 独立测试 |
| --- | --- | --- | --- | --- | --- |
| 分层参数与功能开关 | API-040 | settings.read / settings.write | 否 | settings.read(app_id, key) | test_settings |
| 租户级数据字典 | API-038 | dictionary.read | 否 | dictionary.list(app_id, kind) | test_dictionary |
| 通用业务编号 | API-042 | numbering.issue | 否 | numbering.issue(app_id, rule_id) | test_numbering |
| 后台任务执行内核 | API-047 | jobs.read / jobs.claim / jobs.submit | 否 | jobs.get(job_id) | test_jobs |
| 审计中心 | API-047 | audit.read | 否 | audit.query(app_id) | test_audit |
| 批量导入与错误回执 | API-054 / API-055 | import.validate / import.confirm | 是 | import.validate(file_ref, template_ver, source) | test_import |
| 受控异步导出 | API-052 | export.create / export.download | 是 | export.result(job_id) | test_export |
| 文件下载 | API-037 | file.download | 否 | download.get(ref_id, purpose) | test_download |

## 验收边界

- 本地验收使用合成租户 T1/T2、合成文件与故障替身，覆盖 AC01/AC02/AC03、V3-G06 及 V3-A09/A12/B04/B06 的正反例。
- 不连接 K8s 集群，不消费未签收上游部署；真实集群链路与独立签收列为未验证限制，由具备授权的环境复验。
- 机器可读目录为 `docs/catalog/services-catalog.json`，检查器会核对服务、契约、权限、样例与测试字段完整。
