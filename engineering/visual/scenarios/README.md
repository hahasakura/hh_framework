# U10 浏览器与视觉回归场景

本目录是 TASK-U10《建立浏览器和视觉回归》的实现、合成夹具与操作说明。仅提供服务端视觉回归能力与候选差异，不写入 CI、正式视觉基准或正式阈值。

## 固定环境

- 浏览器：Chromium `146.0.7680.31`（通过 `HH_CHROMIUM_EXECUTABLE` 或系统 PATH 查找）
- 语言与时区：`zh-CN` / `Asia/Shanghai`
- 视口：`1440×900`、`1280×720`、`390×844`
- 字体：`Noto Sans CJK SC`、`DejaVu Sans`
- 合成数据与时间：固定成员/部门样本、200 字错误文案、`2027-01-01T04:00:00.000Z`（界面显示 `2027-01-01 12:00:00`）
- 截图参数：禁用 LCD 文本、固定字体渲染提示、sRGB 色彩配置、隐藏滚动条，降低环境噪声

## 场景矩阵

`matrix.json` 定义 7 个合成场景：

| 场景 | 覆盖 |
| --- | --- |
| `normal-long-department` | 正常列表、长部门名换行、键盘操作 |
| `empty` | 空集合 |
| `loading` | 加载中、`loading-progress` 动态区域登记并遮蔽 |
| `error-200` | 200 字错误文案 |
| `unauthorized` | 无权账号（只读访客） |
| `conflict` | 并发修改冲突 |
| `double-click` | 双击主按钮只产生 1 次提交，按钮进入禁用态 |

所有场景在每个视口下连续采集三轮，三轮 PNG 摘要必须完全一致；同时校验页面无横向溢出、按钮/链接/输入框具备可访问名称、焦点环可见以及状态契约成立。每个场景通过 `dynamicRegions` 逐项登记动态区域；`loading-progress` 作为登记区域在差异比较时遮蔽。

## 候选 → 评审 → 锁定 → 比较

```bash
# 1. 生成候选截图与待评审清单（只写入临时目录）
python3 -B engineering/visual/scenarios/engine.py \
  --mode candidate --output .hh-tmp/u10-visual/candidate

# 2. 独立视觉基准维护人评审后填写 approval.json（字段见下）
#    再由维护人执行锁定，生成临时可用基准包
python3 -B engineering/visual/scenarios/engine.py \
  --mode lock \
  --candidate .hh-tmp/u10-visual/candidate \
  --approval /path/to/approval.json \
  --output .hh-tmp/u10-visual/baseline

# 3. 对审定基准比较截图，输出 actual.png / expected.png / diff.png
python3 -B engineering/visual/scenarios/engine.py \
  --mode compare \
  --baseline .hh-tmp/u10-visual/baseline \
  --output .hh-tmp/u10-visual/compare
```

`approval.json` 必须绑定候选摘要、矩阵摘要与阈值摘要，且角色为 `visual-baseline-maintainer`：

```json
{
  "schemaVersion": "hh-visual-approval/1.0",
  "task": "U10",
  "decision": "approved",
  "reviewer": "独立视觉基准维护人",
  "role": "visual-baseline-maintainer",
  "approvedAt": "2027-01-01T12:00:00+08:00",
  "candidateDigest": "<candidate-manifest.json 中的 candidateDigest>",
  "matrixDigest": "<candidate-manifest.json 中的 matrixDigest>",
  "thresholdDigest": "<candidate-manifest.json 中的 thresholdDigest>",
  "comment": "评审说明"
}
```

正式视觉基准目录 `engineering/visual/baselines/` 属于受保护变更，由独立维护人通过受保护 PR 固化；`engine.py` 对 `engineering/visual/baselines/` 的写入一律返回 `FORMAL_BASELINE_FORBIDDEN`。候选与比较输出只能落在 `.hh-tmp/` 或仓库外临时目录。

## 漂移检出与阈值保护

- `FROZEN_THRESHOLD` 固定为 `maxDiffRatio=0.0`、`perPixelTolerance=0`，矩阵、候选或基准中的阈值只要被放宽就返回 `THRESHOLD_RELAXED`；其他修改返回阈值修改错误。
- 缺少基准返回 `BASELINE_MISSING`，基准摘要不符返回 `BASELINE_DIGEST_MISMATCH`，审批缺失/角色不符返回 `APPROVAL_*` 错误。
- 测试副本改变 `--primary-offset-x`（主按钮位置）或 `--fixture-line-height`（行距）时，差异比较必须失败并生成差异图；引擎不会自动更新基准。

## 并行采集与耗时优化

- 同一 Chromium 内按场景×视口并发采集，各组合使用独立 context、固定时钟与连续三轮校验；并发度默认取 `min(CPU 核数, 4)`，可用 `HH_VISUAL_CONCURRENCY` 覆盖。并发度不要超过 CPU 核数，超核数调度会出现单像素抗锯齿抖动并触发 `UNSTABLE_CAPTURE`。
- 探针与动态区域只在每组首轮采集；后续轮次只校验截图摘要稳定，结果与首轮一致。
- 字体就绪并等待两帧 rAF 后保留 80ms 固定缓冲；实测去掉固定等待会在并发采集时偶发圆角抗锯齿 ±1 抖动并触发 `UNSTABLE_CAPTURE`，慢机器可用 `HH_VISUAL_SETTLE_MS` 加大缓冲，不建议调低。
- 基准比较阶段三轮摘要一致时复用第 1 轮像素比较指标，避免重复解码预期图与覆盖写差异图。
- `check.py` 的两个漂移反例并行执行；引擎只在需要浏览器或像素比较时才导入 playwright、numpy、PIL。
- 判定口径不变：阈值仍为 `0/0`，三轮摘要必须完全一致，漂移、缺基准、阈值放宽与正式基准写入保护逻辑保持不变。

## 本卡本地复核

```bash
python3 -B engineering/checks/U10/check.py
python3 -B engineering/verify.py U10
```

本地 `check.py` 在临时目录构造候选、夹具审批记录与临时基准，验证三轮稳定、实际/预期/差异输出、位置与行距漂移检出、缺失基准、阈值放宽拒绝和正式基准写入阻断。该临时审批记录仅用于验证流程，不代表正式签收，也不写入 `docs/plan/progress.json`。
