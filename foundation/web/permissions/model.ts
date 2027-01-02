/**
 * U06 页面授权模型：由服务端会话摘要与授权结果驱动路由可见性、菜单、记录级动作与字段展示。
 * 纯函数实现，默认拒绝：未获服务端授权的能力一律不展示、不执行。
 */

import type { FieldPolicyView, MenuView, NavigationView, PermissionView } from '../auth-sdk/session';

export type GuardPhase = 'loading' | 'ok' | 'empty' | 'denied' | 'expired' | 'failed' | 'conflict';

export const RECORD_DENIED_MESSAGE = '当前记录不允许执行该操作';
export const PAGE_DENIED_MESSAGE = '无权访问该页面，已隐藏正文内容';
export const PAGE_EXPIRED_MESSAGE = '页面上下文已过期，请刷新后重试';
export const MAX_AUTH_REDIRECT_ATTEMPTS = 1;
export const MASKED_TEXT = '••••••';

export interface AccessInput {
  authenticated: boolean;
  sessionExpired?: boolean;
  /** 当前上下文已过期或被服务端拒绝。 */
  contextExpired?: boolean;
  /** 服务端返回的有效动作列表。 */
  actions: readonly string[];
  /** 访问页面或记录所需动作；缺省只要求已认证。 */
  requiredAction?: string;
  /** 请求失败阶段由调用方显式传入。 */
  failed?: boolean;
  loading?: boolean;
  empty?: boolean;
}

/** 判定页面或记录是否可访问；失权、过期与失败严格区分，不互相降级。 */
export function evaluateAccess(input: AccessInput): GuardPhase {
  if (input.loading) return 'loading';
  if (input.failed) return 'failed';
  if (input.sessionExpired || input.contextExpired) return 'expired';
  if (!input.authenticated) return 'denied';
  if (input.requiredAction && !canPerformAction(input.actions, input.requiredAction)) return 'denied';
  if (input.empty) return 'empty';
  return 'ok';
}

/** 动作是否已获服务端授权；空动作或未授权一律拒绝。 */
export function canPerformAction(grantedActions: readonly string[], actionId: string): boolean {
  if (typeof actionId !== 'string' || !actionId) return false;
  return Array.isArray(grantedActions) && grantedActions.includes(actionId);
}

/** 过滤可见菜单：菜单由服务端导航结果（API-012）下发，仅保留启用且标识完整的项。 */
export function visibleMenus(menus: readonly MenuView[]): MenuView[] {
  if (!Array.isArray(menus)) return [];
  return menus.filter((menu) => Boolean(menu?.resourceId) && Boolean(menu?.name) && menu.enabled);
}

/** 过滤可见动作：只展示服务端下发的动作，不合并客户端请求或本地配置。 */
export function visibleActionIds(grantedActions: readonly string[], candidateActions: readonly string[]): string[] {
  return (candidateActions ?? []).filter((actionId) => canPerformAction(grantedActions, actionId));
}

export interface ProjectedFields {
  /** 允许展示的字段值；DENY 字段不出现，MASK 字段替换为掩码。 */
  values: Record<string, unknown>;
  masked: string[];
  hidden: string[];
}

/**
 * 按服务端字段策略投影记录：未声明 READ 策略的字段默认隐藏（失败关闭），
 * DENY 字段不进入 DOM，MASK 字段替换为掩码，只有 ALLOW 才展示原值。
 */
export function projectFields(
  item: Record<string, unknown>,
  fields: readonly string[],
  policies: readonly FieldPolicyView[],
  actionId: string,
): ProjectedFields {
  const values: Record<string, unknown> = {};
  const masked: string[] = [];
  const hidden: string[] = [];
  for (const field of fields ?? []) {
    const matched = (policies ?? []).filter(
      (policy) =>
        policy &&
        policy.field === field &&
        policy.usage === 'READ' &&
        (policy.actionId === actionId || policy.actionId === '*'),
    );
    // 同一字段存在 DENY 时优先拒绝，其次 MASK，最后 ALLOW
    const deny = matched.find((policy) => policy.effect === 'DENY');
    const mask = matched.find((policy) => policy.effect === 'MASK');
    const allow = matched.find((policy) => policy.effect === 'ALLOW');
    if (deny || (!mask && !allow)) {
      hidden.push(field);
      continue;
    }
    if (mask) {
      values[field] = MASKED_TEXT;
      masked.push(field);
      continue;
    }
    values[field] = item?.[field];
  }
  return { values, masked, hidden };
}

/** 从导航视图中裁剪出当前动作可见的菜单与字段策略。 */
export function authorizeNavigation(
  navigation: NavigationView | null,
  permissions: PermissionView | null,
): { actions: string[]; menus: MenuView[]; fields: FieldPolicyView[]; revision: number } {
  const actions = permissions?.actions ?? navigation?.actions ?? [];
  return {
    actions: [...actions],
    menus: visibleMenus(navigation?.menus ?? []),
    fields: [...(navigation?.fields ?? [])],
    revision: permissions?.revision ?? 0,
  };
}

export interface RedirectDecision {
  /** 是否允许发起认证跳转；同一页面上下文只允许一次，避免重定向循环。 */
  allowed: boolean;
  attempts: number;
  reason?: string;
}

/**
 * 认证跳转节流：过期或拒绝时最多跳转一次，已尝试过则返回 false，
 * 由页面给出可理解反馈而不是循环重定向。
 */
export function planAuthRedirect(attempts: number, target: string): RedirectDecision {
  // 拒绝反斜杠及空白/控制字符，避免浏览器把 `/\evil` 归一化为协议相对外域地址
  if (
    !target ||
    typeof target !== 'string' ||
    !target.startsWith('/') ||
    target.startsWith('//') ||
    target.includes('\\') ||
    /[\u0000-\u001f\u007f\s]/.test(target)
  ) {
    return { allowed: false, attempts, reason: '跳转目标不是站内登记路径' };
  }
  if (attempts >= MAX_AUTH_REDIRECT_ATTEMPTS) {
    return { allowed: false, attempts, reason: '已达到跳转上限，请手动刷新或重新登录' };
  }
  return { allowed: true, attempts: attempts + 1 };
}

/** 记录级动作守卫：未授权时返回拒绝反馈，不触发写入或跳转。 */
export function checkRecordAction(
  grantedActions: readonly string[],
  actionId: string,
  recordContextValid = true,
): { allowed: boolean; message?: string } {
  if (!recordContextValid) {
    return { allowed: false, message: PAGE_EXPIRED_MESSAGE };
  }
  if (!canPerformAction(grantedActions, actionId)) {
    return { allowed: false, message: RECORD_DENIED_MESSAGE };
  }
  return { allowed: true };
}
