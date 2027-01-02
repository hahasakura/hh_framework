/**
 * TASK-R04 Web 接入包核心（同源会话 SDK 之上的客户应用适配层）。
 * 只消费公开 DTO 与公开运行配置，不复制领域聚合、不直接读写令牌/浏览器存储。
 */
import {
  createSessionSdk,
  joinSitePath,
  type EntryView,
  type FetchLike,
  type PermissionView,
  type RequestResult,
  type SessionSdk,
  type SessionSummary,
  type TabContext,
} from '../auth-sdk/session';
import { loadRuntimeConfig, type LoadRuntimeConfigResult } from '../core/src/loader';
import type { EntryManifest } from '../core/src/entry-manifest';
import type { RuntimeConfig } from '../core/src/runtime-config';
import { canPerformAction } from '../permissions/model';
import type { FileView } from '../components/formModel';

export const PLATFORM_SDK_NAME = '@hh/web-platform-sdk';
export const PLATFORM_SDK_VERSION = '0.1.0';

/** 客户应用受控入口清单：只允许两端登记配置，不接受任意来源或路径。 */
export const CONSUMER_RUNTIME_MANIFEST: EntryManifest = Object.freeze({
  apps: Object.freeze({
    'app-a': Object.freeze({
      apiBasePaths: Object.freeze(['/']),
      loginPaths: Object.freeze(['/demo']),
      featureFlags: Object.freeze(['baseRuntime', 'probeRefresh']),
    }),
    'app-b': Object.freeze({
      apiBasePaths: Object.freeze(['/']),
      loginPaths: Object.freeze(['/demo']),
      featureFlags: Object.freeze(['baseRuntime', 'probeRefresh']),
    }),
  }),
});

/** 公开 API 资源映射：不暴露任何平台内部实现或私有路由。 */
export const PLATFORM_API_MAP = Object.freeze({
  'API-004': Object.freeze({ method: 'GET', path: '/v1/auth/start', stage: 'anonymous' }),
  'API-006': Object.freeze({ method: 'GET', path: '/v1/session', stage: 'session' }),
  'API-007': Object.freeze({ method: 'POST', path: '/v1/auth/logout', stage: 'session' }),
  'API-008': Object.freeze({ method: 'POST', path: '/v1/auth/revoke', stage: 'session' }),
  'API-010': Object.freeze({ method: 'GET', path: '/v1/entries', stage: 'session' }),
  'API-011': Object.freeze({ method: 'POST', path: '/v1/contexts', stage: 'session' }),
  'API-032': Object.freeze({ method: 'GET', path: '/v1/permissions/me', stage: 'member' }),
  'API-035': Object.freeze({ method: 'POST', path: '/v1/uploads', stage: 'file.upload' }),
  'API-036': Object.freeze({ method: 'POST', path: '/v1/references', stage: 'file.manage' }),
  'API-037': Object.freeze({ method: 'GET', path: '/v1/downloads', stage: 'file.download' }),
  'API-038': Object.freeze({ method: 'GET', path: '/v1/dictionary', stage: 'member' }),
});

export type PlatformActionId =
  | 'auth.login'
  | 'session.read'
  | 'directory.read'
  | 'file.upload'
  | 'file.manage'
  | 'file.download';

export interface ActionRule {
  id: PlatformActionId;
  stage: 'anonymous' | 'session' | 'member' | 'file.upload' | 'file.manage' | 'file.download';
  serverAction: string | null;
  label: string;
}

/** 动作白名单：未登记动作默认拒绝，不接受客户端临时扩展。 */
export const ACTION_REGISTRY: Readonly<Record<PlatformActionId, ActionRule>> = Object.freeze({
  'auth.login': { id: 'auth.login', stage: 'anonymous', serverAction: null, label: '匿名登录' },
  'session.read': { id: 'session.read', stage: 'session', serverAction: null, label: '会话读取' },
  'directory.read': { id: 'directory.read', stage: 'member', serverAction: 'member.read', label: '字典读取' },
  'file.upload': { id: 'file.upload', stage: 'file.upload', serverAction: 'file.upload', label: '文件上传' },
  'file.manage': { id: 'file.manage', stage: 'file.manage', serverAction: 'file.manage', label: '文件管理' },
  'file.download': { id: 'file.download', stage: 'file.download', serverAction: 'file.download', label: '文件下载' },
});

/** 页面字段到公开动作/接口的显式映射，供客户应用核对授权边界。 */
export const PLATFORM_FIELD_MAP = Object.freeze([
  Object.freeze({ field: '登录态', actions: ['auth.login', 'session.read'], operations: ['API-004', 'API-006', 'API-007', 'API-008'] }),
  Object.freeze({ field: '入口', actions: ['session.read'], operations: ['API-010', 'API-011'] }),
  Object.freeze({ field: '字典', actions: ['directory.read'], operations: ['API-032', 'API-038'] }),
  Object.freeze({ field: '附件动作', actions: ['file.upload', 'file.manage', 'file.download'], operations: ['API-035', 'API-036', 'API-037'] }),
]);

export type PlatformPhase =
  | 'config-loading'
  | 'config-error'
  | 'anonymous'
  | 'session-loading'
  | 'need-entry'
  | 'loading'
  | 'ready'
  | 'empty'
  | 'error'
  | 'denied'
  | 'expired';

export interface ErrorInfo {
  code: string;
  message: string;
  requestId: string;
  retryable?: boolean;
}

export interface DictionaryItem {
  appId: string;
  kind: string;
  code: string;
  label: string;
  ordinal: number;
  enabled: boolean;
  revision: number;
}

export interface DictionaryQuery {
  appId?: string;
  kind?: string;
  codes?: readonly string[];
  revision?: number;
  page?: number;
  size?: number;
}

export interface PlatformFile extends FileView {
  objectId?: string;
  version?: number;
  expiresAt?: string;
  idempotencyKey?: string;
  boundRefId?: string;
}

export interface ReferenceInfo {
  refId: string;
  version: number;
  objectId: string;
  ownerRef: string;
  purpose: string;
  bound: boolean;
}

export interface DownloadInfo {
  refId: string;
  purpose: string;
  fileName: string;
  contentType: string;
  size: number;
  text: string;
}

export interface PlatformResourceMap {
  sdk: { name: string; version: string };
  appId: string;
  configVersion: string;
  operations: typeof PLATFORM_API_MAP;
  components: { launcher: 'CMP-004'; detail: 'CMP-007'; upload: 'CMP-011' };
  fields: typeof PLATFORM_FIELD_MAP;
  actions: ActionRule[];
  resources: Array<{ appId: string; code: string; label: string; kind: string; revision: number }>;
  entries: Array<{ entryId: string; appId: string; name: string }>;
}

export interface PlatformSnapshot {
  phase: PlatformPhase;
  appId: string;
  configVersion: string;
  configDigest: string;
  featureFlags: Readonly<Record<string, boolean>>;
  runtimeConfig: RuntimeConfig | null;
  configError: ErrorInfo | null;
  session: SessionSummary | null;
  entries: EntryView[];
  context: TabContext | null;
  activeEntry: EntryView | null;
  permissions: PermissionView | null;
  dictionary: DictionaryItem[];
  dictionaryTotal: number;
  files: PlatformFile[];
  reference: ReferenceInfo | null;
  download: DownloadInfo | null;
  error: ErrorInfo | null;
  requestId: string;
  busy: boolean;
  busyKey: string;
  unknownWrite: ErrorInfo | null;
  notice: string;
  poolId: string;
  resourceMap: PlatformResourceMap;
}

