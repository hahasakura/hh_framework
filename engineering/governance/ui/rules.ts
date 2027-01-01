/**
 * U09 样式和组件约束静态规则。
 *
 * 入口契约：源文件和登记组件 -> 文件、行、替代组件。
 * 只做只读静态分析，不执行被测源码、不联网、不修改视觉基准。
 */

import { createHash } from 'node:crypto';
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs';
import { join, relative, sep } from 'node:path';

export interface UiPolicy {
  version: string;
  ruleVersion: string;
  frameworkPrefixes: string[];
  standardPrefixes: string[];
  sandboxPrefixes: string[];
  extensionsManifest: string;
  scanRoots: string[];
  excludePatterns: string[];
  controlAllowlist: { antd: string[]; pro: string[]; icons: string[] };
  standardAllowed: { antd: string[]; pro: string[]; icons: string[] };
  bypassTemplateReplacements: {
    antd: Record<string, string>;
    pro: Record<string, string>;
    icons: Record<string, string>;
  };
  extraUiLibraries: string[];
  extraUiHeuristic: string;
  globalStyleSelectors: string[];
  baseline: { manifest: string; protectedPrefixes: string[] };
  policyProtectedPrefixes: string[];
}

export interface UiExtension {
  path: string;
  owner: string;
  reason: string;
  expiresAt?: string | null;
}

export interface ExtensionManifest {
  version: string;
  extensions: UiExtension[];
}

export interface UiBaseline {
  version: string;
  policyDigest: string;
  policyPath: string;
  protectedPrefixes: string[];
  note: string;
}

export interface Violation {
  rule: string;
  code: string;
  file: string;
  line: number;
  column: number;
  message: string;
  replacement: string;
  zone: string;
}

export interface CheckResult {
  ok: boolean;
  violations: Violation[];
  scannedFiles: string[];
}

export interface ChangeEntry {
  path: string;
  old_path?: string;
  status?: string;
}

type Zone = 'framework' | 'standard' | 'extension' | 'sandbox' | 'unknown';

interface Token {
  kind: 'ident' | 'string' | 'number' | 'punct';
  value: string;
  line: number;
  column: number;
  index: number;
}

interface ParsedImport {
  specifier: string;
  names: string[];
  line: number;
  column: number;
}

interface ParsedImports {
  imports: ParsedImport[];
  moduleTokenIndexes: Set<number>;
}

export interface EngineContext {
  policy: UiPolicy;
  extensions: ExtensionManifest;
  baseline: UiBaseline | null;
  baselineError: string | null;
}

const COLOR_LITERAL = /#[0-9a-fA-F]{3,8}\b|(?:rgb|rgba|hsl|hsla)\s*\(/i;
const DIMENSION_LITERAL = /^\s*-?\d+(?:\.\d+)?(?:px|rem|em|vh|vw|vmin|vmax|pt|ms|s|%)?\s*$/;
const NUMERIC_CSS_UNIT = /(?:\b\d+(?:\.\d+)?(?:px|rem|em|vh|vw|vmin|vmax|pt)\b)/i;
const GLOBAL_STYLE_CALLS = new Set(['createGlobalStyle', 'injectGlobal']);

/** 统一路径分隔符并去掉前导 ./，用于稳定比较目录白名单。 */
export function normalizePath(value: string): string {
  let p = String(value || '').replace(/\\/g, '/');
  while (p.startsWith('./')) p = p.slice(2);
  return p;
}

function hasPrefix(path: string, prefix: string): boolean {
  const p = normalizePath(path);
  const base = normalizePath(prefix);
  return p === base || p.startsWith(base.endsWith('/') ? base : base + '/');
}

/** 规范化 JSON 用于摘要计算；数组保持顺序，对象键排序。 */
export function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(canonicalJson).join(',') + ']';
  if (value && typeof value === 'object') {
    const obj = value as Record<string, unknown>;
    return '{' + Object.keys(obj).sort().map((k) => JSON.stringify(k) + ':' + canonicalJson(obj[k])).join(',') + '}';
  }
  return JSON.stringify(value);
}

