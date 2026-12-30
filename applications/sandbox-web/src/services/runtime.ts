export type RuntimePhase = 'loading' | 'ready' | 'not-ready' | 'unauthorized' | 'error' | 'empty';

export interface RuntimeSnapshot {
  phase: RuntimePhase;
  version?: string;
  digest?: string;
  liveStatus?: string;
  readyStatus?: string;
  requestId?: string;
  code?: string;
  message?: string;
}

export interface RuntimeFetchOptions {
  fetchImpl?: typeof fetch;
  signal?: AbortSignal;
}

interface ProbeResponse {
  kind: 'ok' | 'empty' | 'unauthorized' | 'error';
  status: number;
  body?: Record<string, unknown>;
  requestId?: string;
  code?: string;
  message?: string;
}

type FetchLike = typeof fetch;

const FALLBACK_ERROR = '读取服务状态失败';

export function apiUrl(apiBase: string, path: string): string {
  const base = apiBase === '/' ? '' : apiBase.replace(/\/+$/, '');
  return `${base}${path}`;
}

export function makeUiRequestId(): string {
  const randomUUID = globalThis.crypto?.randomUUID;
  if (typeof randomUUID === 'function') return `ui-${randomUUID.call(globalThis.crypto)}`;
  return `ui-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}

export function isAbortError(error: unknown): boolean {
  return Boolean(error && typeof error === 'object' && 'name' in error && (error as { name?: string }).name === 'AbortError');
}

function errorSnapshot(code: string, message: string, requestId = makeUiRequestId()): RuntimeSnapshot {
  return { phase: 'error', code, message, requestId };
}

function failureFrom(response: ProbeResponse): RuntimeSnapshot {
  if (response.kind === 'unauthorized') {
    return {
      phase: 'unauthorized',
      code: response.code ?? 'DENIED',
      message: '无权访问，请重新授权',
      requestId: response.requestId ?? makeUiRequestId(),
    };
  }
  if (response.kind === 'empty') {
    return { phase: 'empty', requestId: response.requestId ?? makeUiRequestId() };
  }
  return errorSnapshot(
    response.code ?? `HTTP_${response.status}`,
    response.message ?? (response.status ? `服务返回错误（${response.status}）` : FALLBACK_ERROR),
    response.requestId ?? makeUiRequestId(),
  );
}

async function requestJson(fetchImpl: FetchLike, url: string, signal?: AbortSignal): Promise<ProbeResponse> {
  let response: Response;
  try {
    response = await fetchImpl(url, {
      method: 'GET',
      credentials: 'same-origin',
      cache: 'no-store',
      headers: { Accept: 'application/json' },
      signal,
    });
  } catch (error) {
    if (isAbortError(error)) throw error;
    return { kind: 'error', status: 0, code: 'UNAVAILABLE', message: '无法连接服务' };
  }
  const text = await response.text();
  let body: Record<string, unknown> | undefined;
  if (text.trim()) {
    try {
      const parsed: unknown = JSON.parse(text);
      if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) body = parsed as Record<string, unknown>;
    } catch {
      return { kind: 'error', status: response.status, code: 'INVALID_RESPONSE', message: FALLBACK_ERROR };
    }
  }
  const bodyRequestId = typeof body?.request_id === 'string' ? body.request_id : undefined;
  const requestId = response.headers?.get?.('X-Request-Id') || bodyRequestId || makeUiRequestId();
  const bodyCode = typeof body?.code === 'string' ? body.code : undefined;
  if (response.status === 401 || response.status === 403) {
    return { kind: 'unauthorized', status: response.status, body, requestId, code: bodyCode ?? 'DENIED' };
  }
  if (response.status === 204 || (!text.trim() && response.ok)) {
    return { kind: 'empty', status: response.status, requestId };
  }
  if (!response.ok) {
    return {
      kind: 'error',
      status: response.status,
      body,
      requestId,
      code: bodyCode ?? `HTTP_${response.status}`,
      message: response.status === 503 ? '服务暂不可用' : `服务返回错误（${response.status}）`,
    };
  }
  return { kind: 'ok', status: response.status, body, requestId };
}

export async function fetchRuntimeSnapshot(apiBase: string, options: RuntimeFetchOptions = {}): Promise<RuntimeSnapshot> {
  const fetchImpl = options.fetchImpl ?? (typeof fetch === 'function' ? fetch.bind(globalThis) : undefined);
  if (!fetchImpl) return errorSnapshot('UNAVAILABLE', '当前环境无法请求服务');

  const versionResponse = await requestJson(fetchImpl, apiUrl(apiBase, '/v1/version'), options.signal);
  if (versionResponse.kind !== 'ok') return failureFrom(versionResponse);
  const version = versionResponse.body?.version;
  const digest = versionResponse.body?.digest;
  if (typeof version !== 'string' || !version || typeof digest !== 'string' || !digest) {
    return { phase: 'empty', requestId: versionResponse.requestId ?? makeUiRequestId() };
  }

  const readyResponse = await requestJson(fetchImpl, apiUrl(apiBase, '/v1/health/ready'), options.signal);
  if (readyResponse.kind === 'unauthorized') return failureFrom(readyResponse);

  if (readyResponse.kind === 'error') {
    const unavailable = readyResponse.status === 503 && readyResponse.body?.code === 'UNAVAILABLE';
    if (!unavailable) return failureFrom(readyResponse);
    const liveResponse = await requestJson(fetchImpl, apiUrl(apiBase, '/v1/health/live'), options.signal);
    if (liveResponse.kind !== 'ok' && liveResponse.kind !== 'empty') return failureFrom(liveResponse);
    const liveStatus = typeof liveResponse.body?.status === 'string' ? liveResponse.body.status : 'UNAVAILABLE';
    return {
      phase: 'not-ready',
      version,
      digest,
      liveStatus,
      readyStatus: 'UNAVAILABLE',
      requestId: readyResponse.requestId ?? versionResponse.requestId ?? makeUiRequestId(),
      code: 'UNAVAILABLE',
      message: '服务尚未就绪，已禁止继续演示',
    };
  }
  if (readyResponse.kind === 'empty') return failureFrom(readyResponse);
  const readyStatus = readyResponse.body?.status;
  if (typeof readyStatus !== 'string') return { phase: 'empty', requestId: readyResponse.requestId ?? makeUiRequestId() };

  const liveResponse = await requestJson(fetchImpl, apiUrl(apiBase, '/v1/health/live'), options.signal);
  if (liveResponse.kind !== 'ok') return failureFrom(liveResponse);
  const liveStatus = liveResponse.body?.status;
  if (typeof liveStatus !== 'string') return { phase: 'empty', requestId: liveResponse.requestId ?? makeUiRequestId() };
  if (liveStatus !== 'UP') {
    return errorSnapshot('LIVE_NOT_UP', '存活探针状态异常', liveResponse.requestId);
  }
  return {
    phase: readyStatus === 'READY' ? 'ready' : 'not-ready',
    version,
    digest,
    liveStatus,
    readyStatus,
    requestId: versionResponse.requestId ?? readyResponse.requestId ?? liveResponse.requestId ?? makeUiRequestId(),
    ...(readyStatus === 'READY' ? {} : { code: 'NOT_READY', message: '服务尚未就绪，已禁止继续演示' }),
  };
}