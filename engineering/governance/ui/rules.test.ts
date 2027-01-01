/**
 * U09 静态规则真实用例：读取合法样本与五份反例文件，验证定位、阻断与替代组件。
 * 运行：node engineering/governance/ui/rules.test.ts
 */
import { readFileSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  checkBaseline,
  evaluateFileWithContext,
  evaluateRepository,
  loadEngine,
  summarize,
  type CheckResult,
  type Violation,
} from './rules.ts';

const HERE = dirname(fileURLToPath(import.meta.url));
const ROOT = resolve(HERE, '../../..');
const FIXTURES = join(HERE, 'fixtures');

function fixture(rel: string): string {
  return readFileSync(join(FIXTURES, rel), 'utf8');
}

function assert(condition: unknown, message: string): asserts condition {
  if (!condition) throw new Error(message);
}

function assertLocatable(violations: Violation[], code: string, file: string, replacementPart?: string): Violation {
  const hit = violations.find((v) => v.code === code && v.file === file);
  assert(hit, `缺少阻断码 ${code}（文件 ${file}），实际：${violations.map((v) => v.code).join(',') || '无'}`);
  assert(hit.line >= 1 && hit.column >= 1, `${code} 未定位到行列`);
  assert(typeof hit.replacement === 'string' && hit.replacement.trim().length > 0, `${code} 缺少替代组件/做法`);
  assert(typeof hit.message === 'string' && hit.message.trim().length > 0, `${code} 缺少说明`);
  if (replacementPart) assert(hit.replacement.includes(replacementPart), `${code} 替代建议应包含 ${replacementPart}，实际 ${hit.replacement}`);
  return hit;
}

const groups: Record<string, Record<string, { status: string; detail: string }>> = { AC01: {}, AC02: {} };

function caseRun(group: 'AC01' | 'AC02', name: string, fn: () => string): void {
  try {
    const detail = fn();
    groups[group][name] = { status: 'passed', detail };
  } catch (error) {
    groups[group][name] = { status: 'failed', detail: error instanceof Error ? error.message : String(error) };
  }
}

const context = loadEngine(ROOT);

caseRun('AC01', 'AC01-legal-framework-wrapper-passes', () => {
  const path = 'foundation/web/components/LegalWrapper.tsx';
  const result = evaluateFileWithContext(context, path, fixture('legal/framework-wrapper.tsx'));
  assert(result.ok, `HH 合法封装应通过，实际 ${result.violations.map((v) => v.code).join(',')}`);
  return `扫描 ${path}，违规 0`;
});

caseRun('AC01', 'AC01-legal-standard-page-passes', () => {
  const path = 'platform/identity/web/directory/LegalPage.tsx';
  const result = evaluateFileWithContext(context, path, fixture('legal/standard-page.tsx'));
  assert(result.ok, `标准业务页合法样本应通过，实际 ${result.violations.map((v) => v.code).join(',')}`);
  assert(result.scannedFiles.includes(path), '未记录扫描文件');
  return `扫描 ${path}，通过`;
});

caseRun('AC01', 'AC01-registered-extension-passes', () => {
  const path = 'extensions/registered/legal-widget.tsx';
  const result = evaluateFileWithContext(context, path, fixture('legal/registered-extension.tsx'));
  assert(result.ok, `已登记扩展应通过，实际 ${result.violations.map((v) => v.code).join(',')}`);
  return `登记扩展 ${path} 通过`;
});

caseRun('AC01', 'AC01-unlisted-control-reports-file-line-replacement', () => {
  const path = 'foundation/web/components/UnlistedControl.tsx';
  const result = evaluateFileWithContext(context, path, fixture('invalid/unlisted-control.tsx'));
  assert(!result.ok, '未登记控件应被阻断');
  const hit = assertLocatable(result.violations, 'CONTROL_NOT_ALLOWLISTED', path, 'HHForm');
  assert(hit.line === 3, `应定位到第 3 行，实际 ${hit.line}`);
  return `${hit.file}:${hit.line}:${hit.column} -> ${hit.replacement}`;
});

caseRun('AC01', 'AC01-repository-scan-has-no-violations', () => {
  const result = evaluateRepository(ROOT);
  assert(result.ok, `仓库扫描存在违规：${result.violations.slice(0, 5).map((v) => `${v.file}:${v.line} ${v.code}`).join('; ')}`);
  assert(result.scannedFiles.length > 0, '仓库扫描没有扫描到前端文件');
  return `扫描 ${result.scannedFiles.length} 个文件，违规 0`;
});

caseRun('AC02', 'AC02-hardcoded-color-fixture-is-blocked', () => {
  const path = 'platform/identity/web/roles/HardcodedColor.tsx';
  const result = evaluateFileWithContext(context, path, fixture('invalid/hardcoded-color.tsx'));
  assert(!result.ok, '硬编码颜色夹具应阻断');
  const hit = assertLocatable(result.violations, 'HARDCODED_VISUAL_CONSTANT', path);
  assert(hit.line === 5, `应定位到第 5 行，实际 ${hit.line}`);
  return `${hit.file}:${hit.line}:${hit.column} -> ${hit.replacement}`;
});

caseRun('AC02', 'AC02-global-style-fixture-is-blocked', () => {
  const path = 'platform/identity/web/roles/global.css';
  const result = evaluateFileWithContext(context, path, fixture('invalid/global-style.css'));
  assert(!result.ok, '全局样式夹具应阻断');
  const hit = assertLocatable(result.violations, 'GLOBAL_STYLE_OVERRIDE', path);
  assert(hit.line >= 1, '全局样式缺少行号');
  return `${hit.file}:${hit.line} -> ${hit.replacement}`;
});

