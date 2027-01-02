/**
 * U05 列表与详情模板共享 schema：字段类型、查询归一、URL 非敏感序列化、
 * 操作标识白名单、请求序号防迟到与树/历史纯函数。
 * 组件与检查器共用同一份规则，不执行任何配置内脚本。
 */
import type { FieldDef, FieldOption, FieldType, Values } from '../components/formModel';
import { MAX_ERROR_LENGTH, normalizeError } from '../components/formModel';

export const ALLOWED_FIELD_TYPES: readonly FieldType[] = ['text', 'textarea', 'select', 'readonly'];
export const SENSITIVE_FILTER_PATTERN = /(token|password|secret|credential)/i;

/** 模板字段在 U04 FieldDef 基础上增加列表/查询/详情与已注册扩展组件声明。 */
export interface TemplateField extends FieldDef {
  /** 是否出现在查询工具栏，默认 true（只读或敏感字段除外）。 */
  queryable?: boolean;
  /** 是否出现在列表列，默认 true。 */
  listable?: boolean;
  /** 是否出现在详情区，默认 true。 */
  detailable?: boolean;
  /** 是否允许进入编辑表单，默认 true；扩展组件字段不进入 HHForm。 */
  editable?: boolean;
  /** 列表列宽（px）。 */
  width?: number;
  /** 已注册扩展组件的稳定标识，只按注册表查找，不执行配置脚本。 */
  component?: string;
  /** 传给已注册扩展组件的只读属性。 */
  componentProps?: Record<string, unknown>;
}

export interface Query {
  page: number;
  size: number;
  filters: Values;
}

export interface HistoryItem {
  id: string;
  seq: number;
  label: string;
  at: string;
}

export interface TreeNode {
  id: string;
  label: string;
  children?: TreeNode[];
}

export type ListPhase = 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';

export type SchemaIssueCode =
  | 'EMPTY_SCHEMA'
  | 'INVALID_FIELD'
  | 'INVALID_FIELD_NAME'
  | 'DUPLICATE_FIELD'
  | 'INVALID_FIELD_LABEL'
  | 'INVALID_FIELD_TYPE'
  | 'INVALID_OPTIONS'
  | 'INVALID_MAX_LENGTH'
  | 'INVALID_WIDTH'
  | 'UNREGISTERED_COMPONENT';

export interface SchemaIssue {
  path: string;
  code: SchemaIssueCode;
  message: string;
}

/** 模板配置被拒绝时抛出，携带稳定错误码与字段路径。 */
export class TemplateConfigError extends Error {
  code: SchemaIssueCode;
  path: string;

