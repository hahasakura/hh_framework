/**
 * U06 登录 SDK：只发起登录跳转、查询同源 BFF 会话、带 CSRF 保护的退出与租户切换。
 * 令牌换码与续期归 BFF，浏览器只保存内存态会话摘要与标签页上下文，不写任何浏览器存储。
 */

export type SessionPhase =
  | 'ok'
  | 'empty'
  | 'denied'
  | 'failed'
  | 'conflict'
  | 'expired'
  | 'stale'
  | 'rejected'
  | 'unknown'
  | 'pending';

/** 会话摘要：csrf 仅在 SDK 内部持有，不对外暴露，也不落盘。 */
export interface SessionSummary {
  poolId: string;
  userId: string;
  expiresAt: string;
}

/** 标签页上下文：每个标签只持有自己的 context_ref 与版本。 */
export interface TabContext {
  contextRef: string;
  expiresAt: string;
  revision: number;
  appId: string;
  entryId: string;
  tenantId: string;
  memberId: string;
  orgId: string;
}

export interface EntryView {
  entryId: string;
  appId: string;
  tenantId: string;
  memberId: string;
  orgId: string;
  name: string;
  launchKey: string;
}

export interface MenuView {
  resourceId: string;
  name: string;
  kind: string;
  enabled: boolean;
}

export type FieldUsage = 'READ' | 'WRITE' | 'SORT' | 'FILTER' | 'EXPORT';
export type FieldEffect = 'ALLOW' | 'MASK' | 'DENY';

export interface FieldPolicyView {
  policyId: string;
  field: string;
  usage: FieldUsage;
  effect: FieldEffect;
  actionId: string;
}

export interface NavigationView {
  actions: string[];
  menus: MenuView[];
  fields: FieldPolicyView[];
}

export interface PermissionView {
  actions: string[];
  revision: number;
}

export interface RequestResult<T> {
  status: SessionPhase;
  data?: T;
  code?: string;
  requestId?: string;
  message?: string;
  /** 旧请求或旧上下文被丢弃时置位，调用方不得采用其结果。 */
  stale?: boolean;
}

export interface StartLoginInput {
  entryId: string;
  poolId: string;
  returnKey: string;
}

export interface ContextInput {
  entryId: string;
  tenantId: string;
  memberId: string;
  orgId: string;
}

export interface WriteInput {
  method: 'POST' | 'PUT' | 'PATCH' | 'DELETE';
  path: string;
  body?: unknown;
  /** 调用方观测到的来源，用于同源写入校验；缺省取当前页面 origin。 */
  origin?: string;
  idempotencyKey?: string;
  /** 是否要求标签页上下文头，默认要求。 */
  scoped?: boolean;
}

export type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export interface SessionSdkOptions {
  /** 同源站内 API 前缀，例如 '/' 或 '/api'。 */
  apiBase: string;
  appId: string;
  configVersion: string;
  /** 服务端已核实的签发方 origin 白名单，外域一律拒绝。 */
  allowedIssuerOrigins: readonly string[];
  /** 当前页面 origin，用于来源校验。 */
  origin?: string;
  /** 扩展退出能力开关（P16）；未开启时不允许提交撤销请求。 */
  extendedLogoutEnabled?: boolean;
  fetchImpl?: FetchLike;
  now?: () => number;
  /** 会话过期、失权或拒绝时回调，用于清理页面旧敏感字段。 */
  onSensitiveCleared?: () => void;
}

export interface SessionSdkState {
  session: SessionSummary | null;
  context: TabContext | null;
  navigation: NavigationView | null;
  permissions: PermissionView | null;
  epoch: number;
  pending: string[];
}