export function sha256Text(text: string): string {
  return 'sha256:' + createHash('sha256').update(text, 'utf8').digest('hex');
}

export function loadEngine(root: string): EngineContext {
  const policyPath = join(root, 'build/web/rules/ui-policy.json');
  const policy = JSON.parse(readFileSync(policyPath, 'utf8')) as UiPolicy;
  const manifestPath = join(root, policy.extensionsManifest);
  const extensions = existsSync(manifestPath)
    ? (JSON.parse(readFileSync(manifestPath, 'utf8')) as ExtensionManifest)
    : { version: '0.0.0', extensions: [] };
  const baselinePath = join(root, policy.baseline.manifest);
  let baseline: UiBaseline | null = null;
  let baselineError: string | null = null;
  if (!existsSync(baselinePath)) {
    baselineError = 'BASELINE_MISSING';
  } else {
    try {
      baseline = JSON.parse(readFileSync(baselinePath, 'utf8')) as UiBaseline;
      const digest = sha256Text(readFileSync(policyPath, 'utf8'));
      if (!baseline.policyDigest || baseline.policyDigest !== digest) baselineError = 'BASELINE_DIGEST_MISMATCH';
    } catch (_err) {
      baseline = null;
      baselineError = 'BASELINE_INVALID';
    }
  }
  return { policy, extensions, baseline, baselineError };
}

/** 按目录白名单区分 HH 封装、标准业务页、登记扩展区与演示沙箱。 */
export function classifyZone(path: string, policy: UiPolicy, extensions: ExtensionManifest): Zone {
  const p = normalizePath(path);
  for (const ext of extensions.extensions || []) {
    if (ext && ext.path && hasPrefix(p, ext.path)) return 'extension';
  }
  if (policy.frameworkPrefixes.some((prefix) => hasPrefix(p, prefix))) return 'framework';
  if (policy.sandboxPrefixes.some((prefix) => hasPrefix(p, prefix))) return 'sandbox';
  if (p.startsWith('extensions/')) return 'unknown';
  if (policy.standardPrefixes.some((prefix) => hasPrefix(p, prefix))) return 'standard';
  return 'unknown';
}

function makeViolation(code: string, file: string, line: number, column: number,
                       message: string, replacement: string, zone: Zone): Violation {
  return {
    rule: 'U09',
    code,
    file: normalizePath(file),
    line: Math.max(1, line || 1),
    column: Math.max(1, column || 1),
    message,
    replacement,
    zone,
  };
}