  constructor(issue: SchemaIssue) {
    super(`${issue.code}:${issue.path}:${issue.message}`);
    this.name = 'TemplateConfigError';
    this.code = issue.code;
    this.path = issue.path;
  }
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

/**
 * 校验类型化 schema：字段类型仅允许 ALLOWED_FIELD_TYPES，
 * 选择项合法、字段名唯一；带 component 的扩展必须已注册。
 */
export function validateTemplateFields(
  fields: unknown,
  isRegisteredComponent?: (id: string) => boolean,
): SchemaIssue[] {
  if (!Array.isArray(fields) || fields.length === 0) {
    return [{ path: 'fields', code: 'EMPTY_SCHEMA', message: '字段定义不能为空' }];
  }
  const issues: SchemaIssue[] = [];
  const seen = new Set<string>();
  fields.forEach((raw, index) => {
    const path = `fields[${index}]`;
    if (!isRecord(raw)) {
      issues.push({ path, code: 'INVALID_FIELD', message: '字段定义必须是对象' });
      return;
    }
    const name = typeof raw.name === 'string' ? raw.name.trim() : '';
    if (!name || !/^[A-Za-z][A-Za-z0-9_]*$/.test(name)) {
      issues.push({ path: `${path}.name`, code: 'INVALID_FIELD_NAME', message: '字段名必须为字母开头的标识符' });
    } else if (name === 'page' || name === 'size') {
      issues.push({ path: `${path}.name`, code: 'INVALID_FIELD_NAME', message: `字段名不能使用分页保留字：${name}` });
    } else if (seen.has(name)) {
      issues.push({ path: `${path}.name`, code: 'DUPLICATE_FIELD', message: `字段名重复：${name}` });
    } else {
      seen.add(name);
    }
    const label = typeof raw.label === 'string' ? raw.label.trim() : '';
    if (!label) {
      issues.push({ path: `${path}.label`, code: 'INVALID_FIELD_LABEL', message: '字段标签不能为空' });
    }
    if (typeof raw.type !== 'string' || !(ALLOWED_FIELD_TYPES as readonly string[]).includes(raw.type)) {
      issues.push({
        path: `${path}.type`,
        code: 'INVALID_FIELD_TYPE',
        message: `不支持的字段类型：${String(raw.type)}；仅允许 ${ALLOWED_FIELD_TYPES.join('/')}`,
      });
    }
    if (raw.type === 'select') {
      const options = raw.options;
      const validOptions = Array.isArray(options) && options.length > 0 && options.every((option) => {
        if (!isRecord(option)) return false;
        return typeof option.label === 'string' && option.label.trim() !== '' && typeof option.value === 'string';
      });
      if (!validOptions) {
        issues.push({ path: `${path}.options`, code: 'INVALID_OPTIONS', message: '选择字段必须提供非空且合法的选项列表' });
      }
    }
    if (raw.maxLength !== undefined && raw.maxLength !== null) {
      if (!Number.isInteger(raw.maxLength) || (raw.maxLength as number) <= 0) {
        issues.push({ path: `${path}.maxLength`, code: 'INVALID_MAX_LENGTH', message: 'maxLength 必须为正整数' });
      }
    }
    if (raw.width !== undefined && raw.width !== null) {
      if (typeof raw.width !== 'number' || !Number.isFinite(raw.width) || raw.width <= 0) {
        issues.push({ path: `${path}.width`, code: 'INVALID_WIDTH', message: '列宽必须为正数' });
      }
    }
    if (raw.component !== undefined && raw.component !== null) {
      const ok = typeof raw.component === 'string' && raw.component.trim() !== ''
        && Boolean(isRegisteredComponent?.(raw.component));
      if (!ok) {
        issues.push({
          path: `${path}.component`,
          code: 'UNREGISTERED_COMPONENT',
          message: `未注册扩展组件：${String(raw.component)}`,
        });
      }
    }
  });
  return issues;
}

/** 校验失败立即拒绝，用于模板入口避免渲染半配置页面。 */
export function assertValidTemplateConfig(
  fields: unknown,
  isRegisteredComponent?: (id: string) => boolean,
): asserts fields is TemplateField[] {
  const issues = validateTemplateFields(fields, isRegisteredComponent);
  if (issues.length > 0) throw new TemplateConfigError(issues[0]);
}

/** 将同一份模板字段转换为 HHForm 可消费的 FieldDef，不复制另一套业务定义。 */
export function toFormFields(fields: readonly TemplateField[]): FieldDef[] {
  return fields
    .filter((field) => field.editable !== false && !field.component)
    .map((field) => ({
      name: field.name,
      label: field.label,
      type: field.type,
      required: field.required,
      options: field.options ? field.options.map((option) => ({ ...option })) : undefined,
      maxLength: field.maxLength,
      placeholder: field.placeholder,
      help: field.help,
      sensitive: field.sensitive,
      validate: field.validate,
    }));
}

/** 查询工具栏使用的字段；只读、敏感与明确 queryable=false 的字段不采集筛选值。 */
export function queryFields(fields: readonly TemplateField[]): TemplateField[] {
  return fields.filter((field) => field.type !== 'readonly' && field.queryable !== false && !isSensitiveFilter(field));
}

/** 查询表单字段：筛选条件均为可选，不在前端以必填阻止查询。 */
export function toQueryFormFields(fields: readonly TemplateField[]): FieldDef[] {
  return toFormFields(queryFields(fields).map((field) => ({ ...field, required: false })));
}

export function isSensitiveFilter(field: Pick<TemplateField, 'name' | 'sensitive'>): boolean {
  return Boolean(field.sensitive) || SENSITIVE_FILTER_PATTERN.test(field.name);
}

/** 仅保留已知、可查询、非敏感字段的筛选值；未知键与敏感值一律丢弃。 */
export function sanitizeFilters(fields: readonly TemplateField[], values: Values | null | undefined): Values {
  const allowed = new Map(queryFields(fields).map((field) => [field.name, field]));
  const next: Values = {};
  if (!isRecord(values)) return next;
  for (const [key, raw] of Object.entries(values)) {
    // 分页参数与筛选字段共用 URL 键空间，保留键不得进入筛选或覆盖分页
    if (key === 'page' || key === 'size') continue;
    if (!allowed.has(key)) continue;
    if (raw === undefined || raw === null) continue;
    if (typeof raw === 'string') {
      const trimmed = raw.trim();
      if (trimmed !== '') next[key] = trimmed;
    } else if (typeof raw === 'number' || typeof raw === 'boolean') {
      next[key] = raw;
    }
  }
  return next;
}

export function normalizeQuery(fields: readonly TemplateField[], input: Partial<Query> = {}): Query {
  const size = Number.isInteger(input.size) && (input.size as number) > 0 && (input.size as number) <= 500
    ? (input.size as number)
    : 20;
  const page = Number.isInteger(input.page) && (input.page as number) >= 1 ? (input.page as number) : 1;
  return { page, size, filters: sanitizeFilters(fields, input.filters) };
}

/** 切换筛选条件必须回到第一页，避免沿用旧页码读取空页。 */
export function queryWithFilters(fields: readonly TemplateField[], current: Partial<Query>, draft: Values): Query {
  const base = normalizeQuery(fields, current);
  return { ...base, page: 1, filters: sanitizeFilters(fields, draft) };
}

export function resetQuery(fields: readonly TemplateField[], size = 20): Query {
  return normalizeQuery(fields, { page: 1, size, filters: {} });
}

/** 分页切换只改变页码，保留已归一化的筛选条件。 */
export function queryWithPage(fields: readonly TemplateField[], current: Partial<Query>, page: number): Query {
  const base = normalizeQuery(fields, current);
  const safePage = Number.isInteger(page) && page >= 1 ? page : 1;
  return { ...base, page: safePage };
}

/** URL 只保存页码、每页条数与已脱敏的非敏感筛选，不含任何凭据或敏感字段。 */
export function buildQuerySearch(fields: readonly TemplateField[], query: Partial<Query>): string {
  const safe = normalizeQuery(fields, query);
  const params = new URLSearchParams();
  params.set('page', String(safe.page));
  params.set('size', String(safe.size));
  for (const [key, value] of Object.entries(safe.filters)) params.set(key, String(value));
  return params.toString();
}

export function readQueryFromSearch(fields: readonly TemplateField[], search: string): Query {
  const params = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search);
  const rawFilters: Values = {};
  for (const [key, value] of params.entries()) {
    if (key === 'page' || key === 'size') continue;
    rawFilters[key] = value;
  }
  const page = Number.parseInt(params.get('page') ?? '', 10);
  const size = Number.parseInt(params.get('size') ?? '', 10);
  return normalizeQuery(fields, { page: Number.isFinite(page) ? page : 1, size: Number.isFinite(size) ? size : 20, filters: rawFilters });
}