export const CONFIG_VERSION_PATTERN = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
export const MAX_ERROR_LENGTH = 200;
export const CSRF_MISSING_MESSAGE = '缺少 CSRF 校验值，写入已拒绝';
export const ORIGIN_MISMATCH_MESSAGE = '请求来源与当前站点不符，写入已拒绝';
export const AUTH_REDIRECT_REJECTED_MESSAGE = '认证跳转地址未通过校验';
export const INVALID_CONFIG_MESSAGE = '运行配置版本无效，不能发起认证跳转';
export const CONTEXT_EXPIRED_MESSAGE = '页面上下文已过期，请刷新后重试';
export const CONTEXT_REQUIRED_MESSAGE = '缺少标签页上下文，请先切换入口或租户';
export const EXTENDED_LOGOUT_DISABLED_MESSAGE = '当前未启用扩展退出能力';
export const WRITE_UNKNOWN_MESSAGE = '写入结果未知，请按原请求键查证，不要重复提交';
export const SESSION_EXPIRED_MESSAGE = '会话已过期，请重新登录';

/** 浏览器存储中禁止出现的键名模式：令牌、CSRF 与凭据一律不落盘。 */
const SENSITIVE_STORAGE_KEY = /(token|csrf|secret|password|credential|authorization|bearer|session[-_]?id)/i;

export function normalizeMessage(message: string | null | undefined): string {
  const text = (message ?? '').trim();
  return text.length > MAX_ERROR_LENGTH ? text.slice(0, MAX_ERROR_LENGTH) : text;
}

/** 同源站内路径：拒绝协议、协议相对地址、反斜杠、空白、控制字符与目录回溯。 */
export function isSameOriginSitePath(value: unknown): value is string {
  if (typeof value !== 'string' || value.length === 0 || value.length > 256) return false;
  if (!value.startsWith('/') || value.startsWith('//')) return false;
  if (value.includes('\\') || value.includes('://') || value.includes('@')) return false;
  if (/\s/.test(value)) return false;
  for (const char of value) {
    const code = char.charCodeAt(0);
    if (code < 0x20 || code === 0x7f) return false;
  }
  if (value.includes('?') || value.includes('#')) return false;
  for (const segment of value.split('/')) {
    if (segment === '..' || segment === '.') return false;
    let decoded = segment;
    try {
      decoded = decodeURIComponent(segment);
    } catch {
      return false;
    }
    if (decoded === '..' || decoded === '.' || decoded.includes('/') || decoded.includes('\\')) return false;
  }
  return true;
}

export function isValidConfigVersion(value: unknown): value is string {
  return typeof value === 'string' && CONFIG_VERSION_PATTERN.test(value);
}

/** 拼接同源 API 路径；apiBase 与接口路径都必须通过站内路径校验。 */
export function joinSitePath(apiBase: string, path: string): string {
  if (!isSameOriginSitePath(apiBase)) throw new Error('invalid apiBase');
  if (!isSameOriginSitePath(path) || !path.startsWith('/v1/')) throw new Error('invalid api path');
  const base = apiBase === '/' ? '' : apiBase.replace(/\/+$/, '');
  const combined = `${base}${path}`;
  if (!isSameOriginSitePath(combined)) throw new Error('invalid api path');
  return combined;
}

function encodeQuery(query: Record<string, string | undefined>): string {
  const parts: string[] = [];
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === '') continue;
    parts.push(`${encodeURIComponent(key)}=${encodeURIComponent(value)}`);
  }
  return parts.length > 0 ? `?${parts.join('&')}` : '';
}

/** 检查浏览器存储键名是否包含令牌/凭据类敏感项，返回命中的键。 */
export function findSensitiveStorageKeys(keys: readonly string[]): string[] {
  return keys.filter((key) => typeof key === 'string' && SENSITIVE_STORAGE_KEY.test(key));
}

