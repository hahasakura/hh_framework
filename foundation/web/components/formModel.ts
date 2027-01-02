/**
 * U04 表单与标准操作区模型：字段定义、校验与错误收敛、忙碌锁与失败保留策略。
 * 纯函数与类型契约，组件与检查器共用。
 */

export type FieldType = 'text' | 'textarea' | 'select' | 'readonly';

export interface FieldOption {
  label: string;
  value: string;
}

export interface FieldDef {
  name: string;
  label: string;
  type: FieldType;
  required?: boolean;
  options?: readonly FieldOption[];
  maxLength?: number;
  placeholder?: string;
  help?: string;
  /** 敏感字段：会话过期、无权或拒绝时清空，不保留在表单状态。 */
  sensitive?: boolean;
  /** 自定义校验，返回错误文案或 null。 */
  validate?: (value: unknown, values: Record<string, unknown>) => string | null;
}

export type Values = Record<string, unknown>;
export type FieldErrors = Record<string, string>;

export const MAX_ERROR_LENGTH = 200;
export const REASON_REQUIRED_MESSAGE = '请填写变更原因';
export const CONFLICT_MESSAGE = '数据版本冲突，请刷新后重试';
export const EMPTY_CHANGES_MESSAGE = '暂无变更内容';
export const UPLOAD_EMPTY_MESSAGE = '暂无上传文件';
export const UPLOAD_INTERRUPTED_MESSAGE = '上传中断，可重试';

export interface DiffItem {
  id: string;
  label: string;
  before: string;
  after: string;
  conflict?: boolean;
}

export interface FileView {
  id: string;
  name: string;
  size?: number;
  status: 'pending' | 'uploading' | 'interrupted' | 'failed' | 'done';
  progress?: number;
  error?: string;
}

/** 错误文案统一裁剪到 200 字，避免超长错误撑破布局或泄露无界内容。 */
export function normalizeError(message: string | null | undefined): string {
  const text = (message ?? '').trim();
  return text.length > MAX_ERROR_LENGTH ? text.slice(0, MAX_ERROR_LENGTH) : text;
}

export function isEmptyValue(value: unknown): boolean {
  return value === undefined || value === null || (typeof value === 'string' && value.trim() === '');
}

/** 按字段声明的顺序校验，返回逐字段错误；只读字段不参与校验。 */
export function validateFields(fields: readonly FieldDef[], values: Values): FieldErrors {
  const errors: FieldErrors = {};
  for (const field of fields) {
    if (field.type === 'readonly') continue;
    const raw = values[field.name];
    if (isEmptyValue(raw)) {
      if (field.required) {
        errors[field.name] = field.type === 'select' ? `请选择${field.label}` : `请填写${field.label}`;
      }
      continue;
    }
    const text = typeof raw === 'string' ? raw.trim() : String(raw);
    if (field.maxLength && text.length > field.maxLength) {
      errors[field.name] = normalizeError(`${field.label}不能超过${field.maxLength}个字符`);
      continue;
    }
    if (field.validate) {
      const custom = field.validate(raw, values);
      if (custom) errors[field.name] = normalizeError(custom);
    }
  }
  return errors;
}

/** 返回第一个错误字段名，用于无效项聚焦。 */
export function firstErrorField(fields: readonly FieldDef[], errors: FieldErrors): string | null {
  for (const field of fields) {
    if (errors[field.name]) return field.name;
  }
  return null;
}

/** 表单初始值拷贝；只读字段保留源值展示。 */
export function initialValues(fields: readonly FieldDef[], initial: Values = {}): Values {
  const values: Values = {};
  for (const field of fields) {
    values[field.name] = initial[field.name] ?? '';
  }
  return values;
}

/** 拒绝/无权时只清空敏感字段，合法非敏感输入保留供用户修改后重试。 */
export function clearSensitiveValues(fields: readonly FieldDef[], values: Values): Values {
  const next: Values = { ...values };
  for (const field of fields) {
    if (field.sensitive) next[field.name] = '';
  }
  return next;
}

/** 服务端拒绝错误识别：用于清理敏感字段与区分冲突。 */
export interface SubmitFailure {
  code?: string;
  message?: string;
  requestId?: string;
}

export function classifyFailure(error: unknown): SubmitFailure {
  if (error && typeof error === 'object') {
    const value = error as Record<string, unknown>;
    const text = typeof value.message === 'string' ? value.message : String(value.message ?? '提交失败');
    return {
      code: typeof value.code === 'string' ? value.code : undefined,
      // 空错误消息也回退到通用文案，避免表单失败后无可见反馈
      message: normalizeError(text) || '提交失败',
      requestId: typeof value.requestId === 'string' ? value.requestId : undefined,
    };
  }
  return { message: normalizeError(typeof error === 'string' ? error : '提交失败') };
}

export function isSensitiveRejection(failure: SubmitFailure): boolean {
  return failure.code === 'FORBIDDEN' || failure.code === 'UNAUTHORIZED' || failure.code === 'SESSION_EXPIRED';
}

export function isVersionConflict(failure: SubmitFailure): boolean {
  return failure.code === 'VERSION_CONFLICT' || (failure.message ?? '').includes('版本冲突');
}

/** 变更确认：原因必填、存在冲突或阻塞时不可提交。 */
export function canConfirmChanges(changes: readonly DiffItem[], blocked: boolean, reason: string): boolean {
  if (blocked || changes.length === 0) return false;
  if (changes.some((change) => change.conflict)) return false;
  return reason.trim().length > 0;
}

export function hasConflict(changes: readonly DiffItem[]): boolean {
  return changes.some((change) => change.conflict);
}
