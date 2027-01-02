# TASK-D07 本地重建与复核说明

1. 在独立 worktree（基于最新 `origin/main`）确认任务卡与路径预检通过。
2. 运行本地验证：
   ```powershell
   python -B engineering/verify.py D07
   ```
   验证器执行检查器；检查器在临时目录重建候选最终锁与发行包，调用上游检查/引擎并运行全部场景。
3. 核对输出 `local-only D07 <用例数> passed` 与 `.hh-evidence/D07/{result.json,tests.json,report.md}`。
4. 将证据同步到主工作区 `.hh-evidence/D07/`；不得改写 `docs/plan/progress.json` 或已提交旧锁。
5. 本地验收边界：不宣称正式签收；真实集群复跑与独立签署由发布负责人及独立验收方执行。