/** 轻量 TypeScript/TSX 词法分析：跳过注释但保留行列，用于导入与字面量定位。 */
export function tokenize(source: string): Token[] {
  const tokens: Token[] = [];
  let i = 0;
  let line = 1;
  let column = 1;
  const n = source.length;
  const advance = (ch: string) => {
    if (ch === '\n') {
      line += 1;
      column = 1;
    } else {
      column += 1;
    }
  };
  const push = (kind: Token['kind'], value: string, tokenLine: number, tokenColumn: number) => {
    tokens.push({ kind, value, line: tokenLine, column: tokenColumn, index: tokens.length });
  };
  while (i < n) {
    const ch = source[i];
    if (ch === '\n' || ch === ' ' || ch === '\t' || ch === '\r') {
      advance(ch);
      i += 1;
      continue;
    }
    if (ch === '/' && source[i + 1] === '/') {
      while (i < n && source[i] !== '\n') {
        advance(source[i]);
        i += 1;
      }
      continue;
    }
    if (ch === '/' && source[i + 1] === '*') {
      advance(source[i]); advance(source[i + 1]);
      i += 2;
      while (i < n && !(source[i] === '*' && source[i + 1] === '/')) {
        advance(source[i]);
        i += 1;
      }
      if (i < n) {
        advance(source[i]); advance(source[i + 1]);
        i += 2;
      }
      continue;
    }
    if (ch === '\'' || ch === '"' || ch === '`') {
      const quote = ch;
      const startLine = line;
      const startColumn = column;
      let value = '';
      advance(ch);
      i += 1;
      while (i < n && source[i] !== quote) {
        const current = source[i];
        if (current === '\\' && i + 1 < n) {
          value += source[i + 1];
          advance(current);
          advance(source[i + 1]);
          i += 2;
          continue;
        }
        value += current;
        advance(current);
        i += 1;
      }
      if (i < n) {
        advance(source[i]);
        i += 1;
      }
      push('string', value, startLine, startColumn);
      continue;
    }
    if (/[A-Za-z_$]/.test(ch)) {
      const startLine = line;
      const startColumn = column;
      let value = '';
      while (i < n && /[A-Za-z0-9_$]/.test(source[i])) {
        value += source[i];
        advance(source[i]);
        i += 1;
      }
      push('ident', value, startLine, startColumn);
      continue;
    }
    if (/[0-9]/.test(ch) || (ch === '.' && /[0-9]/.test(source[i + 1] || ''))) {
      const startLine = line;
      const startColumn = column;
      let value = '';
      while (i < n && /[0-9.]/.test(source[i])) {
        value += source[i];
        advance(source[i]);
        i += 1;
      }
      push('number', value, startLine, startColumn);
      continue;
    }
    push('punct', ch, line, column);
    advance(ch);
    i += 1;
  }
  return tokens;
}

function isPunct(token: Token | undefined, value: string): boolean {
  return !!token && token.kind === 'punct' && token.value === value;
}

function isIdent(token: Token | undefined, value?: string): boolean {
  return !!token && token.kind === 'ident' && (value === undefined || token.value === value);
}

function readNamedSpecifiers(tokens: Token[], start: number): { names: string[]; end: number } {
  const names: string[] = [];
  let i = start + 1;
  let expectName = true;
  while (i < tokens.length && !isPunct(tokens[i], '}')) {
    const tok = tokens[i];
    if (isPunct(tok, ',')) {
      expectName = true;
      i += 1;
      continue;
    }
    if (expectName && tok.kind === 'ident') {
      if (tok.value === 'type') {
        if (isPunct(tokens[i + 1], '{')) {
          i = readNamedSpecifiers(tokens, i + 1).end + 1;
          expectName = false;
          continue;
        }
        i += 2;
        continue;
      }
      names.push(tok.value);
      expectName = false;
    }
    i += 1;
  }
  return { names, end: i };
}

/** 从词法流解析静态 import、import() 与 require()，避免正则误伤注释/字符串。 */
export function parseImports(tokens: Token[]): ParsedImports {
  const imports: ParsedImport[] = [];
  const moduleTokenIndexes = new Set<number>();
  for (let i = 0; i < tokens.length; i += 1) {
    const tok = tokens[i];
    if (isIdent(tok, 'import')) {
      const next = tokens[i + 1];
      if (isPunct(next, '.') || isPunct(next, '(')) {
        if (isPunct(next, '(') && tokens[i + 2] && tokens[i + 2].kind === 'string') {
          const spec = tokens[i + 2];
          moduleTokenIndexes.add(spec.index);
          imports.push({ specifier: spec.value, names: ['*'], line: tok.line, column: tok.column });
        }
        continue;
      }
      if (isIdent(next, 'type')) continue;
      let j = i + 1;
      const names: string[] = [];
      let specToken: Token | null = null;
      while (j < tokens.length && j < i + 120) {
        const cur = tokens[j];
        if (cur.kind === 'string') {
          specToken = cur;
          break;
        }
        if (isPunct(cur, '{')) {
          const parsed = readNamedSpecifiers(tokens, j);
          names.push(...parsed.names);
          j = parsed.end + 1;
          continue;
        }
        if (cur.kind === 'ident' && cur.value !== 'from' && !names.includes(cur.value) && !isPunct(tokens[j - 1], '*')) {
          if (!names.includes('default:' + cur.value)) names.push('default:' + cur.value);
        }
        if (isPunct(cur, ';')) break;
        j += 1;
      }
      if (specToken) {
        moduleTokenIndexes.add(specToken.index);
        imports.push({ specifier: specToken.value, names, line: tok.line, column: tok.column });
        i = j;
      }
      continue;
    }
    if (isIdent(tok, 'require') && isPunct(tokens[i + 1], '(') && tokens[i + 2] && tokens[i + 2].kind === 'string') {
      const spec = tokens[i + 2];
      moduleTokenIndexes.add(spec.index);
      imports.push({ specifier: spec.value, names: ['*'], line: tok.line, column: tok.column });
      i += 3;
    }
  }
  return { imports, moduleTokenIndexes };
}