/** 校验认证跳转目标：只允许白名单签发方的 HTTPS 地址，拒绝外域、协议相对地址与脚本协议。 */
export function validateAuthRedirect(
  location: unknown,
  allowedIssuerOrigins: readonly string[],
  expectedOrigin?: string,
): { ok: true; url: string } | { ok: false; message: string } {
  if (typeof location !== 'string' || location.length === 0 || location.length > 2048) {
    return { ok: false, message: AUTH_REDIRECT_REJECTED_MESSAGE };
  }
  const target = location.trim();
  if (target.startsWith('//') || target.includes('\\') || /\s/.test(target)) {
    return { ok: false, message: AUTH_REDIRECT_REJECTED_MESSAGE };
  }
  // 站内相对路径只允许回到当前站点，且不能是协议相对地址
  if (target.startsWith('/')) {
    if (!isSameOriginSitePath(target)) return { ok: false, message: AUTH_REDIRECT_REJECTED_MESSAGE };
    return { ok: true, url: target };
  }
  let parsed: URL;
  try {
    parsed = new URL(target);
  } catch {
    return { ok: false, message: AUTH_REDIRECT_REJECTED_MESSAGE };
  }
  if (parsed.protocol !== 'https:') return { ok: false, message: AUTH_REDIRECT_REJECTED_MESSAGE };
  if (parsed.username || parsed.password) return { ok: false, message: AUTH_REDIRECT_REJECTED_MESSAGE };
  if (expectedOrigin && parsed.origin === expectedOrigin) {
    return { ok: true, url: parsed.toString() };
  }
  const allowed = new Set((allowedIssuerOrigins ?? []).map((item) => item.trim()).filter(Boolean));
  if (!allowed.has(parsed.origin)) return { ok: false, message: AUTH_REDIRECT_REJECTED_MESSAGE };
  return { ok: true, url: parsed.toString() };
}

function toTabContext(raw: Record<string, unknown>, input: ContextInput): TabContext | null {
  const contextRef = raw.context_ref;
  const expiresAt = raw.expires_at;
  const revision = raw.revision;
  const appId = raw.app_id;
  if (typeof contextRef !== 'string' || !contextRef) return null;
  if (typeof expiresAt !== 'string' || !expiresAt) return null;
  if (typeof revision !== 'number' || !Number.isFinite(revision)) return null;
  if (typeof appId !== 'string' || !appId) return null;
  return {
    contextRef,
    expiresAt,
    revision,
    appId,
    entryId: input.entryId,
    tenantId: input.tenantId,
    memberId: input.memberId,
    orgId: input.orgId,
  };
}

function toNavigation(raw: Record<string, unknown>): NavigationView {
  const actions = Array.isArray(raw.actions)
    ? raw.actions.filter((item): item is string => typeof item === 'string')
    : [];
  const menus: MenuView[] = Array.isArray(raw.menus)
    ? raw.menus
        .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
        .map((item) => ({
          resourceId: String(item.resource_id ?? ''),
          name: String(item.name ?? ''),
          kind: String(item.kind ?? ''),
          enabled: item.enabled === true,
        }))
        .filter((item) => item.resourceId && item.enabled)
    : [];
  const fields: FieldPolicyView[] = Array.isArray(raw.fields)
    ? raw.fields
        .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
        .map((item) => ({
          policyId: String(item.policy_id ?? ''),
          field: String(item.field ?? ''),
          usage: String(item.usage ?? 'READ') as FieldUsage,
          effect: String(item.effect ?? 'DENY') as FieldEffect,
          actionId: String(item.action_id ?? ''),
        }))
        .filter((item) => item.field && item.policyId)
    : [];
  return { actions, menus, fields };
}

/**
 * 创建同源会话 SDK：按标签页维护请求序号与上下文代次，
 * 旧代次或迟到的响应一律丢弃，写入要求 CSRF、同源来源与幂等键。
 */