/** 标签页内请求序号守卫：旧请求晚到时不覆盖当前状态。 */
export function createRequestGuard(): {
  next: () => number;
  isLatest: (ticket: number) => boolean;
  accept: <R>(ticket: number, apply: () => R) => R | undefined;
} {
  let latest = 0;
  return {
    next() {
      latest += 1;
      return latest;
    },
    isLatest(ticket: number) {
      return ticket === latest;
    },
    accept<R>(ticket: number, apply: () => R) {
      return ticket === latest ? apply() : undefined;
    },
  };
}

/** 列表状态优先级：无权最高（隐藏正文），其次失败、加载、空集合、正常。 */
export function resolveListPhase(input: {
  loading?: boolean;
  unauthorized?: boolean;
  error?: string | null;
  rowCount: number;
}): ListPhase {
  if (input.unauthorized) return 'unauthorized';
  if (input.error) return 'error';
  if (input.loading) return 'loading';
  if (input.rowCount <= 0) return 'empty';
  return 'ready';
}

export interface ActionDef {
  id: string;
  label: string;
  scope?: 'toolbar' | 'row';
  kind?: 'default' | 'primary' | 'danger';
  disabled?: boolean;
  permission?: string;
}

export interface RejectedAction {
  id: string;
  reason: string;
}

export interface ActionValidationResult {
  valid: ActionDef[];
  rejected: RejectedAction[];
}