function packageRoot(specifier: string): string {
  if (specifier.startsWith('@')) {
    const parts = specifier.split('/');
    return parts.slice(0, 2).join('/');
  }
  return specifier.split('/')[0];
}

function wildcardMatch(value: string, pattern: string): boolean {
  const escaped = pattern.replace(/[.+^${}()|[\]\\]/g, '\\$&').replace(/\*/g, '.*');
  return new RegExp('^' + escaped + '$').test(value);
}

function isExtraUiLibrary(specifier: string, policy: UiPolicy): boolean {
  if (!specifier || specifier.startsWith('.') || specifier.startsWith('@/') || specifier.startsWith('/')) return false;
  if (specifier.startsWith('@hh/')) return false;
  if (specifier === 'antd' || specifier.startsWith('antd/')) return false;
  if (specifier === '@ant-design/pro-components' || specifier === '@ant-design/icons') return false;
  const root = packageRoot(specifier);
  if (policy.extraUiLibraries.some((pattern) => wildcardMatch(specifier, pattern) || wildcardMatch(root, pattern))) return true;
  let heuristic: RegExp;
  try {
    heuristic = new RegExp(policy.extraUiHeuristic, 'i');
  } catch (_err) {
    heuristic = /(mui|chakra|mantine|lucide-react|react-icons)/i;
  }
  const nonUi = ['react', 'react-dom', 'react-router', 'react-router-dom', 'umi', '@umijs', 'ahooks', '@testing-library', 'vitest', 'jsdom', 'typescript'];
  if (nonUi.some((name) => root === name || root.startsWith(name + '/'))) return false;
  return heuristic.test(root);
}

function uiPackageKind(specifier: string): 'antd' | 'pro' | 'icons' | null {
  if (specifier === 'antd' || specifier.startsWith('antd/')) return 'antd';
  if (specifier === '@ant-design/pro-components' || specifier.startsWith('@ant-design/pro-components/')) return 'pro';
  if (specifier === '@ant-design/icons' || specifier.startsWith('@ant-design/icons/')) return 'icons';
  return null;
}

function isSubpathUiImport(specifier: string, kind: 'antd' | 'pro' | 'icons'): boolean {
  if (kind === 'antd') return specifier.startsWith('antd/');
  if (kind === 'pro') return specifier.startsWith('@ant-design/pro-components/');
  return specifier.startsWith('@ant-design/icons/');
}

function allowedNames(kind: 'antd' | 'pro' | 'icons', policy: UiPolicy, zone: Zone): Set<string> {
  const source = zone === 'standard' ? policy.standardAllowed : policy.controlAllowlist;
  return new Set(source[kind] || []);
}

function replacementFor(kind: 'antd' | 'pro' | 'icons', name: string, policy: UiPolicy): string | null {
  if (kind === 'icons') {
    const icons = policy.bypassTemplateReplacements.icons || {};
    return icons['*'] || icons[name] || null;
  }
  return (policy.bypassTemplateReplacements[kind] as Record<string, string>)[name] || null;
}