caseRun('AC02', 'AC02-bypass-template-fixture-is-blocked', () => {
  const path = 'platform/identity/web/roles/BypassTemplate.tsx';
  const result = evaluateFileWithContext(context, path, fixture('invalid/bypass-template.tsx'));
  assert(!result.ok, '绕开模板夹具应阻断');
  const hit = assertLocatable(result.violations, 'BYPASS_HH_TEMPLATE', path, 'HHList');
  return `${hit.file}:${hit.line}:${hit.column} -> ${hit.replacement}`;
});

caseRun('AC02', 'AC02-baseline-modification-fixture-is-blocked', () => {
  const baselinePath = 'docs/07-测试与验收/基线/ui/home-1440.png';
  const violations = checkBaseline(context, [{ path: baselinePath, status: 'M' }]);
  const hit = assertLocatable(violations, 'BASELINE_MODIFIED', baselinePath, '独立评审');
  const policyChange = checkBaseline(context, [{ path: 'build/web/rules/ui-baseline.json' }]);
  assert(policyChange.some((v) => v.code === 'BASELINE_MODIFIED'), '修改 ui-baseline.json 应阻断');
  const blocked = evaluateFileWithContext(context, 'platform/identity/web/roles/LegalPage.tsx',
    fixture('legal/standard-page.tsx'), [{ path: baselinePath }]);
  assert(!blocked.ok, '变更集触碰基准时即使源码合法也必须阻断');
  return `${hit.file}:${hit.line} -> ${hit.replacement}`;
});

caseRun('AC02', 'AC02-extra-ui-library-fixture-is-blocked', () => {
  const path = 'platform/identity/web/roles/ExtraUiLibrary.tsx';
  const result = evaluateFileWithContext(context, path, fixture('invalid/extra-ui-library.tsx'));
  assert(!result.ok, '额外 UI 库夹具应阻断');
  const hit = assertLocatable(result.violations, 'EXTRA_UI_LIBRARY', path, '白名单');
  assert(hit.line === 3, `应定位到第 3 行，实际 ${hit.line}`);
  return `${hit.file}:${hit.line}:${hit.column} -> ${hit.replacement}`;
});

caseRun('AC02', 'AC02-five-fixtures-block-independently', () => {
  const cases: Array<{ code: string; path: string; content: string; changes?: Array<{ path: string }> }> = [
    { code: 'HARDCODED_VISUAL_CONSTANT', path: 'platform/identity/web/roles/C1.tsx', content: fixture('invalid/hardcoded-color.tsx') },
    { code: 'GLOBAL_STYLE_OVERRIDE', path: 'platform/identity/web/roles/global.css', content: fixture('invalid/global-style.css') },
    { code: 'BYPASS_HH_TEMPLATE', path: 'platform/identity/web/roles/C3.tsx', content: fixture('invalid/bypass-template.tsx') },
    { code: 'BASELINE_MODIFIED', path: 'platform/identity/web/roles/C4.tsx', content: fixture('legal/standard-page.tsx'), changes: [{ path: 'docs/07-测试与验收/基线/ui/home-1440.png' }] },
    { code: 'EXTRA_UI_LIBRARY', path: 'platform/identity/web/roles/C5.tsx', content: fixture('invalid/extra-ui-library.tsx') },
  ];
  const codes = cases.map((item) => {
    const result = evaluateFileWithContext(context, item.path, item.content, item.changes || []);
    assert(!result.ok, `${item.code} 夹具未阻断`);
    assert(result.violations.some((v) => v.code === item.code), `${item.code} 夹具未命中预期阻断码`);
    return item.code;
  });
  return `独立阻断 ${codes.join(' / ')}`;
});

caseRun('AC02', 'AC02-missing-or-tampered-baseline-is-blocked', () => {
  const legalPath = 'platform/identity/web/directory/LegalPage.tsx';
  const legal = fixture('legal/standard-page.tsx');
  const missing = evaluateFileWithContext({ ...context, baseline: null, baselineError: 'BASELINE_MISSING' }, legalPath, legal);
  assert(!missing.ok && missing.violations.some((v) => v.code === 'BASELINE_MISSING'), '缺少基准必须阻断');
  const tampered = evaluateFileWithContext({ ...context, baseline: null, baselineError: 'BASELINE_DIGEST_MISMATCH' }, legalPath, legal);
  assert(!tampered.ok && tampered.violations.some((v) => v.code === 'BASELINE_DIGEST_MISMATCH'), '策略摘要不一致必须阻断');
  assert(!context.baselineError, `真实仓库基准校验失败：${context.baselineError}`);
  const result = summarize(missing.violations, missing.scannedFiles);
  assert(!result.ok, '汇总结果必须为阻断');
  return '缺基准与摘要篡改均阻断';
});

// 输出规则：每条用例必须属于 AC01/AC02，未执行任何用例视为非零退出。
const total = Object.values(groups).reduce((sum, group) => sum + Object.keys(group).length, 0);
const passed = Object.values(groups).reduce(
  (sum, group) => sum + Object.values(group).filter((row) => row.status === 'passed').length, 0);
process.stdout.write(JSON.stringify({
  task: 'U09',
  total_cases: total,
  total_passed: passed,
  groups,
}, null, 2));
process.exitCode = total > 0 && passed === total ? 0 : 1;