export const DEFAULT_ALLOWED_ACTION_IDS: readonly string[] = ['view', 'create', 'edit', 'enable', 'disable', 'export'];
export const ACTION_ID_PATTERN = /^[a-z][a-z0-9-]{0,31}$/;

export function isAllowedActionId(id: unknown, allowedIds: readonly string[] = DEFAULT_ALLOWED_ACTION_IDS): id is string {
  return typeof id === 'string' && ACTION_ID_PATTERN.test(id) && allowedIds.includes(id);
}

/** 操作标识必须在白名单内且格式合法；非法项被拒绝，不渲染也不回调。 */
export function validateActions(
  actions: unknown,
  allowedIds: readonly string[] = DEFAULT_ALLOWED_ACTION_IDS,
): ActionValidationResult {
  if (!Array.isArray(actions)) return { valid: [], rejected: [] };
  const valid: ActionDef[] = [];
  const rejected: RejectedAction[] = [];
  const seen = new Set<string>();
  for (const raw of actions) {
    if (!isRecord(raw)) continue;
    const id = typeof raw.id === 'string' ? raw.id : '';
    const label = typeof raw.label === 'string' ? raw.label.trim() : '';
    if (!isAllowedActionId(id, allowedIds)) {
      rejected.push({ id: id || '(empty)', reason: '操作标识未登记或格式非法' });
      continue;
    }
    if (!label) {
      rejected.push({ id, reason: '操作名称不能为空' });
      continue;
    }
    if (seen.has(id)) {
      rejected.push({ id, reason: '操作标识重复' });
      continue;
    }
    seen.add(id);
    const scope = raw.scope === 'row' || raw.scope === 'toolbar' ? raw.scope : undefined;
    const kind = raw.kind === 'default' || raw.kind === 'primary' || raw.kind === 'danger' ? raw.kind : undefined;
    valid.push({
      id,
      label: normalizeError(label),
      scope,
      kind,
      disabled: Boolean(raw.disabled),
      permission: typeof raw.permission === 'string' ? raw.permission : undefined,
    });
  }
  return { valid, rejected };
}

export function historyEmptyMessage(): string {
  return '暂无历史记录';
}

/** 历史按服务端 seq 排序（默认升序，reverse 为倒序），不修改入参、只读展示。 */
export function sortHistory(events: readonly HistoryItem[], reverse = false): HistoryItem[] {
  const safe = Array.isArray(events) ? events.filter((item) => item && typeof item.id === 'string' && Number.isFinite(item.seq)) : [];
  return [...safe].sort((a, b) => {
    const delta = a.seq - b.seq;
    if (delta !== 0) return reverse ? -delta : delta;
    return a.id.localeCompare(b.id);
  });
}

/** 树搜索保留命中节点及其祖先路径，不修改原始节点树。 */
export function filterTree(nodes: readonly TreeNode[], keyword: string): TreeNode[] {
  const term = keyword.trim().toLowerCase();
  if (!term) return nodes.map((node) => ({ ...node, children: node.children ? [...node.children] : undefined }));
  const walk = (items: readonly TreeNode[]): TreeNode[] => {
    const result: TreeNode[] = [];
    for (const node of items) {
      const children = node.children ? walk(node.children) : [];
      if (node.label.toLowerCase().includes(term)) {
        result.push({ ...node, children: node.children ? node.children.map((child) => ({ ...child })) : undefined });
      } else if (children.length > 0) {
        result.push({ ...node, children });
      }
    }
    return result;
  };
  return walk(nodes);
}

export function findTreeNode(nodes: readonly TreeNode[], id: string): TreeNode | null {
  for (const node of nodes) {
    if (node.id === id) return node;
    if (node.children) {
      const found = findTreeNode(node.children, id);
      if (found) return found;
    }
  }
  return null;
}

/** 树选择切换时清空旧详情，只保留新节点的加载态。 */
export interface TreeSelectionState {
  activeId: string | null;
  detail: unknown | null;
  loading: boolean;
}

export function switchTreeSelection(previous: TreeSelectionState, nextId: string): TreeSelectionState {
  if (previous.activeId === nextId) return previous;
  return { activeId: nextId, detail: null, loading: true };
}

export { MAX_ERROR_LENGTH };
export type { FieldDef, FieldOption, FieldType, Values };