function scanStylesAndConstants(path: string, zone: Zone, source: string, tokens: Token[],
                                moduleTokenIndexes: Set<number>): Violation[] {
  if (zone === 'framework' || zone === 'sandbox') return [];
  const out: Violation[] = [];
  for (let i = 0; i < tokens.length; i += 1) {
    const tok = tokens[i];
    if (moduleTokenIndexes.has(tok.index)) continue;
    if (tok.kind === 'string') {
      if (COLOR_LITERAL.test(tok.value)) {
        out.push(makeViolation('HARDCODED_VISUAL_CONSTANT', path, tok.line, tok.column,
          `硬编码颜色或颜色函数 "${tok.value.slice(0, 48)}" 不是设计变量`,
          '改用 foundation/web/tokens 语义变量（如 var(--hh-color-primary) 或 theme token）', zone));
      }
      if (tok.value.includes('!important')) {
        out.push(makeViolation('GLOBAL_STYLE_OVERRIDE', path, tok.line, tok.column,
          '内联样式使用 !important 全局覆盖',
          '移除 !important，使用 HH 模板/组件提供的样式扩展点', zone));
      }
    }
    if (tok.kind === 'ident' && GLOBAL_STYLE_CALLS.has(tok.value)) {
      out.push(makeViolation('GLOBAL_STYLE_OVERRIDE', path, tok.line, tok.column,
        `禁止调用 ${tok.value} 注入全局样式`,
        '仅在 foundation/web/tokens、theme 或受保护框架样式中维护全局变量', zone));
    }
    if (isIdent(tok, 'style') && isPunct(tokens[i + 1], '=') && isPunct(tokens[i + 2], '{') && isPunct(tokens[i + 3], '{')) {
      let depth = 2;
      let j = i + 4;
      let reported = false;
      while (j < tokens.length && depth > 0 && !reported) {
        const cur = tokens[j];
        if (isPunct(cur, '{')) depth += 1;
        else if (isPunct(cur, '}')) depth -= 1;
        if (depth > 0) {
          const literalLooksVisual = cur.kind === 'number'
            || (cur.kind === 'string' && DIMENSION_LITERAL.test(cur.value));
          if (literalLooksVisual) {
            out.push(makeViolation('HARDCODED_VISUAL_CONSTANT', path, cur.line, cur.column,
              `内联样式常量 "${cur.value}" 绕开设计变量`,
              '改用 HH 模板内置样式或 CSS 变量（var(--hh-space-*) / var(--hh-color-*)）', zone));
            reported = true;
          }
        }
        j += 1;
      }
    }
  }
  return out;
}

