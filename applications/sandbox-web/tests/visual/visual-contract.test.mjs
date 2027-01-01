import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '../../../../');
const visualDir = path.join(root, 'engineering/visual/scenarios');
const matrixPath = path.join(visualDir, 'matrix.json');
const fixturePath = path.join(visualDir, 'fixture.html');
const enginePath = path.join(visualDir, 'engine.py');

const matrix = JSON.parse(fs.readFileSync(matrixPath, 'utf8'));
const fixture = fs.readFileSync(fixturePath, 'utf8');
const engine = fs.readFileSync(enginePath, 'utf8');

test('矩阵固定浏览器、字体、时区、视口、数据与时间', () => {
  assert.equal(matrix.schemaVersion, 'hh-visual-matrix/1.0');
  assert.equal(matrix.task, 'U10');
  const env = matrix.environment;
  assert.equal(env.browser, 'chromium');
  assert.ok(/^\d+\.\d+\.\d+\.\d+$/.test(env.browserVersion));
  assert.equal(env.locale, 'zh-CN');
  assert.equal(env.timezone, 'Asia/Shanghai');
  assert.equal(env.fixedTime, '2027-01-01T04:00:00.000Z');
  assert.equal(env.fixedDisplayTime, '2027-01-01 12:00:00');
  assert.deepEqual(env.fontFamilies, ['Noto Sans CJK SC', 'DejaVu Sans']);
  assert.ok(Array.isArray(env.deterministicArgs) && env.deterministicArgs.includes('--font-render-hinting=none'));
  assert.deepEqual(
    matrix.viewports.map((item) => [item.id, item.width, item.height]),
    [
      ['1440x900', 1440, 900],
      ['1280x720', 1280, 720],
      ['390x844', 390, 844],
    ],
  );
});

test('策略固定三轮、零漂移阈值且禁止自动更新基准或写 CI', () => {
  const policy = matrix.policy;
  assert.equal(policy.rounds, 3);
  assert.equal(policy.maxDiffRatio, 0);
  assert.equal(policy.perPixelTolerance, 0);
  assert.equal(policy.compareAllRounds, true);
  assert.equal(policy.allowBaselineAutoUpdate, false);
  assert.equal(policy.writesCi, false);
  assert.equal(policy.writesFormalBaseline, false);
  assert.equal(policy.formalBaselineDir, 'engineering/visual/baselines');
  assert.deepEqual(policy.workflow, ['candidate', 'review', 'lock']);
});

test('场景覆盖正常、空、加载、错误、无权、冲突、长部门名与双击', () => {
  const states = new Set(matrix.scenarios.map((item) => item.state));
  for (const required of ['normal', 'empty', 'loading', 'error', 'unauthorized', 'conflict']) {
    assert.ok(states.has(required), `缺少状态 ${required}`);
  }
  const ids = new Set(matrix.scenarios.map((item) => item.id));
  for (const required of ['normal-long-department', 'empty', 'loading', 'error-200', 'unauthorized', 'conflict', 'double-click']) {
    assert.ok(ids.has(required), `缺少场景 ${required}`);
  }
  const doubleClick = matrix.scenarios.find((item) => item.id === 'double-click');
  assert.equal(doubleClick.interaction, 'double-click');
  for (const scenario of matrix.scenarios) {
    assert.ok(Array.isArray(scenario.dynamicRegions), `场景 ${scenario.id} 缺少动态区域登记`);
    for (const region of scenario.dynamicRegions) {
      assert.ok(region.id && region.selector && region.reason, '动态区域登记字段不完整');
    }
  }
  const loading = matrix.scenarios.find((item) => item.id === 'loading');
  assert.equal(loading.dynamicRegions.length, 1);
  assert.equal(loading.dynamicRegions[0].id, 'loading-progress');
  assert.equal(loading.dynamicRegions[0].selector, "[data-dynamic='loading-progress']");
  assert.equal(loading.dynamicRegions[0].mask, true);
});

test('合成样本包含长部门名、空集合、无权账号、200 字错误与双击', () => {
  const samples = matrix.syntheticSamples;
  assert.ok(samples.longDepartmentName.length >= 20);
  assert.ok(samples.emptyCollection.includes('为空'));
  assert.ok(samples.unauthorizedAccount.includes('只读访客'));
  assert.equal(samples.errorMessageLength, 200);
  assert.equal(samples.errorMessage.length, 200);
  assert.ok(samples.doubleClick.includes('双击'));
});

test('合成夹具固定字体与可访问性、无外部资源、支持位置与行距漂移注入', () => {
  assert.ok(fixture.includes('--primary-offset-x: 0px;'));
  assert.ok(fixture.includes('--fixture-line-height: 26px;'));
  assert.ok(fixture.includes('@media (prefers-reduced-motion: reduce)'));
  assert.ok(fixture.includes('@media (max-width: 720px)'));
  assert.ok(fixture.includes(':focus-visible'));
  assert.ok(fixture.includes('data-dynamic="loading-progress"'));
  assert.ok(fixture.includes('data-error-message'));
  assert.ok(fixture.includes('__hhRequestCount'));
  assert.ok(fixture.includes('if (inFlight || primary.disabled)'));
  assert.ok(!/https?:\/\//.test(fixture), '夹具不得加载外部网络资源');
  assert.ok(!/@import\b/.test(fixture), '夹具不得引入外部样式');
  const errorMatch = fixture.match(/const ERROR_200 = '([^']+)';/);
  assert.ok(errorMatch, '夹具缺少 ERROR_200 常量');
  assert.equal(errorMatch[1].length, 200);
  assert.equal(errorMatch[1], matrix.syntheticSamples.errorMessage);
});

test('引擎包含候选-评审-锁定-比较流程与阻断码且不写正式基准', () => {
  for (const token of [
    'FROZEN_THRESHOLD',
    'FORMAL_BASELINE_FORBIDDEN',
    'THRESHOLD_RELAXED',
    'BASELINE_MISSING',
    'UNSTABLE_CAPTURE',
    'DIFF_DETECTED',
    'APPROVAL_ROLE_INVALID',
    '"candidate"',
    '"lock"',
    '"compare"',
    'actual.png',
    'expected.png',
    'diff.png',
  ]) {
    assert.ok(engine.includes(token), `引擎缺少关键实现标记 ${token}`);
  }
  assert.equal(fs.existsSync(path.join(root, 'engineering/visual/baselines')), false, 'U10 仓库不得内置正式视觉基准');
});
