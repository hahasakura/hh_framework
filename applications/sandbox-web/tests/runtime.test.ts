import { describe, expect, it, vi } from 'vitest';
import { apiUrl, fetchRuntimeSnapshot, isAbortError } from '@/services/runtime';

function response(status: number, body: unknown, headers: Record<string, string> = {}) {
  const text = body === undefined ? '' : typeof body === 'string' ? body : JSON.stringify(body);
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: { get: (name: string) => headers[name] ?? headers[name.toLowerCase()] ?? null },
    text: async () => text,
  } as unknown as Response;
}

type Handler = (url: string, init?: RequestInit) => Response | Promise<Response>;

function mockFetch(handler: Handler) {
  return vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => handler(String(input), init));
}

const versionBody = { version: '0.1.0', digest: 'a'.repeat(64), request_id: 'req-ver' };
const readyBody = { status: 'READY', request_id: 'req-ready' };
const liveBody = { status: 'UP', request_id: 'req-live' };

describe('运行探针适配层', () => {
  it('拼接同源 apiBase 路径', () => {
    expect(apiUrl('/', '/v1/version')).toBe('/v1/version');
    expect(apiUrl('/api/', '/v1/version')).toBe('/api/v1/version');
  });

  it('全部探针成功时汇总版本、摘要、存活与就绪', async () => {
    const fetchImpl = mockFetch((url, init) => {
      expect(init?.method).toBe('GET');
      expect(init?.credentials).toBe('same-origin');
      expect(url.startsWith('/v1/')).toBe(true);
      if (url === '/v1/version') return response(200, versionBody, { 'X-Request-Id': 'req-ver' });
      if (url === '/v1/health/ready') return response(200, readyBody, { 'X-Request-Id': 'req-ready' });
      if (url === '/v1/health/live') return response(200, liveBody, { 'X-Request-Id': 'req-live' });
      return response(404, { code: 'NOT_VISIBLE' });
    });
    const snapshot = await fetchRuntimeSnapshot('/', { fetchImpl: fetchImpl as unknown as typeof fetch });
    expect(snapshot).toEqual({
      phase: 'ready',
      version: '0.1.0',
      digest: 'a'.repeat(64),
      readyStatus: 'READY',
      liveStatus: 'UP',
      requestId: 'req-ver',
    });
    expect((fetchImpl.mock.calls[0][1] as RequestInit).headers).toEqual({ Accept: 'application/json' });
  });

  it('就绪 503 时保留版本与存活并禁止继续', async () => {
    const fetchImpl = mockFetch((url) => {
      if (url === '/v1/version') return response(200, versionBody, { 'X-Request-Id': 'req-ver' });
      if (url === '/v1/health/ready') return response(503, { code: 'UNAVAILABLE', request_id: 'req-ready', message: 'UNAVAILABLE', retryable: true }, { 'X-Request-Id': 'req-ready' });
      if (url === '/v1/health/live') return response(200, liveBody, { 'X-Request-Id': 'req-live' });
      return response(404, {});
    });
    const snapshot = await fetchRuntimeSnapshot('/', { fetchImpl: fetchImpl as unknown as typeof fetch });
    expect(snapshot).toMatchObject({
      phase: 'not-ready',
      version: '0.1.0',
      liveStatus: 'UP',
      readyStatus: 'UNAVAILABLE',
      code: 'UNAVAILABLE',
      requestId: 'req-ready',
    });
  });

  it('401/403 立即清空正文且不继续探测', async () => {
    const fetchImpl = mockFetch((url) => {
      if (url === '/v1/version') return response(403, { code: 'DENIED', request_id: 'req-denied' }, { 'X-Request-Id': 'req-denied' });
      return response(200, readyBody);
    });
    const snapshot = await fetchRuntimeSnapshot('/', { fetchImpl: fetchImpl as unknown as typeof fetch });
    expect(snapshot).toEqual({
      phase: 'unauthorized',
      code: 'DENIED',
      message: '无权访问，请重新授权',
      requestId: 'req-denied',
    });
    expect(snapshot.version).toBeUndefined();
    expect(snapshot.digest).toBeUndefined();
    expect(fetchImpl).toHaveBeenCalledTimes(1);
  });

  it('就绪拒绝权限时清空已读取的版本信息', async () => {
    const fetchImpl = mockFetch((url) => {
      if (url === '/v1/version') return response(200, versionBody);
      if (url === '/v1/health/ready') return response(401, { code: 'DENIED', request_id: 'req-unauth' });
      return response(200, liveBody);
    });
    const snapshot = await fetchRuntimeSnapshot('/', { fetchImpl: fetchImpl as unknown as typeof fetch });
    expect(snapshot.phase).toBe('unauthorized');
    expect(snapshot.version).toBeUndefined();
    expect(snapshot.digest).toBeUndefined();
    expect(fetchImpl).toHaveBeenCalledTimes(2);
  });

  it('空响应提示无基础运行页数据', async () => {
    const fetchImpl = mockFetch(() => response(204, undefined));
    const snapshot = await fetchRuntimeSnapshot('/', { fetchImpl: fetchImpl as unknown as typeof fetch });
    expect(snapshot.phase).toBe('empty');
  });

  it('网络失败、非 JSON 与 500 返回稳定错误', async () => {
    const offline = mockFetch(() => { throw new Error('offline'); });
    expect(await fetchRuntimeSnapshot('/', { fetchImpl: offline as unknown as typeof fetch })).toMatchObject({
      phase: 'error', code: 'UNAVAILABLE', message: '无法连接服务',
    });
    const invalid = mockFetch(() => response(200, '{'));
    expect(await fetchRuntimeSnapshot('/', { fetchImpl: invalid as unknown as typeof fetch })).toMatchObject({
      phase: 'error', code: 'INVALID_RESPONSE',
    });
    const serverError = mockFetch(() => response(500, { code: 'INTERNAL' }));
    expect(await fetchRuntimeSnapshot('/', { fetchImpl: serverError as unknown as typeof fetch })).toMatchObject({
      phase: 'error', code: 'INTERNAL',
    });
  });

  it('传递中止信号并识别 AbortError', async () => {
    const controller = new AbortController();
    const fetchImpl = mockFetch((_, init) => {
      expect(init?.signal).toBe(controller.signal);
      const error = new Error('aborted');
      error.name = 'AbortError';
      throw error;
    });
    const failure = await fetchRuntimeSnapshot('/', {
      fetchImpl: fetchImpl as unknown as typeof fetch,
      signal: controller.signal,
    }).catch((error: unknown) => error);
    expect(isAbortError(failure)).toBe(true);
  });
});