export interface PlatformSdkOptions {
  /** 默认登录入口与池（客户应用公开配置，可由登录动作覆盖）。 */
  entryId: string;
  poolId: string;
  allowedIssuerOrigins: readonly string[];
  extendedLogoutEnabled?: boolean;
  /** 当前页面来源，缺省取 window.location.origin。 */
  origin?: string;
  fetchImpl?: FetchLike;
  now?: () => number;
  onSensitiveCleared?: () => void;
}

export interface LoginInput {
  entryId?: string;
  poolId?: string;
  returnKey?: string;
}

export interface UploadFileInput {
  name: string;
  size?: number;
  type?: string;
  blob?: Blob;
  bytes?: Uint8Array;
}

export interface UploadOptions {
  idempotencyKey?: string;
  requestId?: string;
}

export interface ReferenceBindingInput {
  objectId: string;
  ownerRef: string;
  purpose: string;
  expectedVersion: number;
  refId?: string;
  idempotencyKey?: string;
  origin?: string;
}

export interface ReferenceUnbindInput {
  objectId: string;
  ownerRef: string;
  purpose: string;
  expectedVersion: number;
  refId: string;
  idempotencyKey?: string;
  origin?: string;
}

export interface DownloadInput {
  refId: string;
  purpose: string;
}

export interface DownloadResult extends DownloadInfo {
  bytes: Uint8Array;
}

export interface ActionDecision {
  allowed: boolean;
  actionId: string;
  code?: string;
  message?: string;
  stage?: ActionRule['stage'];
  serverAction?: string | null;
}

export interface PlatformSdk {
  subscribe(listener: (snapshot: PlatformSnapshot) => void): () => void;
  getSnapshot(): PlatformSnapshot;
  getResourceMap(): PlatformResourceMap;
  getRuntimeConfig(): RuntimeConfig | null;
  authorizeAction(actionId: string): ActionDecision;
  validateOrigin(origin: string): { allowed: boolean; code?: string; message?: string };
  loadRuntimeConfig(): Promise<RequestResult<{ config: RuntimeConfig; digest: string }>>;
  login(input?: LoginInput): Promise<RequestResult<{ redirect: string }>>;
  loadSession(): Promise<RequestResult<SessionSummary>>;
  loadEntries(appId?: string): Promise<RequestResult<EntryView[]>>;
  loadPermissions(): Promise<RequestResult<PermissionView>>;
  switchEntry(entry: EntryView): Promise<RequestResult<TabContext>>;
  enterEntry(entry: EntryView): Promise<boolean>;
  switchPool(poolId: string): Promise<RequestResult<{ redirect: string }>>;
  loadDictionary(query?: DictionaryQuery): Promise<RequestResult<{ items: DictionaryItem[]; total: number }>>;
  uploadFile(file: UploadFileInput, options?: UploadOptions): Promise<RequestResult<{ objectId: string; expiresAt: string; version: number }>>;
  bindReference(input: ReferenceBindingInput): Promise<RequestResult<ReferenceInfo>>;
  unbindReference(input: ReferenceUnbindInput): Promise<RequestResult<ReferenceInfo>>;
  downloadReference(input: DownloadInput): Promise<RequestResult<DownloadResult>>;
  logout(idempotencyKey?: string): Promise<RequestResult<{ status: string }>>;
  revoke(scope?: 'SSO' | 'ALL_DEVICES', returnKey?: string, idempotencyKey?: string): Promise<RequestResult<{ receiptId: string; pending: number }>>;
  returnToEntry(): void;
  reload(): Promise<void>;
}

const MAX_MESSAGE = 200;

function trimMessage(message: unknown, fallback = '请求失败，请重试'): string {
  const text = typeof message === 'string' && message.trim() ? message.trim() : fallback;
  return text.length > MAX_MESSAGE ? text.slice(0, MAX_MESSAGE) : text;
}