function stripCssComments(source: string): string {
  return source.replace(/\/\*[\s\S]*?\*\//g, (m) => m.replace(/[^\n]/g, ' '));
}

function scanCssFile(path: string, zone: Zone, source: string, globalSelectors: string[]): Violation[] {
  if (zone === 'framework' || zone === 'sandbox') return [];
  const out: Violation[] = [];
  const lines = stripCssComments(source).split('\n');
  const selectorPattern = new RegExp('(^|[},])\\s*(' + globalSelectors.map((s) => s.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')).join('|') + ')\\b');
  for (let idx = 0; idx < lines.length; idx += 1) {
    const line = lines[idx];
    const lineNo = idx + 1;
    if (selectorPattern.test(line) || /!important/.test(line)) {
      out.push(makeViolation('GLOBAL_STYLE_OVERRIDE', path, lineNo, 1,
        '标准页面或扩展区禁止全局选择器 / !important 覆盖',
        '仅在 foundation/web/tokens、theme 或受保护框架样式维护全局样式；业务样式使用限定类名', zone));
    }
    const colorMatch = COLOR_LITERAL.exec(line);
    if (colorMatch) {
      out.push(makeViolation('HARDCODED_VISUAL_CONSTANT', path, lineNo, colorMatch.index + 1,
        `CSS 中出现硬编码颜色 "${colorMatch[0]}"`,
        '改用 var(--hh-color-*) 设计变量', zone));
    }
    const unitMatch = NUMERIC_CSS_UNIT.exec(line);
    if (unitMatch) {
      out.push(makeViolation('HARDCODED_VISUAL_CONSTANT', path, lineNo, unitMatch.index + 1,
        `CSS 中出现硬编码尺寸 "${unitMatch[0]}"`,
        '改用 var(--hh-space-*) / var(--hh-radius-*) 等设计变量或 clamp 响应式令牌', zone));
    }
  }
  return out;
}

/** 对单个源码文件执行目录分区、控件白名单、额外 UI 库、视觉常量与全局样式检查。 */
export function evaluateSource(path: string, source: string, policy: UiPolicy,
                               extensions: ExtensionManifest): Violation[] {
  const normalized = normalizePath(path);
  const zone = classifyZone(normalized, policy, extensions);
  if (zone === 'unknown') {
    if (normalized.startsWith('extensions/')) {
      return [makeViolation('UNREGISTERED_UI_ZONE', normalized, 1, 1,
        '扩展目录未在 build/web/rules/ui-extensions.json 登记',
        '先登记扩展目录的 owner、范围与理由后再使用白名单控件', zone)];
    }
    return [];
  }
  if (normalized.endsWith('.css')) {
    return scanCssFile(normalized, zone, source, policy.globalStyleSelectors);
  }
  if (!/\.(ts|tsx)$/.test(normalized)) return [];
  const tokens = tokenize(source);
  const parsed = parseImports(tokens);
  const violations: Violation[] = [];
  for (const imp of parsed.imports) {
    const specifier = imp.specifier;
    const kind = uiPackageKind(specifier);
    if (!kind) {
      if (isExtraUiLibrary(specifier, policy)) {
        violations.push(makeViolation('EXTRA_UI_LIBRARY', normalized, imp.line, imp.column,
          `引入未登记的额外 UI 库 "${specifier}"`,
          '只允许 HH 封装、登记扩展及白名单 antd/ProComponents；移除额外 UI 依赖', zone));
      }
      continue;
    }
    if (isSubpathUiImport(specifier, kind)) continue;
    const names = imp.names.filter((name) => !name.startsWith('default:'));
    const allowed = allowedNames(kind, policy, zone);
    for (const name of names) {
      if (name === '*') {
        violations.push(makeViolation('CONTROL_NOT_ALLOWLISTED', normalized, imp.line, imp.column,
          `禁止命名空间导入 UI 包 "${specifier}"`,
          '改用 HH 封装组件或显式白名单控件', zone));
        continue;
      }
      if (allowed.has(name)) continue;
      const mapped = replacementFor(kind, name, policy);
      if (zone === 'standard') {
        violations.push(makeViolation('BYPASS_HH_TEMPLATE', normalized, imp.line, imp.column,
          `标准业务页直接导入 ${specifier} 的 ${name}，绕开 HH 模板/公共交互`,
          mapped || (kind === 'antd' ? '使用 HH 封装或白名单基础控件' : '使用 HHList / HHDetail / HHForm / HHShell'), zone));
      } else {
        violations.push(makeViolation('CONTROL_NOT_ALLOWLISTED', normalized, imp.line, imp.column,
          `${zone === 'framework' ? 'HH 封装' : '登记扩展'}导入未列入白名单的控件 ${specifier}:${name}`,
          mapped || '改用白名单控件或补充登记扩展白名单', zone));
      }
    }
  }
  violations.push(...scanStylesAndConstants(normalized, zone, source, tokens, parsed.moduleTokenIndexes));
  return violations;
}

/** 校验变更集中是否改动视觉/规则基准；基准缺失或摘要不符直接阻断。 */
export function checkBaseline(context: EngineContext, changes: ChangeEntry[] = []): Violation[] {
  const out: Violation[] = [];
  if (context.baselineError || !context.baseline) {
    out.push(makeViolation(context.baselineError || 'BASELINE_MISSING', context.policy.baseline.manifest, 1, 1,
      context.baselineError === 'BASELINE_DIGEST_MISMATCH'
        ? 'UI 规则策略与受保护基准摘要不一致'
        : '缺少受保护 UI 基准或基准格式无效，不能放行',
      '恢复 build/web/rules/ui-baseline.json 并核对 ui-policy.json 摘要，禁止使用候选图自动更新基准', 'unknown'));
  }
  const protectedPrefixes = [...context.policy.baseline.protectedPrefixes];
  for (const change of changes || []) {
    for (const value of [change.path, change.old_path].filter(Boolean) as string[]) {
      const p = normalizePath(value);
      for (const prefix of protectedPrefixes) {
        if (hasPrefix(p, prefix) || p === normalizePath(prefix).replace(/\/$/, '')) {
          out.push(makeViolation('BASELINE_MODIFIED', p, 1, 1,
            `改动受保护视觉/规则基准 "${p}"`,
            '禁止修改正式基准或受保护策略；候选结果必须由独立评审后走基准维护流程', 'unknown'));
        }
      }
    }
  }
  return out;
}

/** 汇总一次检查结果：任一违规即阻断。 */
export function summarize(violations: Violation[], scannedFiles: string[]): CheckResult {
  return { ok: violations.length === 0, violations, scannedFiles };
}

/** 对单个虚拟或真实源文件检查并汇总。 */
export function evaluateFileWithContext(context: EngineContext, path: string, content: string,
                                        changes: ChangeEntry[] = []): CheckResult {
  const violations = [...checkBaseline(context, changes), ...evaluateSource(path, content, context.policy, context.extensions)];
  return summarize(violations, [normalizePath(path)]);
}

function isExcluded(relPath: string, patterns: string[]): boolean {
  const p = normalizePath(relPath);
  return patterns.some((pattern) => p.includes(normalizePath(pattern)) || p.startsWith(normalizePath(pattern).replace(/\/$/, '') + '/'));
}

function isTestSource(relPath: string): boolean {
  const p = normalizePath(relPath);
  return /(^|\/)(tests|__tests__)\//.test(p) || /\.(test|spec)\.[cm]?[jt]sx?$/.test(p) || /\.d\.ts$/.test(p);
}

function walkFiles(root: string, relPath: string, out: string[]): void {
  const abs = join(root, relPath);
  if (!existsSync(abs)) return;
  const stat = statSync(abs);
  if (stat.isDirectory()) {
    for (const entry of readdirSync(abs)) {
      if (entry === 'node_modules' || entry === '.git') continue;
      walkFiles(root, join(relPath, entry), out);
    }
    return;
  }
  if (stat.isFile()) out.push(normalizePath(relPath));
}

/** 扫描仓库前端根目录并评估全部源码。 */
export function evaluateRepository(root: string, options: { context?: EngineContext; changes?: ChangeEntry[] } = {}): CheckResult {
  const context = options.context || loadEngine(root);
  const violations: Violation[] = [...checkBaseline(context, options.changes || [])];
  const files: string[] = [];
  for (const scanRoot of context.policy.scanRoots) {
    walkFiles(root, scanRoot, files);
  }
  const scanned: string[] = [];
  for (const rel of [...new Set(files)].sort()) {
    if (isExcluded(rel, context.policy.excludePatterns) || isTestSource(rel)) continue;
    if (!/\.(ts|tsx|css)$/.test(rel)) continue;
    const zone = classifyZone(rel, context.policy, context.extensions);
    if (zone === 'unknown' && !rel.startsWith('extensions/')) continue;
    scanned.push(rel);
    const content = readFileSync(join(root, rel), 'utf8');
    violations.push(...evaluateSource(rel, content, context.policy, context.extensions));
  }
  return summarize(violations, scanned);
}

/** 相对绝对路径展示，便于报告定位文件。 */
export function relativeTo(root: string, file: string): string {
  return normalizePath(relative(root, file).split(sep).join('/'));
}
