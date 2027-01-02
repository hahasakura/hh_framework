/**
 * U05 扩展组件注册表：业务扩展只能按稳定标识引用已注册 React 组件，
 * 不执行配置内脚本、不拼接动态代码、不注入原始 HTML。
 */
import React from 'react';

export type TemplateComponentProps = Record<string, unknown>;
export type RegisteredTemplateComponent = React.ComponentType<TemplateComponentProps>;

const COMPONENT_ID_PATTERN = /^[a-z][a-z0-9-]{1,31}$/;

/** 判断值是否为可注册的 React 组件，兼容函数组件与 memo/forwardRef 等对象型组件。 */
function isRenderableComponent(value: unknown): value is RegisteredTemplateComponent {
  if (typeof value === 'function') return true;
  if (typeof value !== 'object' || value === null) return false;
  return typeof (value as { $$typeof?: unknown }).$$typeof === 'symbol';
}

/** 内置可复用扩展组件：只读展示，不修改业务数据。 */
function StatusBadge({ value, tone }: TemplateComponentProps) {
  const text = value === undefined || value === null || value === '' ? '—' : String(value);
  const safeTone = tone === 'danger' || tone === 'success' || tone === 'warning' ? tone : 'default';
  return (
    <span className={`hh-ext-badge hh-ext-badge-${safeTone}`} data-ext="status-badge">
      {text}
    </span>
  );
}

function CopyableText({ value, label }: TemplateComponentProps) {
  const text = value === undefined || value === null || value === '' ? '—' : String(value);
  return (
    <span className="hh-ext-copy" data-ext="copyable-text" aria-label={typeof label === 'string' ? label : undefined}>
      {text}
    </span>
  );
}

function LinkSummary({ value, label }: TemplateComponentProps) {
  const text = value === undefined || value === null || value === '' ? '—' : String(value);
  return (
    <span className="hh-ext-link-summary" data-ext="link-summary">
      {typeof label === 'string' && label ? <span className="hh-ext-link-label">{label}：</span> : null}
      <span className="hh-ext-link-value">{text}</span>
    </span>
  );
}

const registry = new Map<string, RegisteredTemplateComponent>([
  ['status-badge', StatusBadge],
  ['copyable-text', CopyableText],
  ['link-summary', LinkSummary],
]);

/** 注册扩展组件；非法标识或非组件值拒绝注册，返回是否成功。 */
export function registerTemplateComponent(id: string, component: RegisteredTemplateComponent): boolean {
  if (typeof id !== 'string' || !COMPONENT_ID_PATTERN.test(id)) return false;
  if (!isRenderableComponent(component)) return false;
  registry.set(id, component);
  return true;
}

export function isRegisteredTemplateComponent(id: unknown): id is string {
  return typeof id === 'string' && registry.has(id);
}

export function resolveTemplateComponent(id: unknown): RegisteredTemplateComponent | null {
  if (typeof id !== 'string') return null;
  return registry.get(id) ?? null;
}

export function registeredTemplateComponentIds(): string[] {
  return [...registry.keys()].sort();
}

export { COMPONENT_ID_PATTERN };