function makeRequestId(prefix: string): string {
  const randomUUID = globalThis.crypto?.randomUUID;
  if (typeof randomUUID === 'function') return `${prefix}-${randomUUID.call(globalThis.crypto)}`;
  return `${prefix}-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

/** 将响应 JSON 安全收敛为对象，避免 null/数组响应破坏后续字段读取。 */
async function readJsonObject(response: Response): Promise<Record<string, unknown>> {
  try {
    const payload: unknown = await response.json();
    return payload && typeof payload === 'object' && !Array.isArray(payload)
      ? payload as Record<string, unknown>
      : {};
  } catch {
    return {};
  }
}

function toDictionaryItem(raw: Record<string, unknown>): DictionaryItem | null {
  const appId = String(raw.app_id ?? raw.appId ?? '');
  const kind = String(raw.kind ?? '');
  const code = String(raw.code ?? '');
  const label = String(raw.label ?? '');
  if (!appId || !kind || !code) return null;
  const ordinal = typeof raw.ordinal === 'number' && Number.isFinite(raw.ordinal) ? raw.ordinal : 0;
  const revision = typeof raw.revision === 'number' && Number.isFinite(raw.revision) ? raw.revision : 0;
  return { appId, kind, code, label, ordinal, enabled: raw.enabled !== false, revision };
}

function buildResourceMap(
  config: RuntimeConfig | null,
  entries: readonly EntryView[],
  dictionary: readonly DictionaryItem[],
): PlatformResourceMap {
  return {
    sdk: { name: PLATFORM_SDK_NAME, version: PLATFORM_SDK_VERSION },
    appId: config?.appId ?? '',
    configVersion: config?.configVersion ?? '',
    operations: PLATFORM_API_MAP,
    components: { launcher: 'CMP-004', detail: 'CMP-007', upload: 'CMP-011' },
    fields: PLATFORM_FIELD_MAP,
    actions: Object.values(ACTION_REGISTRY),
    resources: dictionary
      .filter((item) => item.kind === 'resource' && item.enabled)
      .map((item) => ({ appId: item.appId, code: item.code, label: item.label, kind: item.kind, revision: item.revision })),
    entries: entries.map((entry) => ({ entryId: entry.entryId, appId: entry.appId, name: entry.name })),
  };
}

function emptySnapshot(): PlatformSnapshot {
  return {
    phase: 'config-loading',
    appId: '',
    configVersion: '',
    configDigest: '',
    featureFlags: {},
    runtimeConfig: null,
    configError: null,
    session: null,
    entries: [],
    context: null,
    activeEntry: null,
    permissions: null,
    dictionary: [],
    dictionaryTotal: 0,
    files: [],
    reference: null,
    download: null,
    error: null,
    requestId: '',
    busy: false,
    busyKey: '',
    unknownWrite: null,
    notice: '',
    poolId: '',
    resourceMap: buildResourceMap(null, [], []),
  };
}

/** 客户应用接入验证：来源必须与当前站点完全一致。 */
export function validateConsumerOrigin(origin: string, expectedOrigin: string): { allowed: boolean; code?: string; message?: string } {
  if (!expectedOrigin || typeof origin !== 'string' || origin !== expectedOrigin) {
    return { allowed: false, code: 'ORIGIN_MISMATCH', message: '请求来源与当前站点不符，已拒绝' };
  }
  return { allowed: true };
}

/**
 * 创建 Web 平台 SDK：内部复用 U06 同源会话 SDK，公开面不含任何读取令牌/CSRF 的方法，
 * 业务数据（字典、附件、下载）只在内存快照中保留，拒绝/过期立即清空正文。
 */
export function createPlatformSdk(options: PlatformSdkOptions): PlatformSdk {
  const rawFetch: FetchLike = options.fetchImpl ?? ((input, init) => globalThis.fetch(input, init));
  const now = options.now ?? (() => Date.now());
  const listeners = new Set<(snapshot: PlatformSnapshot) => void>();
  const pendingUploadKeys = new Set<string>();
  let config: RuntimeConfig | null = null;
  let configDigest = '';
  let sessionSdk: SessionSdk | null = null;
  let csrfValue = '';
  let blocked: 'expired' | 'denied' | null = null;
  let dictionarySeq = 0;
  let downloadSeq = 0;
  let localKeyCounter = 0;
  // 状态代次：清理会话、切换入口/池或重载配置时递增，用于丢弃迟到的旧异步结果
  let stateEpoch = 0;
  let snapshot: PlatformSnapshot = emptySnapshot();

  function currentOrigin(): string {
    if (options.origin) return options.origin;
    const loc = (globalThis as { location?: { origin?: string } }).location;
    return loc?.origin ?? '';
  }

  function normalizeMessage(message: unknown, fallback?: string): string {
    return trimMessage(message, fallback);
  }

  function commit(patch: Partial<PlatformSnapshot>): void {
    const next: PlatformSnapshot = { ...snapshot, ...patch };
    next.resourceMap = buildResourceMap(config, next.entries, next.dictionary);
    snapshot = next;
    for (const listener of listeners) {
      try {
        listener(snapshot);
      } catch {
        // 订阅方异常不得影响 SDK 状态收敛
      }
    }
  }

  function setBusy(busy: boolean, busyKey = ''): void {
    commit({ busy, busyKey });
  }

  function errorOf(code: string, message: unknown, requestId: string, retryable = false): ErrorInfo {
    return { code, message: normalizeMessage(message), requestId: requestId || '', retryable };
  }

  function failure<T>(status: RequestResult<T>['status'], code: string, message: unknown, requestId = ''): RequestResult<T> {
    return { status, code, message: normalizeMessage(message), requestId };
  }

  function clearPlatform(kind: 'expired' | 'denied', error?: Partial<ErrorInfo>): void {
    stateEpoch += 1;
    blocked = kind;
    // 丢弃 U06 SDK 实例即清除其内存中的会话摘要、CSRF 与标签页上下文
    sessionSdk = null;
    csrfValue = '';
    dictionarySeq += 1;
    downloadSeq += 1;
    pendingUploadKeys.clear();
    const requestId = error?.requestId ?? snapshot.requestId;
    const info = errorOf(
      error?.code ?? (kind === 'expired' ? 'SESSION_REQUIRED' : 'DENIED'),
      error?.message ?? (kind === 'expired' ? '会话已过期，请重新登录' : '无权执行该操作，已隐藏正文内容'),
      requestId,
    );
    commit({
      phase: kind,
      session: null,
      entries: [],
      context: null,
      activeEntry: null,
      permissions: null,
      dictionary: [],
      dictionaryTotal: 0,
      files: [],
      reference: null,
      download: null,
      error: info,
      requestId,
      busy: false,
      busyKey: '',
      unknownWrite: null,
      notice: '',
    });
    try {
      options.onSensitiveCleared?.();
    } catch {
      // 清理回调失败不得阻塞拒绝收敛
    }
  }

  function ensureSessionSdk(): SessionSdk | null {
    if (sessionSdk) return sessionSdk;
    if (!config) return null;
    const origin = currentOrigin();
    const wrappedFetch: FetchLike = async (input, init) => {
      const url = String(input);
      const headers = new Headers((init?.headers as HeadersInit | undefined) ?? {});
      if (url.includes('/v1/auth/start')) headers.set('X-HH-SDK-Redirect-Capture', '1');
      const response = await rawFetch(url, { ...(init ?? {}), headers });
      if (url.includes('/v1/session') && response?.ok) {
        try {
          const data = (await response.clone().json()) as Record<string, unknown>;
          if (typeof data.csrf === 'string') csrfValue = data.csrf;
        } catch {
          // 响应体解析由 U06 负责；捕获仅用于同源 multipart 上传的内存 CSRF
        }
      }
      if (url.includes('/v1/auth/start') && response?.ok) {
        const contentType = response.headers?.get?.('content-type') ?? '';
        if (contentType.includes('application/json')) {
          try {
            const data = (await response.clone().json()) as Record<string, unknown>;
            if (typeof data.redirect === 'string') {
              // 浏览器 fetch 无法读取 303 Location，用同源 BFF 捕获响应还原协议语义交给 U06 校验
              return new Response(null, {
                status: 303,
                headers: { Location: data.redirect, 'X-Request-Id': String(data.request_id ?? '') },
              });
            }
          } catch {
            // 交由 U06 按失败处理
          }
        }
      }
      return response;
    };
    sessionSdk = createSessionSdk({
      apiBase: config.apiBase,
      appId: config.appId,
      configVersion: config.configVersion,
      allowedIssuerOrigins: options.allowedIssuerOrigins,
      origin: origin || undefined,
      extendedLogoutEnabled: options.extendedLogoutEnabled ?? false,
      fetchImpl: wrappedFetch,
      now,
      onSensitiveCleared: () => {
        csrfValue = '';
        try {
          options.onSensitiveCleared?.();
        } catch {
          // 忽略页面清理异常
        }
      },
    });
    return sessionSdk;
  }

  function authorizeAction(actionId: string): ActionDecision {
    if (!Object.prototype.hasOwnProperty.call(ACTION_REGISTRY, actionId)) {
      return { allowed: false, actionId, code: 'UNREGISTERED_ACTION', message: '未登记动作，已拒绝' };
    }
    const rule = ACTION_REGISTRY[actionId as PlatformActionId];
    if (!config) {
      return { allowed: false, actionId, code: 'INVALID_CONFIG', message: '运行配置尚未加载' };
    }
    if (blocked) {
      return {
        allowed: false,
        actionId,
        code: blocked === 'expired' ? 'SESSION_REQUIRED' : 'DENIED',
        message: blocked === 'expired' ? '会话已过期，请重新登录' : '当前访问已被拒绝，请返回接入页',
        stage: rule.stage,
        serverAction: rule.serverAction,
      };
    }
    if (rule.stage === 'anonymous') {
      return { allowed: true, actionId, stage: rule.stage, serverAction: rule.serverAction };
    }
    if (!snapshot.session) {
      return { allowed: false, actionId, code: 'SESSION_REQUIRED', message: '请先登录', stage: rule.stage, serverAction: rule.serverAction };
    }
    if (now() >= Date.parse(snapshot.session.expiresAt)) {
      return { allowed: false, actionId, code: 'SESSION_REQUIRED', message: '会话已过期，请重新登录', stage: rule.stage, serverAction: rule.serverAction };
    }
    if (rule.serverAction) {
      if (!snapshot.permissions) {
        return { allowed: false, actionId, code: 'PERMISSION_REQUIRED', message: '缺少有效权限结果', stage: rule.stage, serverAction: rule.serverAction };
      }
      if (!canPerformAction(snapshot.permissions.actions, rule.serverAction)) {
        return { allowed: false, actionId, code: 'DENIED', message: '当前账号无权执行该操作', stage: rule.stage, serverAction: rule.serverAction };
      }
    }
    return { allowed: true, actionId, stage: rule.stage, serverAction: rule.serverAction };
  }

  function guardAction(actionId: PlatformActionId): RequestResult<never> | null {
    const decision = authorizeAction(actionId);
    if (decision.allowed) return null;
    if (decision.code === 'SESSION_REQUIRED') {
      clearPlatform('expired', { code: 'SESSION_REQUIRED', message: decision.message });
      return { status: 'expired', code: 'SESSION_REQUIRED', message: decision.message, requestId: snapshot.requestId };
    }
    if (decision.code === 'DENIED' || decision.code === 'PERMISSION_REQUIRED') {
      clearPlatform('denied', { code: decision.code, message: decision.message });
      return { status: 'denied', code: decision.code, message: decision.message, requestId: snapshot.requestId };
    }
    return failure('rejected', decision.code ?? 'REJECTED', decision.message ?? '动作被拒绝');
  }

  function applyFailure<T>(result: RequestResult<T>): RequestResult<T> {
    if (result.status === 'expired' || result.status === 'denied') {
      clearPlatform(result.status, {
        code: result.code,
        message: result.message,
        requestId: result.requestId,
      });
      return result;
    }
    if (result.status === 'conflict') {
      const error = errorOf(result.code ?? 'CONFLICT', result.message ?? '数据版本冲突，请刷新后重试', result.requestId ?? '');
      commit({ error, requestId: error.requestId });
      return result;
    }
    if (result.status === 'failed' || result.status === 'rejected' || result.status === 'unknown') {
      const error = errorOf(result.code ?? 'ERROR', result.message ?? '请求失败，请重试', result.requestId ?? '');
      commit({ error, requestId: error.requestId, unknownWrite: result.status === 'unknown' ? error : snapshot.unknownWrite });
      return result;
    }
    return result;
  }

  async function loadRuntimeConfigInternal(): Promise<RequestResult<{ config: RuntimeConfig; digest: string }>> {
    const myEpoch = ++stateEpoch;
    commit({ phase: 'config-loading', configError: null, error: null, busy: true, busyKey: 'config' });
    let result: LoadRuntimeConfigResult;
    try {
      result = await loadRuntimeConfig({
        fetchImpl: (input, init) => rawFetch(String(input), init),
        manifest: CONSUMER_RUNTIME_MANIFEST,
        requestId: makeRequestId('req-config'),
      });
    } catch {
      // 配置摘要计算等意外失败统一收敛为结构化失败，避免停留在加载态
      result = {
        ok: false,
        code: 'CONFIG_UNAVAILABLE',
        message: '无法加载运行配置，请稍后重试',
        requestId: makeRequestId('req-config'),
      };
    }
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧配置加载结果已丢弃' };
    if (!result.ok) {
      const info = errorOf(result.code, result.message, result.requestId);
      config = null;
      configDigest = '';
      commit({
        phase: 'config-error',
        configError: info,
        error: info,
        requestId: result.requestId,
        runtimeConfig: null,
        appId: '',
        configVersion: '',
        configDigest: '',
        featureFlags: {},
        busy: false,
        busyKey: '',
      });
      return { status: 'failed', code: result.code, message: result.message, requestId: result.requestId };
    }
    const previousAppId = config?.appId;
    config = result.config;
    configDigest = result.digest;
    if (sessionSdk && previousAppId && previousAppId !== config.appId) {
      sessionSdk = null;
      csrfValue = '';
    }
    if (sessionSdk) sessionSdk.onConfigChanged({ appId: config.appId, configVersion: config.configVersion });
    blocked = null;
    commit({
      phase: 'anonymous',
      runtimeConfig: config,
      appId: config.appId,
      configVersion: config.configVersion,
      configDigest,
      featureFlags: { ...config.featureFlags },
      configError: null,
      error: null,
      requestId: result.requestId,
      session: null,
      entries: [],
      context: null,
      activeEntry: null,
      permissions: null,
      dictionary: [],
      dictionaryTotal: 0,
      files: [],
      reference: null,
      download: null,
      unknownWrite: null,
      notice: '',
      busy: false,
      busyKey: '',
    });
    return { status: 'ok', data: { config, digest: result.digest }, requestId: result.requestId };
  }

  async function saveSessionFromSdk(result: RequestResult<SessionSummary>): Promise<RequestResult<SessionSummary>> {
    if (result.status === 'ok' && result.data) {
      blocked = null;
      commit({
        session: result.data,
        poolId: result.data.poolId,
        phase: 'need-entry',
        error: null,
        requestId: result.requestId ?? snapshot.requestId,
        busy: false,
        busyKey: '',
      });
      return result;
    }
    commit({ busy: false, busyKey: '' });
    const failed = applyFailure(result);
    if (snapshot.phase !== 'expired' && snapshot.phase !== 'denied' && snapshot.phase !== 'error') {
      commit({ phase: 'error' });
    }
    return failed;
  }

  async function loadSessionInternal(): Promise<RequestResult<SessionSummary>> {
    if (!config) return failure('rejected', 'INVALID_CONFIG', '运行配置尚未加载');
    if (blocked) clearPlatformBlockedReset();
    commit({ phase: 'session-loading', error: null, busy: true, busyKey: 'session', unknownWrite: null });
    const sdk = ensureSessionSdk();
    if (!sdk) return failure('failed', 'UNAVAILABLE', '无法创建会话客户端');
    const myEpoch = stateEpoch;
    const result = await sdk.loadSession();
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    return saveSessionFromSdk(result);
  }

  function clearPlatformBlockedReset(): void {
    stateEpoch += 1;
    blocked = null;
    sessionSdk = null;
    csrfValue = '';
  }

  async function loadEntriesInternal(appId?: string): Promise<RequestResult<EntryView[]>> {
    const guard = guardAction('session.read');
    if (guard) return guard as RequestResult<EntryView[]>;
    if (!config) return failure('rejected', 'INVALID_CONFIG', '运行配置尚未加载');
    if (appId && appId !== config.appId) {
      const requestId = makeRequestId('req-not-visible');
      const error = errorOf('NOT_VISIBLE', '入口不在当前应用范围内', requestId);
      commit({ error, requestId });
      return { status: 'failed', code: 'NOT_VISIBLE', message: '入口不在当前应用范围内', requestId };
    }
    commit({ busy: true, busyKey: 'entries', error: null });
    const sdk = ensureSessionSdk();
    if (!sdk) return failure('failed', 'UNAVAILABLE', '无法创建会话客户端');
    const myEpoch = stateEpoch;
    const result = await sdk.listEntries(appId);
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    if (result.status === 'ok' && result.data) {
      const entries = result.data;
      commit({
        entries,
        error: null,
        requestId: result.requestId ?? snapshot.requestId,
        phase: entries.length === 0 ? 'empty' : 'need-entry',
        busy: false,
        busyKey: '',
      });
      return result;
    }
    commit({ busy: false, busyKey: '' });
    const failed = applyFailure(result);
    if (snapshot.phase !== 'expired' && snapshot.phase !== 'denied' && snapshot.phase !== 'error') {
      commit({ phase: 'error' });
    }
    return failed;
  }

  async function loadPermissionsInternal(): Promise<RequestResult<PermissionView>> {
    const guard = guardAction('session.read');
    if (guard) return guard as RequestResult<PermissionView>;
    if (!snapshot.context) {
      return failure('rejected', 'CONTEXT_REQUIRED', '缺少标签页上下文，请先切换入口或租户');
    }
    commit({ busy: true, busyKey: 'permissions', error: null });
    const sdk = ensureSessionSdk();
    if (!sdk) return failure('failed', 'UNAVAILABLE', '无法创建会话客户端');
    const myEpoch = stateEpoch;
    const result = await sdk.loadPermissions();
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    if (result.status === 'ok' && result.data) {
      commit({
        permissions: result.data,
        requestId: result.requestId ?? snapshot.requestId,
        busy: false,
        busyKey: '',
      });
      return result;
    }
    commit({ busy: false, busyKey: '' });
    const failed = applyFailure(result);
    if (snapshot.phase !== 'expired' && snapshot.phase !== 'denied' && snapshot.phase !== 'error') {
      commit({ phase: 'error' });
    }
    return failed;
  }

  async function switchEntryInternal(entry: EntryView): Promise<RequestResult<TabContext>> {
    const guard = guardAction('session.read');
    if (guard) return guard as RequestResult<TabContext>;
    if (!entry || !entry.entryId) return failure('rejected', 'INVALID_INPUT', '入口参数无效');
    const myEpoch = ++stateEpoch;
    dictionarySeq += 1;
    downloadSeq += 1;
    // 切端先清空旧标签页上下文对应的正文与权限缓存，旧响应按序号丢弃
    commit({
      dictionary: [],
      dictionaryTotal: 0,
      files: [],
      reference: null,
      download: null,
      permissions: null,
      context: null,
      activeEntry: entry,
      error: null,
      unknownWrite: null,
      notice: '',
      phase: 'loading',
      busy: true,
      busyKey: 'context',
    });
    const sdk = ensureSessionSdk();
    if (!sdk) return failure('failed', 'UNAVAILABLE', '无法创建会话客户端');
    const result = await sdk.switchTenant({
      entryId: entry.entryId,
      tenantId: entry.tenantId,
      memberId: entry.memberId,
      orgId: entry.orgId,
    });
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    if (result.status === 'ok' && result.data) {
      commit({
        context: result.data,
        activeEntry: entry,
        requestId: result.requestId ?? snapshot.requestId,
        busy: false,
        busyKey: '',
      });
      return result;
    }
    commit({ busy: false, busyKey: '', phase: snapshot.session ? 'need-entry' : 'anonymous' });
    const failed = applyFailure(result);
    if (failed.status !== 'expired' && failed.status !== 'denied') commit({ phase: 'error' });
    return failed;
  }

  async function loadDictionaryInternal(query: DictionaryQuery = {}): Promise<RequestResult<{ items: DictionaryItem[]; total: number }>> {
    const guard = guardAction('directory.read');
    if (guard) return guard as RequestResult<{ items: DictionaryItem[]; total: number }>;
    if (!config || !snapshot.context) return failure('rejected', 'CONTEXT_REQUIRED', '缺少标签页上下文，请先切换入口或租户');
    if (query.appId && query.appId !== config.appId) {
      const requestId = makeRequestId('req-not-visible');
      const error = errorOf('NOT_VISIBLE', '字典不在当前应用范围内', requestId);
      commit({ error, requestId });
      return { status: 'failed', code: 'NOT_VISIBLE', message: '字典不在当前应用范围内', requestId };
    }
    const sdk = sessionSdk;
    const ctx = snapshot.context;
    if (!sdk || !sdk.isContextCurrent(ctx.contextRef)) {
      clearPlatform('expired', { code: 'CONTEXT_EXPIRED', message: '页面上下文已过期，请刷新后重试' });
      return { status: 'expired', code: 'CONTEXT_EXPIRED', message: '页面上下文已过期，请刷新后重试', requestId: snapshot.requestId };
    }
    const mySeq = ++dictionarySeq;
    const myEpoch = stateEpoch;
    const myContext = ctx.contextRef;
    const params = new URLSearchParams();
    params.set('app_id', config.appId);
    if (query.kind) params.set('kind', query.kind);
    if (query.codes?.length) params.set('codes', query.codes.join(','));
    if (typeof query.revision === 'number') params.set('revision', String(query.revision));
    params.set('page', String(query.page ?? 1));
    params.set('size', String(query.size ?? 20));
    const url = joinSitePath(config.apiBase, '/v1/dictionary') + `?${params.toString()}`;
    commit({ busy: true, busyKey: 'dictionary', error: null });
    let response: Response;
    try {
      response = await rawFetch(url, {
        method: 'GET',
        credentials: 'same-origin',
        headers: { Accept: 'application/json', 'X-HH-Context': myContext },
      });
    } catch {
      if (mySeq !== dictionarySeq || myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
      const requestId = makeRequestId('req-dict-network');
      const error = errorOf('NETWORK_ERROR', '网络异常，请重新读取', requestId);
      commit({ dictionary: [], dictionaryTotal: 0, error, requestId, busy: false, busyKey: '', phase: 'error' });
      return { status: 'failed', code: 'NETWORK_ERROR', message: error.message, requestId };
    }
    const payload = await readJsonObject(response);
    const headerRequestId = response.headers?.get?.('x-request-id') ?? '';
    const requestId = String(payload.request_id ?? headerRequestId ?? '');
    if (mySeq !== dictionarySeq || myEpoch !== stateEpoch || !sessionSdk?.isContextCurrent(myContext)) {
      return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    }
    if (response.status === 401) {
      clearPlatform('expired', { code: 'SESSION_REQUIRED', message: typeof payload.message === 'string' ? payload.message : '会话已过期，请重新登录', requestId });
      return { status: 'expired', code: 'SESSION_REQUIRED', message: '会话已过期，请重新登录', requestId };
    }
    if (response.status === 403) {
      clearPlatform('denied', { code: String(payload.code ?? 'DENIED'), message: typeof payload.message === 'string' ? payload.message : '无权执行该操作', requestId });
      return { status: 'denied', code: String(payload.code ?? 'DENIED'), message: String(payload.message ?? '无权执行该操作'), requestId };
    }
    if (!response.ok) {
      const code = String(payload.code ?? `HTTP_${response.status}`);
      const message = normalizeMessage(payload.message ?? '请求失败，请重试');
      const error = errorOf(code, message, requestId);
      commit({ dictionary: [], dictionaryTotal: 0, error, requestId, busy: false, busyKey: '', phase: 'error' });
      return { status: response.status === 409 ? 'conflict' : 'failed', code, message, requestId };
    }
    const rawItems = Array.isArray(payload.items) ? payload.items : null;
    if (!rawItems) {
      const error = errorOf('INVALID_RESPONSE', '响应结构不符合契约', requestId);
      commit({ dictionary: [], dictionaryTotal: 0, error, requestId, busy: false, busyKey: '', phase: 'error' });
      return { status: 'failed', code: 'INVALID_RESPONSE', message: error.message, requestId };
    }
    const items = rawItems
      .filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === 'object')
      .map(toDictionaryItem)
      .filter((item): item is DictionaryItem => item !== null && item.appId === config?.appId);
    const total = typeof payload.total === 'number' && Number.isFinite(payload.total) ? payload.total : items.length;
    commit({
      dictionary: items,
      dictionaryTotal: total,
      error: null,
      requestId,
      phase: items.length === 0 ? 'empty' : 'ready',
      busy: false,
      busyKey: '',
    });
    return { status: 'ok', data: { items, total }, requestId };
  }

  function upsertFile(next: PlatformFile): void {
    const files = snapshot.files.slice();
    const index = files.findIndex((item) => item.id === next.id);
    if (index >= 0) files[index] = next;
    else files.push(next);
    commit({ files });
  }

  async function uploadFileInternal(file: UploadFileInput, uploadOptions: UploadOptions = {}): Promise<RequestResult<{ objectId: string; expiresAt: string; version: number }>> {
    const guard = guardAction('file.upload');
    if (guard) return guard as RequestResult<{ objectId: string; expiresAt: string; version: number }>;
    if (!config || !snapshot.context) return failure('rejected', 'CONTEXT_REQUIRED', '缺少标签页上下文，请先切换入口或租户');
    const name = typeof file?.name === 'string' && file.name.trim() ? file.name.trim().slice(0, 120) : '未命名文件';
    const size = typeof file.size === 'number' ? file.size : file.bytes?.byteLength ?? (file.blob ? file.blob.size : 0);
    const idempotencyKey = uploadOptions.idempotencyKey ?? `upload-${config.appId}-${snapshot.context.entryId}-${name}-${size}`;
    if (pendingUploadKeys.has(idempotencyKey)) {
      return failure('rejected', 'DUPLICATE_SUBMIT', '请求处理中，请勿重复提交');
    }
    if (!csrfValue) return failure('rejected', 'CSRF_MISSING', '缺少 CSRF 校验值，写入已拒绝');
    const sdk = sessionSdk;
    const ctx = snapshot.context;
    if (!sdk || !sdk.isContextCurrent(ctx.contextRef)) {
      clearPlatform('expired', { code: 'CONTEXT_EXPIRED', message: '页面上下文已过期，请刷新后重试' });
      return { status: 'expired', code: 'CONTEXT_EXPIRED', message: '页面上下文已过期，请刷新后重试', requestId: snapshot.requestId };
    }
    const myEpoch = stateEpoch;
    const fileId = uploadOptions.idempotencyKey ? `file-${uploadOptions.idempotencyKey}` : `file-${++localKeyCounter}`;
    const current = snapshot.files.find((item) => item.id === fileId);
    const base: PlatformFile = {
      id: fileId,
      name,
      size,
      status: 'uploading',
      progress: 0,
      idempotencyKey,
    };
    upsertFile(current ? { ...current, status: 'uploading', progress: 0, error: undefined, idempotencyKey } : base);
    pendingUploadKeys.add(idempotencyKey);
    setBusy(true, `upload:${idempotencyKey}`);
    const form = new FormData();
    if (file.blob) {
      form.append('file', file.blob, name);
    } else {
      const bytes = file.bytes ?? new Uint8Array();
      form.append('file', new Blob([bytes as BlobPart], { type: file.type ?? 'application/octet-stream' }), name);
    }
    let response: Response;
    try {
      response = await rawFetch(joinSitePath(config.apiBase, '/v1/uploads'), {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          Accept: 'application/json',
          'X-HH-Context': ctx.contextRef,
          'X-CSRF-Token': csrfValue,
          'Idempotency-Key': idempotencyKey,
        },
        body: form,
      });
    } catch {
      pendingUploadKeys.delete(idempotencyKey);
      if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
      const requestId = uploadOptions.requestId ?? makeRequestId('req-upload-unknown');
      const error = errorOf('WRITE_UNKNOWN', '写入结果未知，请按原请求键查证，不要重复提交', requestId);
      upsertFile({ id: fileId, name, size, status: 'interrupted', progress: 0, error: error.message, idempotencyKey });
      commit({ unknownWrite: error, error, requestId, busy: false, busyKey: '' });
      return { status: 'unknown', code: 'WRITE_UNKNOWN', message: error.message, requestId };
    }
    pendingUploadKeys.delete(idempotencyKey);
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    const payload = await readJsonObject(response);
    const requestId = String(payload.request_id ?? response.headers?.get?.('x-request-id') ?? '');
    if (response.status === 401) {
      clearPlatform('expired', { code: 'SESSION_REQUIRED', message: typeof payload.message === 'string' ? payload.message : '会话已过期，请重新登录', requestId });
      return { status: 'expired', code: 'SESSION_REQUIRED', message: '会话已过期，请重新登录', requestId };
    }
    if (response.status === 403) {
      clearPlatform('denied', { code: String(payload.code ?? 'DENIED'), message: typeof payload.message === 'string' ? payload.message : '无权执行该操作', requestId });
      return { status: 'denied', code: String(payload.code ?? 'DENIED'), message: String(payload.message ?? '无权执行该操作'), requestId };
    }
    if (!response.ok) {
      const code = String(payload.code ?? `HTTP_${response.status}`);
      const message = normalizeMessage(payload.message ?? '请求失败，请重试');
      const error = errorOf(code, message, requestId);
      upsertFile({ id: fileId, name, size, status: 'failed', progress: 0, error: message, idempotencyKey });
      commit({ error, requestId, busy: false, busyKey: '' });
      return { status: response.status === 409 ? 'conflict' : 'failed', code, message, requestId };
    }
    const objectId = payload.object_id;
    const expiresAt = payload.expires_at;
    const version = payload.version;
    if (typeof objectId !== 'string' || typeof expiresAt !== 'string' || typeof version !== 'number') {
      const error = errorOf('INVALID_RESPONSE', '响应结构不符合契约', requestId);
      upsertFile({ id: fileId, name, size, status: 'failed', progress: 0, error: error.message, idempotencyKey });
      commit({ error, requestId, busy: false, busyKey: '' });
      return { status: 'failed', code: 'INVALID_RESPONSE', message: error.message, requestId };
    }
    upsertFile({
      id: fileId,
      name,
      size,
      status: 'done',
      progress: 100,
      error: undefined,
      objectId,
      expiresAt,
      version,
      idempotencyKey,
    });
    commit({ error: null, unknownWrite: null, requestId, busy: false, busyKey: '', phase: 'ready' });
    return { status: 'ok', data: { objectId, expiresAt, version }, requestId };
  }

  async function referenceWrite(
    action: 'BIND' | 'UNBIND',
    input: ReferenceBindingInput | ReferenceUnbindInput,
  ): Promise<RequestResult<ReferenceInfo>> {
    const guard = guardAction('file.manage');
    if (guard) return guard as RequestResult<ReferenceInfo>;
    if (!config || !snapshot.context) return failure('rejected', 'CONTEXT_REQUIRED', '缺少标签页上下文，请先切换入口或租户');
    const sdk = ensureSessionSdk();
    if (!sdk) return failure('failed', 'UNAVAILABLE', '无法创建会话客户端');
    const myEpoch = stateEpoch;
    const key = input.idempotencyKey ?? `${action.toLowerCase()}-${config.appId}-${input.objectId}-${input.expectedVersion}`;
    const body: Record<string, unknown> = {
      object_id: input.objectId,
      owner_ref: input.ownerRef,
      purpose: input.purpose,
      action,
      expected_version: input.expectedVersion,
    };
    if (action === 'UNBIND' && 'refId' in input) body.ref_id = input.refId;
    setBusy(true, `reference:${key}`);
    const result = await sdk.write<Record<string, unknown>>({
      method: 'POST',
      path: '/v1/references',
      body,
      idempotencyKey: key,
      origin: input.origin,
    });
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    if (result.status === 'ok' && result.data) {
      const raw = result.data as Record<string, unknown>;
      const refId = raw.ref_id;
      const version = raw.version;
      if (typeof refId !== 'string' || typeof version !== 'number') {
        const requestId = result.requestId ?? makeRequestId('req-ref-invalid');
        const error = errorOf('INVALID_RESPONSE', '响应结构不符合契约', requestId);
        commit({ error, requestId, busy: false, busyKey: '' });
        return { status: 'failed', code: 'INVALID_RESPONSE', message: error.message, requestId };
      }
      const reference: ReferenceInfo = {
        refId,
        version,
        objectId: input.objectId,
        ownerRef: input.ownerRef,
        purpose: input.purpose,
        bound: action === 'BIND',
      };
      const files = snapshot.files.map((file) =>
        file.objectId === input.objectId
          ? { ...file, boundRefId: action === 'BIND' ? refId : undefined }
          : file,
      );
      commit({
        reference,
        files,
        error: null,
        unknownWrite: null,
        requestId: result.requestId ?? snapshot.requestId,
        notice: action === 'BIND' ? `已绑定引用 ${refId}` : `已解除引用 ${refId}`,
        busy: false,
        busyKey: '',
        phase: 'ready',
      });
      return { status: 'ok', data: reference, requestId: result.requestId };
    }
    commit({ busy: false, busyKey: '' });
    return applyFailure(result) as unknown as RequestResult<ReferenceInfo>;
  }

  async function downloadInternal(input: DownloadInput): Promise<RequestResult<DownloadResult>> {
    const guard = guardAction('file.download');
    if (guard) return guard as RequestResult<DownloadResult>;
    if (!config || !snapshot.context) return failure('rejected', 'CONTEXT_REQUIRED', '缺少标签页上下文，请先切换入口或租户');
    const sdk = sessionSdk;
    if (!sdk || !sdk.isContextCurrent(snapshot.context.contextRef)) {
      clearPlatform('expired', { code: 'CONTEXT_EXPIRED', message: '页面上下文已过期，请刷新后重试' });
      return { status: 'expired', code: 'CONTEXT_EXPIRED', message: '页面上下文已过期，请刷新后重试', requestId: snapshot.requestId };
    }
    const mySeq = ++downloadSeq;
    const myEpoch = stateEpoch;
    const myContext = snapshot.context.contextRef;
    const params = new URLSearchParams({ ref_id: input.refId, purpose: input.purpose });
    const url = joinSitePath(config.apiBase, '/v1/downloads') + `?${params.toString()}`;
    commit({ busy: true, busyKey: 'download', error: null });
    let response: Response;
    try {
      response = await rawFetch(url, {
        method: 'GET',
        credentials: 'same-origin',
        headers: { Accept: 'application/octet-stream, */*', 'X-HH-Context': myContext },
      });
    } catch {
      if (mySeq !== downloadSeq || myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
      const requestId = makeRequestId('req-download-network');
      const error = errorOf('NETWORK_ERROR', '下载失败，请重新读取', requestId);
      commit({ error, requestId, busy: false, busyKey: '' });
      return { status: 'failed', code: 'NETWORK_ERROR', message: error.message, requestId };
    }
    const headerRequestId = response.headers?.get?.('x-request-id') ?? '';
    if (mySeq !== downloadSeq || myEpoch !== stateEpoch || !sessionSdk?.isContextCurrent(myContext)) {
      return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    }
    if (!response.ok) {
      const payload = await readJsonObject(response);
      const requestId = String(payload.request_id ?? headerRequestId ?? '');
      if (response.status === 401) {
        clearPlatform('expired', { code: 'SESSION_REQUIRED', message: typeof payload.message === 'string' ? payload.message : '会话已过期，请重新登录', requestId });
        return { status: 'expired', code: 'SESSION_REQUIRED', message: '会话已过期，请重新登录', requestId };
      }
      if (response.status === 403) {
        clearPlatform('denied', { code: String(payload.code ?? 'DENIED'), message: typeof payload.message === 'string' ? payload.message : '无权执行该操作', requestId });
        return { status: 'denied', code: String(payload.code ?? 'DENIED'), message: String(payload.message ?? '无权执行该操作'), requestId };
      }
      const code = String(payload.code ?? `HTTP_${response.status}`);
      const message = normalizeMessage(payload.message ?? '下载失败，请重试');
      const error = errorOf(code, message, requestId);
      commit({ error, requestId, busy: false, busyKey: '' });
      return { status: response.status === 409 ? 'conflict' : 'failed', code, message, requestId };
    }
    let buffer: ArrayBuffer;
    try {
      buffer = await response.arrayBuffer();
    } catch {
      if (mySeq !== downloadSeq || myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
      const requestId = headerRequestId || makeRequestId('req-download-network');
      const error = errorOf('NETWORK_ERROR', '下载内容读取失败，请重新读取', requestId);
      commit({ error, requestId, busy: false, busyKey: '' });
      return { status: 'failed', code: 'NETWORK_ERROR', message: error.message, requestId };
    }
    if (mySeq !== downloadSeq || myEpoch !== stateEpoch || !sessionSdk?.isContextCurrent(myContext)) {
      return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    }
    const bytes = new Uint8Array(buffer);
    const contentType = response.headers?.get?.('content-type') ?? 'application/octet-stream';
    const disposition = response.headers?.get?.('content-disposition') ?? '';
    const fileNameMatch = /filename="?([^\";]+)"?/i.exec(disposition);
    const fileName = fileNameMatch ? fileNameMatch[1] : `${input.refId}.bin`;
    let text = '';
    try {
      text = new TextDecoder('utf-8').decode(bytes);
    } catch {
      text = '';
    }
    const info: DownloadInfo = {
      refId: input.refId,
      purpose: input.purpose,
      fileName,
      contentType,
      size: bytes.byteLength,
      text,
    };
    commit({ download: info, error: null, requestId: headerRequestId || snapshot.requestId, busy: false, busyKey: '', notice: `已下载 ${fileName}` });
    return { status: 'ok', data: { ...info, bytes }, requestId: headerRequestId };
  }

  async function logoutInternal(idempotencyKey?: string): Promise<RequestResult<{ status: string }>> {
    if (!config) return failure('rejected', 'INVALID_CONFIG', '运行配置尚未加载');
    const sdk = ensureSessionSdk();
    if (!sdk) return failure('failed', 'UNAVAILABLE', '无法创建会话客户端');
    const myEpoch = stateEpoch;
    setBusy(true, 'logout');
    const result = await sdk.logout(idempotencyKey);
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    if (result.status === 'ok' && result.data?.status === 'ENDED') {
      stateEpoch += 1;
      csrfValue = '';
      sessionSdk = null;
      blocked = null;
      dictionarySeq += 1;
      downloadSeq += 1;
      commit({
        phase: 'anonymous',
        session: null,
        entries: [],
        context: null,
        activeEntry: null,
        permissions: null,
        dictionary: [],
        dictionaryTotal: 0,
        files: [],
        reference: null,
        download: null,
        error: null,
        unknownWrite: null,
        notice: '已本端退出',
        requestId: result.requestId ?? snapshot.requestId,
        busy: false,
        busyKey: '',
      });
      return result;
    }
    commit({ busy: false, busyKey: '' });
    return applyFailure(result);
  }

  async function revokeInternal(
    scope: 'SSO' | 'ALL_DEVICES' = 'ALL_DEVICES',
    returnKey = 'home',
    idempotencyKey?: string,
  ): Promise<RequestResult<{ receiptId: string; pending: number }>> {
    if (!config) return failure('rejected', 'INVALID_CONFIG', '运行配置尚未加载');
    if (!snapshot.session) return failure('rejected', 'SESSION_REQUIRED', '请先登录');
    const sdk = ensureSessionSdk();
    if (!sdk) return failure('failed', 'UNAVAILABLE', '无法创建会话客户端');
    const myEpoch = stateEpoch;
    setBusy(true, 'revoke');
    const result = await sdk.revoke({ scope, returnKey }, idempotencyKey);
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    if (result.status === 'ok' && result.data) {
      commit({
        error: null,
        notice: `已提交撤销，受理号 ${result.data.receiptId}，待完成 ${result.data.pending}`,
        requestId: result.requestId ?? snapshot.requestId,
        busy: false,
        busyKey: '',
      });
      return result;
    }
    commit({ busy: false, busyKey: '' });
    return applyFailure(result);
  }

  function returnToEntry(): void {
    stateEpoch += 1;
    blocked = null;
    sessionSdk = null;
    csrfValue = '';
    dictionarySeq += 1;
    downloadSeq += 1;
    const next = emptySnapshot();
    next.phase = config ? 'anonymous' : 'config-loading';
    next.runtimeConfig = config;
    next.appId = config?.appId ?? '';
    next.configVersion = config?.configVersion ?? '';
    next.configDigest = configDigest;
    next.featureFlags = config ? { ...config.featureFlags } : {};
    next.resourceMap = buildResourceMap(config, [], []);
    snapshot = next;
    for (const listener of listeners) {
      try {
        listener(snapshot);
      } catch {
        // 忽略订阅方异常
      }
    }
  }

  async function reload(): Promise<void> {
    if (!config) {
      await loadRuntimeConfigInternal();
      return;
    }
    if (!snapshot.session || blocked) {
      const sessionResult = await loadSessionInternal();
      if (sessionResult.status !== 'ok') return;
    }
    if (!snapshot.context) {
      // 未进入上下文时重新读取入口，丢掉错误入口缓存后再进入首个可见入口
      const entriesResult = await loadEntriesInternal();
      if (entriesResult.status !== 'ok') return;
      if (snapshot.entries.length > 0) await enterEntryInternal(snapshot.entries[0]);
      return;
    }
    if (!snapshot.permissions) {
      const permResult = await loadPermissionsInternal();
      if (permResult.status !== 'ok') return;
    }
    if (snapshot.dictionary.length === 0 || snapshot.error) {
      await loadDictionaryInternal();
    }
  }

  async function enterEntryInternal(entry: EntryView): Promise<boolean> {
    const switched = await switchEntryInternal(entry);
    if (switched.status !== 'ok') return false;
    const permissions = await loadPermissionsInternal();
    if (permissions.status !== 'ok') return false;
    const dictionary = await loadDictionaryInternal();
    return dictionary.status === 'ok';
  }

  async function loginInternal(input: LoginInput = {}): Promise<RequestResult<{ redirect: string }>> {
    const guard = guardAction('auth.login');
    if (guard) return guard as RequestResult<{ redirect: string }>;
    const sdk = ensureSessionSdk();
    if (!sdk) return failure('failed', 'UNAVAILABLE', '无法创建会话客户端');
    const myEpoch = stateEpoch;
    setBusy(true, 'login');
    const result = await sdk.startLogin({
      entryId: input.entryId ?? options.entryId,
      poolId: input.poolId ?? options.poolId,
      returnKey: input.returnKey ?? 'home',
    });
    if (myEpoch !== stateEpoch) return { status: 'stale', stale: true, message: '旧请求结果已丢弃' };
    if (result.status === 'ok' && result.data?.redirect) {
      commit({
        error: null,
        requestId: result.requestId ?? snapshot.requestId,
        busy: false,
        busyKey: '',
        notice: '登录跳转地址已通过签发方白名单校验',
      });
      return result;
    }
    commit({ busy: false, busyKey: '' });
    const withRequestId: RequestResult<{ redirect: string }> = result.requestId
      ? result
      : { ...result, requestId: makeRequestId('req-login') };
    const failed = applyFailure(withRequestId);
    // 登录失败保持匿名页可重试，不清空登录入口
    if (failed.status !== 'expired' && failed.status !== 'denied') commit({ phase: 'anonymous' });
    return failed;
  }

  return {
    subscribe(listener) {
      listeners.add(listener);
      return () => listeners.delete(listener);
    },
    getSnapshot() {
      return {
        ...snapshot,
        entries: snapshot.entries.map((entry) => ({ ...entry })),
        dictionary: snapshot.dictionary.map((item) => ({ ...item })),
        files: snapshot.files.map((file) => ({ ...file })),
        permissions: snapshot.permissions
          ? { actions: [...snapshot.permissions.actions], revision: snapshot.permissions.revision }
          : null,
        context: snapshot.context ? { ...snapshot.context } : null,
        session: snapshot.session ? { ...snapshot.session } : null,
        runtimeConfig: snapshot.runtimeConfig ? { ...snapshot.runtimeConfig, featureFlags: { ...snapshot.runtimeConfig.featureFlags } } : null,
        reference: snapshot.reference ? { ...snapshot.reference } : null,
        download: snapshot.download ? { ...snapshot.download } : null,
        resourceMap: snapshot.resourceMap,
      };
    },
    getResourceMap() {
      return buildResourceMap(config, snapshot.entries, snapshot.dictionary);
    },
    getRuntimeConfig() {
      return config ? { ...config, featureFlags: { ...config.featureFlags } } : null;
    },
    authorizeAction,
    validateOrigin(origin: string) {
      return validateConsumerOrigin(origin, currentOrigin());
    },
    loadRuntimeConfig: loadRuntimeConfigInternal,
    login: loginInternal,
    loadSession: loadSessionInternal,
    loadEntries: loadEntriesInternal,
    loadPermissions: loadPermissionsInternal,
    switchEntry: switchEntryInternal,
    enterEntry: enterEntryInternal,
    async switchPool(poolId: string) {
      if (!config) return failure('rejected', 'INVALID_CONFIG', '运行配置尚未加载');
      if (typeof poolId !== 'string' || !poolId) return failure('rejected', 'INVALID_INPUT', '池标识无效');
      // 切池先丢弃旧内存会话与上下文，再走登录跳转，由新会话重建身份
      stateEpoch += 1;
      sessionSdk = null;
      csrfValue = '';
      blocked = null;
      dictionarySeq += 1;
      downloadSeq += 1;
      commit({
        session: null,
        entries: [],
        context: null,
        activeEntry: null,
        permissions: null,
        dictionary: [],
        dictionaryTotal: 0,
        files: [],
        reference: null,
        download: null,
        error: null,
        unknownWrite: null,
        notice: '',
        phase: 'anonymous',
        requestId: '',
      });
      return loginInternal({ poolId });
    },
    loadDictionary: loadDictionaryInternal,
    uploadFile: uploadFileInternal,
    bindReference(input) {
      return referenceWrite('BIND', input);
    },
    unbindReference(input) {
      return referenceWrite('UNBIND', input);
    },
    downloadReference: downloadInternal,
    logout: logoutInternal,
    revoke: revokeInternal,
    returnToEntry,
    reload,
  };
}