export function createSessionSdk(options: SessionSdkOptions) {
  if (!isSameOriginSitePath(options.apiBase)) throw new Error('invalid apiBase');
  if (!isValidConfigVersion(options.configVersion)) throw new Error('invalid configVersion');
  let config = { appId: options.appId, configVersion: options.configVersion };
  let session: SessionSummary | null = null;
  let csrf = '';
  let context: TabContext | null = null;
  let navigation: NavigationView | null = null;
  let permissions: PermissionView | null = null;
  let epoch = 0;
  let sequence = 0;
  const channels = new Map<string, number>();
  const pending = new Set<string>();
  const fetchImpl: FetchLike = options.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
  const now = options.now ?? (() => Date.now());

  function currentOrigin(): string {
    if (options.origin) return options.origin;
    const location = (globalThis as { location?: { origin?: string } }).location;
    return location?.origin ?? '';
  }

  function clearSensitive(): void {
    // 会话失效或失权时清空内存中的敏感态，并通知页面清理旧敏感字段
    csrf = '';
    session = null;
    context = null;
    navigation = null;
    permissions = null;
    // 递增代次，确保失效前仍在途的请求结果会因过期而被丢弃
    epoch += 1;
    try {
      options.onSensitiveCleared?.();
    } catch {
      // 页面清理失败不得阻塞安全状态收敛
    }
  }

  function bumpEpoch(): void {
    epoch += 1;
    navigation = null;
    permissions = null;
  }

  function isFresh(channel: string, mySeq: number, myEpoch: number): boolean {
    if (myEpoch !== epoch) return false;
    return channels.get(channel) === mySeq;
  }

  interface RequestOptions {
    method: 'GET' | 'POST' | 'PUT' | 'PATCH' | 'DELETE';
    path: string;
    channel: string;
    query?: Record<string, string | undefined>;
    body?: unknown;
    needCsrf?: boolean;
    needContext?: boolean;
    idempotencyKey?: string;
    origin?: string;
    lockKey?: string;
    /** 仅登录发起允许把 3xx 作为跳转结果返回；其余接口遇到重定向视为失败。 */
    allowRedirect?: boolean;
  }

  async function call<T>(
    opts: RequestOptions,
    map: (raw: Record<string, unknown>) => T | null,
  ): Promise<RequestResult<T>> {
    let url: string;
    try {
      url = joinSitePath(options.apiBase, opts.path) + encodeQuery(opts.query ?? {});
    } catch {
      return { status: 'rejected', code: 'INVALID_PATH', message: '接口路径不合法' };
    }
    const write = opts.method !== 'GET';
    if (write) {
      if (opts.needCsrf && !csrf) {
        return { status: 'rejected', code: 'CSRF_MISSING', message: CSRF_MISSING_MESSAGE };
      }
      const expected = currentOrigin();
      const observed = opts.origin ?? expected;
      if (expected && observed !== expected) {
        return { status: 'rejected', code: 'ORIGIN_MISMATCH', message: ORIGIN_MISMATCH_MESSAGE };
      }
    }
    if (opts.needContext) {
      if (!context) {
        return { status: 'rejected', code: 'CONTEXT_REQUIRED', message: CONTEXT_REQUIRED_MESSAGE };
      }
      if (now() >= Date.parse(context.expiresAt)) {
        // 过期上下文立即作废，绝不自动换租户重提
        context = null;
        bumpEpoch();
        return { status: 'expired', code: 'CONTEXT_EXPIRED', message: CONTEXT_EXPIRED_MESSAGE };
      }
    }
    const lockKey = opts.lockKey;
    if (lockKey) {
      if (pending.has(lockKey)) {
        return { status: 'rejected', code: 'DUPLICATE_SUBMIT', message: '请求处理中，请勿重复提交' };
      }
      pending.add(lockKey);
    }
    sequence += 1;
    const mySeq = sequence;
    const myEpoch = epoch;
    channels.set(opts.channel, mySeq);
    const headers: Record<string, string> = { Accept: 'application/json' };
    if (write) headers['Content-Type'] = 'application/json';
    if (write && opts.needCsrf) headers['X-CSRF-Token'] = csrf;
    if (opts.needContext && context) headers['X-HH-Context'] = context.contextRef;
    if (write && opts.idempotencyKey) headers['Idempotency-Key'] = opts.idempotencyKey;
    const init: RequestInit = {
      method: opts.method,
      headers,
      credentials: 'same-origin',
      body: write ? JSON.stringify(opts.body ?? {}) : undefined,
    };
    try {
      const response = await fetchImpl(url, init);
      const status = response?.status ?? 0;
      if (status === 303 || status === 302 || status === 301) {
        if (!isFresh(opts.channel, mySeq, myEpoch)) {
          return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
        }
        if (!opts.allowRedirect) {
          return { status: 'failed', code: 'UNEXPECTED_REDIRECT', message: '收到未预期的跳转响应' };
        }
        const location = response.headers?.get?.('location') ?? '';
        return { status: 'ok', data: { redirect: location } as unknown as T };
      }
      let payload: Record<string, unknown> = {};
      try {
        payload = (await response.json()) as Record<string, unknown>;
      } catch {
        payload = {};
      }
      if (!isFresh(opts.channel, mySeq, myEpoch)) {
        return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
      }
      if (status === 401) {
        clearSensitive();
        return {
          status: 'expired',
          code: 'SESSION_REQUIRED',
          message: SESSION_EXPIRED_MESSAGE,
          requestId: String(payload.request_id ?? ''),
        };
      }
      if (status === 403) {
        // 失权或接口拒绝时同样清空旧敏感态，避免继续展示或重复提交
        clearSensitive();
        return {
          status: 'denied',
          code: String(payload.code ?? 'DENIED'),
          message: normalizeMessage(String(payload.message ?? '无权执行该操作')),
          requestId: String(payload.request_id ?? ''),
        };
      }
      if (status === 409) {
        return {
          status: 'conflict',
          code: String(payload.code ?? 'CONFLICT'),
          message: normalizeMessage(String(payload.message ?? CONTEXT_EXPIRED_MESSAGE)),
          requestId: String(payload.request_id ?? ''),
        };
      }
      if (status < 200 || status >= 300) {
        return {
          status: 'failed',
          code: String(payload.code ?? 'HTTP_' + String(status)),
          message: normalizeMessage(String(payload.message ?? '请求失败')),
          requestId: String(payload.request_id ?? ''),
        };
      }
      const mapped = map(payload);
      if (mapped === null) {
        return { status: 'failed', code: 'INVALID_RESPONSE', message: '响应结构不符合契约' };
      }
      return { status: 'ok', data: mapped };
    } catch {
      if (write) {
        return { status: 'unknown', code: 'WRITE_UNKNOWN', message: WRITE_UNKNOWN_MESSAGE };
      }
      return { status: 'failed', code: 'NETWORK_ERROR', message: '网络异常，请重试' };
    } finally {
      if (lockKey) pending.delete(lockKey);
    }
  }

  /** 发起登录跳转：配置版本、签发方白名单任一不符即拒绝，不触发跳转。 */
  async function startLogin(input: StartLoginInput): Promise<RequestResult<{ redirect: string }>> {
    if (!isValidConfigVersion(config.configVersion) || !config.appId) {
      return { status: 'rejected', code: 'INVALID_CONFIG', message: INVALID_CONFIG_MESSAGE };
    }
    const result = await call<{ redirect: string }>(
      {
        method: 'GET',
        path: '/v1/auth/start',
        channel: 'login',
        allowRedirect: true,
        query: { entry_id: input.entryId, pool_id: input.poolId, return_key: input.returnKey },
      },
      () => null,
    );
    if (result.status !== 'ok') return result;
    const location = (result.data as unknown as { redirect?: string })?.redirect ?? '';
    const checked = validateAuthRedirect(location, options.allowedIssuerOrigins, currentOrigin());
    if (!checked.ok) {
      return { status: 'rejected', code: 'AUTH_REDIRECT_REJECTED', message: checked.message };
    }
    return { status: 'ok', data: { redirect: checked.url } };
  }

  /** 查询同源 BFF 会话；csrf 只在内存中保存。 */
  async function loadSession(): Promise<RequestResult<SessionSummary>> {
    return call<SessionSummary>({ method: 'GET', path: '/v1/session', channel: 'session' }, (raw) => {
      const poolId = raw.pool_id;
      const userId = raw.user_id;
      const expiresAt = raw.expires_at;
      const token = raw.csrf;
      if (typeof poolId !== 'string' || typeof userId !== 'string' || typeof expiresAt !== 'string') return null;
      if (typeof token !== 'string' || token.length === 0) return null;
      csrf = token;
      session = { poolId, userId, expiresAt };
      return { ...session };
    });
  }

  /** 本端退出：要求 CSRF 与幂等键，成功后清空会话与上下文。 */
  async function logout(idempotencyKey?: string): Promise<RequestResult<{ status: string }>> {
    const result = await call<{ status: string }>(
      {
        method: 'POST',
        path: '/v1/auth/logout',
        channel: 'logout',
        body: { intent: 'LOCAL' },
        needCsrf: true,
        idempotencyKey: idempotencyKey ?? 'logout-local',
        lockKey: 'logout',
      },
      (raw) => ({ status: String(raw.status ?? '') }),
    );
    if (result.status === 'ok' && result.data?.status === 'ENDED') {
      clearSensitive();
    }
    return result;
  }

  /** 扩展退出（P16）：按能力开关启用，未启用直接拒绝。 */
  async function revoke(
    input: { scope: 'SSO' | 'ALL_DEVICES'; returnKey: string },
    idempotencyKey?: string,
  ): Promise<RequestResult<{ receiptId: string; pending: number }>> {
    if (!options.extendedLogoutEnabled) {
      return { status: 'rejected', code: 'EXTENDED_LOGOUT_DISABLED', message: EXTENDED_LOGOUT_DISABLED_MESSAGE };
    }
    if (input.scope !== 'SSO' && input.scope !== 'ALL_DEVICES') {
      return { status: 'rejected', code: 'INVALID_SCOPE', message: '不支持的撤销范围' };
    }
    return call<{ receiptId: string; pending: number }>(
      {
        method: 'POST',
        path: '/v1/auth/revoke',
        channel: 'revoke',
        body: { scope: input.scope, return_key: input.returnKey },
        needCsrf: true,
        idempotencyKey: idempotencyKey ?? `revoke-${input.scope}`,
        lockKey: `revoke:${input.scope}`,
      },
      (raw) => {
        const receiptId = raw.receipt_id;
        const pendingCount = raw.pending;
        if (typeof receiptId !== 'string' || typeof pendingCount !== 'number') return null;
        return { receiptId, pending: pendingCount };
      },
    );
  }

  /** 查询当前账号可选的入口与租户。 */
  async function listEntries(appId?: string): Promise<RequestResult<EntryView[]>> {
    return call<EntryView[]>(
      { method: 'GET', path: '/v1/entries', channel: 'entries', query: { app_id: appId } },
      (raw) => {
        const items = raw.entries;
        if (!Array.isArray(items)) return null;
        return items
          .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
          .map((item) => ({
            entryId: String(item.entry_id ?? ''),
            appId: String(item.app_id ?? ''),
            tenantId: String(item.tenant_id ?? ''),
            memberId: String(item.member_id ?? ''),
            orgId: String(item.org_id ?? ''),
            name: String(item.name ?? ''),
            launchKey: String(item.launch_key ?? ''),
          }))
          .filter((item) => item.entryId && item.appId);
      },
    );
  }

  /** 切换租户：先清空旧上下文、导航与权限缓存，再创建新标签页上下文。 */
  async function switchTenant(input: ContextInput): Promise<RequestResult<TabContext>> {
    if (input.tenantId !== context?.tenantId) {
      context = null;
      bumpEpoch();
    }
    return createContext(input);
  }

  /** 创建标签页上下文：应用必须与当前运行配置一致，成功后代次递增。 */
  async function createContext(input: ContextInput): Promise<RequestResult<TabContext>> {
    const hadContext = Boolean(context);
    const result = await call<TabContext>(
      {
        method: 'POST',
        path: '/v1/contexts',
        channel: 'context',
        body: {
          entry_id: input.entryId,
          tenant_id: input.tenantId,
          member_id: input.memberId,
          org_id: input.orgId,
        },
        needCsrf: true,
        idempotencyKey: `ctx-${input.entryId}-${input.tenantId}-${input.orgId}`,
      },
      (raw) => {
        const mapped = toTabContext(raw, input);
        if (!mapped) return null;
        if (mapped.appId !== config.appId) return null;
        return mapped;
      },
    );
    if (result.status === 'ok' && result.data) {
      context = result.data;
      bumpEpoch();
      return result;
    }
    // 上下文创建失败：旧上下文不再可信，清空但绝不复用
    if (hadContext && (result.status === 'denied' || result.status === 'expired' || result.status === 'conflict')) {
      context = null;
      bumpEpoch();
    }
    return result;
  }

  /** 读取当前标签页可见菜单、动作与字段策略。 */
  async function loadNavigation(): Promise<RequestResult<NavigationView>> {
    const result = await call<NavigationView>(
      { method: 'GET', path: '/v1/navigation', channel: 'navigation', needContext: true },
      (raw) => toNavigation(raw),
    );
    if (result.status === 'ok' && result.data) {
      navigation = result.data;
    }
    return result;
  }

  /** 读取当前成员有效动作与授权版本。 */
  async function loadPermissions(): Promise<RequestResult<PermissionView>> {
    const result = await call<PermissionView>(
      { method: 'GET', path: '/v1/permissions/me', channel: 'permissions', needContext: true },
      (raw) => {
        const actions = Array.isArray(raw.actions)
          ? raw.actions.filter((item): item is string => typeof item === 'string')
          : null;
        const revision = raw.revision;
        if (!actions || typeof revision !== 'number') return null;
        return { actions, revision };
      },
    );
    if (result.status === 'ok' && result.data) {
      permissions = result.data;
    }
    return result;
  }

  /** 受保护的写入：校验来源、CSRF、上下文与防连点；不自动重试，不刷新令牌。 */
  async function write<T = Record<string, unknown>>(input: WriteInput): Promise<RequestResult<T>> {
    // 未显式提供幂等键时按调用生成唯一值，避免同一路径的连续写入被误当成重复提交
    const key = input.idempotencyKey ?? `write-${input.method}-${input.path}-${sequence + 1}`;
    return call<T>(
      {
        method: input.method,
        path: input.path,
        channel: `write:${key}`,
        body: input.body ?? {},
        needCsrf: true,
        needContext: input.scoped !== false,
        idempotencyKey: key,
        origin: input.origin,
        lockKey: `write:${key}`,
      },
      (raw) => raw as unknown as T,
    );
  }

  /** 运行配置切换：入口或配置版本变化时丢弃旧上下文与缓存，不复用旧授权结果。 */
  function onConfigChanged(next: { appId: string; configVersion: string }): RequestResult<{ reset: boolean }> {
    if (!isValidConfigVersion(next.configVersion) || !next.appId) {
      return { status: 'rejected', code: 'INVALID_CONFIG', message: INVALID_CONFIG_MESSAGE };
    }
    const changed = next.appId !== config.appId || next.configVersion !== config.configVersion;
    if (changed) {
      config = { appId: next.appId, configVersion: next.configVersion };
      context = null;
      bumpEpoch();
    }
    return { status: 'ok', data: { reset: changed } };
  }

  /** 判断给定 context_ref 是否仍为当前标签页的有效上下文。 */
  function isContextCurrent(contextRef: string): boolean {
    return Boolean(contextRef) && context?.contextRef === contextRef && now() < Date.parse(context.expiresAt);
  }

  function getState(): SessionSdkState {
    return {
      session: session ? { ...session } : null,
      context: context ? { ...context } : null,
      navigation: navigation
        ? { actions: [...navigation.actions], menus: [...navigation.menus], fields: [...navigation.fields] }
        : null,
      permissions: permissions ? { actions: [...permissions.actions], revision: permissions.revision } : null,
      epoch,
      pending: [...pending],
    };
  }

  return {
    startLogin,
    loadSession,
    logout,
    revoke,
    listEntries,
    switchTenant,
    createContext,
    loadNavigation,
    loadPermissions,
    write,
    onConfigChanged,
    isContextCurrent,
    getState,
  };
}

export type SessionSdk = ReturnType<typeof createSessionSdk>;
