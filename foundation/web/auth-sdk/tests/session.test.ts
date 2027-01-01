import { describe, expect, it, vi } from 'vitest';
import {
  CONTEXT_EXPIRED_MESSAGE,
  createSessionSdk,
  findSensitiveStorageKeys,
  validateAuthRedirect,
  type FetchLike,
  type SessionSdkOptions,
} from '../session';

interface RecordedCall {
  url: string;
  init: RequestInit;
  headers: Record<string, string>;
}

/** 合成响应：只实现 SDK 用到的 status/headers/json 三个成员。 */
function jsonResponse(status: number, body: unknown, headers: Record<string, string> = {}): Response {
  const normalized: Record<string, string> = {};
  for (const [key, value] of Object.entries(headers)) normalized[key.toLowerCase()] = value;
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: { get: (name: string) => normalized[name.toLowerCase()] ?? null },
    json: async () => body,
  } as unknown as Response;
}

// 固定使用远期时间，避免测试夹具随系统日期推移被判定为已过期
const FUTURE_EXPIRES_AT = '2099-01-01T00:00:00Z';

const SESSION_BODY = {
  pool_id: 'P',
  user_id: 'u1',
  expires_at: FUTURE_EXPIRES_AT,
  csrf: 'csrf-1',
  request_id: 'req-1',
};

function makeSdk(overrides: Partial<SessionSdkOptions> & { fetchImpl: FetchLike }) {
  return createSessionSdk({
    apiBase: '/api',
    appId: 'sandbox-web',
    configVersion: '2026.12.31-1',
    allowedIssuerOrigins: ['https://id.example.invalid'],
    origin: 'https://app.example.test',
    ...overrides,
  });
}

function contextBody(contextRef: string, expiresAt = FUTURE_EXPIRES_AT, revision = 1) {
  return {
    context_ref: contextRef,
    expires_at: expiresAt,
    revision,
    app_id: 'sandbox-web',
    request_id: 'req-1',
  };
}

function record(calls: RecordedCall[], url: string, init: RequestInit = {}): RecordedCall {
  const headers = (init.headers ?? {}) as Record<string, string>;
  const call = { url, init, headers };
  calls.push(call);
  return call;
}

describe('U06 登录 SDK 与页面授权', () => {
  it('ac01 switchTenantClearsOldStateAndActionsFollowServerResult', async () => {
    const calls: RecordedCall[] = [];
    const fetchImpl: FetchLike = async (url, init = {}) => {
      const { headers } = record(calls, url, init);
      if (url === '/api/v1/session') return jsonResponse(200, SESSION_BODY);
      if (url === '/api/v1/contexts') {
        const body = JSON.parse(String(init.body)) as { tenant_id: string };
        return jsonResponse(200, contextBody(`ctx-${body.tenant_id}`));
      }
      if (url === '/api/v1/navigation') {
        return jsonResponse(
          200,
          headers['X-HH-Context'] === 'ctx-T1'
            ? {
                actions: ['doc.read', 'doc.archive'],
                menus: [{ resource_id: 'docList', name: '甲租户文档列表', kind: 'MENU', enabled: true }],
                fields: [],
                request_id: 'req-1',
              }
            : {
                actions: ['doc.read'],
                menus: [{ resource_id: 'docList', name: '乙租户文档列表', kind: 'MENU', enabled: true }],
                fields: [],
                request_id: 'req-1',
              },
        );
      }
      if (url === '/api/v1/permissions/me') {
        return jsonResponse(
          200,
          headers['X-HH-Context'] === 'ctx-T1'
            ? { actions: ['doc.read', 'doc.archive'], revision: 3, request_id: 'req-1' }
            : { actions: ['doc.read'], revision: 4, request_id: 'req-1' },
        );
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const sdk = makeSdk({ fetchImpl });
    expect((await sdk.loadSession()).status).toBe('ok');
    expect((await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' })).status).toBe('ok');
    expect((await sdk.loadNavigation()).status).toBe('ok');
    expect((await sdk.loadPermissions()).status).toBe('ok');
    expect(sdk.getState().navigation?.actions).toEqual(['doc.read', 'doc.archive']);
    expect(sdk.getState().permissions?.revision).toBe(3);

    const epochBefore = sdk.getState().epoch;
    const switched = await sdk.switchTenant({ entryId: 'webA', tenantId: 'T2', memberId: 'm1', orgId: 'o1' });
    expect(switched.status).toBe('ok');
    const state = sdk.getState();
    expect(state.context?.tenantId).toBe('T2');
    // 切换租户清空过期状态：旧导航与旧权限缓存不再保留
    expect(state.navigation).toBeNull();
    expect(state.permissions).toBeNull();
    expect(state.epoch).toBeGreaterThan(epochBefore);
    expect(sdk.isContextCurrent('ctx-T1')).toBe(false);
    expect(sdk.isContextCurrent('ctx-T2')).toBe(true);

    expect((await sdk.loadNavigation()).status).toBe('ok');
    expect((await sdk.loadPermissions()).status).toBe('ok');
    expect(sdk.getState().navigation?.menus[0]?.name).toBe('乙租户文档列表');
    expect(sdk.getState().navigation?.actions).toEqual(['doc.read']);
    expect(sdk.getState().permissions?.actions).toEqual(['doc.read']);
  });

  it('ac01 lateNavigationResponseFromPreviousTenantIsDiscarded', async () => {
    let releaseOld: (() => void) | null = null;
    const oldGate = new Promise<void>((resolve) => {
      releaseOld = resolve;
    });
    let navigationCalls = 0;
    const fetchImpl: FetchLike = async (url, init = {}) => {
      if (url === '/api/v1/session') return jsonResponse(200, SESSION_BODY);
      if (url === '/api/v1/contexts') {
        const body = JSON.parse(String(init.body)) as { tenant_id: string };
        return jsonResponse(200, contextBody(`ctx-${body.tenant_id}`));
      }
      if (url === '/api/v1/navigation') {
        navigationCalls += 1;
        if (navigationCalls === 1) {
          await oldGate;
          return jsonResponse(200, {
            actions: ['doc.old'],
            menus: [{ resource_id: 'docList', name: '旧租户菜单', kind: 'MENU', enabled: true }],
            fields: [],
            request_id: 'req-old',
          });
        }
        return jsonResponse(200, {
          actions: ['doc.new'],
          menus: [{ resource_id: 'docList', name: '新租户菜单', kind: 'MENU', enabled: true }],
          fields: [],
          request_id: 'req-new',
        });
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const sdk = makeSdk({ fetchImpl });
    await sdk.loadSession();
    await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' });
    const pendingOld = sdk.loadNavigation();
    expect((await sdk.switchTenant({ entryId: 'webA', tenantId: 'T2', memberId: 'm1', orgId: 'o1' })).status).toBe('ok');
    releaseOld?.();
    const oldResult = await pendingOld;
    // 迟到响应属于旧代次：丢弃，不覆盖新租户状态
    expect(oldResult.status).toBe('stale');
    expect(oldResult.stale).toBe(true);
    expect(sdk.getState().navigation).toBeNull();
    expect((await sdk.loadNavigation()).status).toBe('ok');
    expect(sdk.getState().navigation?.menus[0]?.name).toBe('新租户菜单');
    expect(sdk.getState().navigation?.actions).toEqual(['doc.new']);
  });

  it('ac02 sessionCookieIsHttpOnlyAndNoTokensInBrowserStorage', async () => {
    const calls: RecordedCall[] = [];
    const fetchImpl: FetchLike = async (url, init = {}) => {
      record(calls, url, init);
      if (url === '/api/v1/session') {
        return jsonResponse(
          200,
          SESSION_BODY,
          { 'set-cookie': '__Host-hh=opaque-session; Path=/; Secure; HttpOnly; SameSite=Lax' },
        );
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const sdk = makeSdk({ fetchImpl });
    const cookieBefore = document.cookie;
    const result = await sdk.loadSession();
    expect(result.status).toBe('ok');
    expect(result.data).toEqual({ poolId: 'P', userId: 'u1', expiresAt: FUTURE_EXPIRES_AT });
    // 会话摘要不含 csrf，SDK 状态里也没有任何令牌
    expect(JSON.stringify(result.data)).not.toContain('csrf-1');
    expect(JSON.stringify(sdk.getState())).not.toContain('csrf-1');
    expect(JSON.stringify(sdk.getState())).not.toContain('opaque-session');
    // 会话 Cookie 不对脚本开放，SDK 不触碰浏览器 Cookie 与存储
    expect(document.cookie).toBe(cookieBefore);
    expect(document.cookie).not.toContain('opaque-session');
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    expect(findSensitiveStorageKeys(Object.keys(window.localStorage))).toEqual([]);
    expect(findSensitiveStorageKeys(Object.keys(window.sessionStorage))).toEqual([]);
    const sessionCall = calls.find((call) => call.url === '/api/v1/session');
    expect(sessionCall?.url.startsWith('/api/')).toBe(true);
    expect(sessionCall?.init.credentials).toBe('same-origin');
    expect(sessionCall?.headers.Authorization).toBeUndefined();
  });

  it('ac02 validWriteSucceedsWhileOriginMismatchAndMissingCsrfAreRejectedWithoutSideEffect', async () => {
    const writes: RecordedCall[] = [];
    let release: (() => void) | null = null;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    const fetchImpl: FetchLike = async (url, init = {}) => {
      const call = record([], url, init);
      if (url === '/api/v1/session') return jsonResponse(200, SESSION_BODY);
      if (url === '/api/v1/contexts') return jsonResponse(200, contextBody('ctx-T1'));
      if (url === '/api/v1/documents') {
        writes.push(call);
        await gate;
        return jsonResponse(200, { id: 'doc-1', request_id: 'req-2' });
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const sdk = makeSdk({ fetchImpl });
    // 未加载会话（无 CSRF）时写入被拒绝，零请求
    const before = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '无 CSRF' },
      idempotencyKey: 'w-1',
    });
    expect(before.status).toBe('rejected');
    expect(before.code).toBe('CSRF_MISSING');
    expect(writes).toHaveLength(0);

    await sdk.loadSession();
    await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' });

    // 来源不符拒绝，零请求
    const evil = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '非法来源' },
      origin: 'https://evil.example',
      idempotencyKey: 'w-2',
    });
    expect(evil.status).toBe('rejected');
    expect(evil.code).toBe('ORIGIN_MISMATCH');
    expect(writes).toHaveLength(0);

    // 合法写入 + 双击防连点：只发出一次请求
    const first = sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '合法写入' },
      idempotencyKey: 'w-3',
    });
    const second = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '合法写入' },
      idempotencyKey: 'w-3',
    });
    expect(second.status).toBe('rejected');
    expect(second.code).toBe('DUPLICATE_SUBMIT');
    release?.();
    const ok = await first;
    expect(ok.status).toBe('ok');
    expect(writes).toHaveLength(1);
    expect(writes[0].headers['X-CSRF-Token']).toBe('csrf-1');
    expect(writes[0].headers['Idempotency-Key']).toBe('w-3');
    expect(writes[0].headers['X-HH-Context']).toBe('ctx-T1');
    expect(writes[0].headers.Authorization).toBeUndefined();
  });

  it('ac03 expiredOrDeniedWriteClearsSensitiveStateAndNeverRefreshesToken', async () => {
    let mode: '401' | '403' = '401';
    const urls: string[] = [];
    const fetchImpl: FetchLike = async (url, init = {}) => {
      urls.push(url);
      if (url === '/api/v1/session') return jsonResponse(200, SESSION_BODY);
      if (url === '/api/v1/contexts') return jsonResponse(200, contextBody('ctx-T1'));
      if (url === '/api/v1/documents') {
        if (mode === '401') {
          return jsonResponse(401, { code: 'SESSION_REQUIRED', message: '会话已过期', request_id: 'req-401' });
        }
        return jsonResponse(403, { code: 'DENIED', message: '无权执行该操作', request_id: 'req-403' });
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const onSensitiveCleared = vi.fn();
    const sdk = makeSdk({ fetchImpl, onSensitiveCleared });
    await sdk.loadSession();
    await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' });
    const expired = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '敏感表单' },
      idempotencyKey: 'w-401',
    });
    expect(expired.status).toBe('expired');
    expect(onSensitiveCleared).toHaveBeenCalledTimes(1);
    expect(sdk.getState().session).toBeNull();
    expect(sdk.getState().context).toBeNull();

    // 过期后不再重复提交，也不在浏览器刷新令牌
    const again = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '敏感表单' },
      idempotencyKey: 'w-401-retry',
    });
    expect(again.status).toBe('rejected');
    expect(again.code).toBe('CSRF_MISSING');
    expect(urls.some((url) => /token|refresh|oauth/i.test(url))).toBe(false);

    // 失权（403）同样清理旧敏感态
    await sdk.loadSession();
    await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' });
    mode = '403';
    const denied = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '敏感表单' },
      idempotencyKey: 'w-403',
    });
    expect(denied.status).toBe('denied');
    expect(onSensitiveCleared).toHaveBeenCalledTimes(2);
    expect(sdk.getState().session).toBeNull();
    expect(sdk.getState().context).toBeNull();
  });

  it('ac04 expiredFormPromptsRefreshAndNeverResubmitsWithNewTenant', async () => {
    let current = Date.parse('2026-12-31T23:00:00Z');
    let ctxExpires = '2026-12-31T23:30:00Z';
    let writes = 0;
    let conflict = false;
    const fetchImpl: FetchLike = async (url, init = {}) => {
      if (url === '/api/v1/session') return jsonResponse(200, SESSION_BODY);
      if (url === '/api/v1/contexts') return jsonResponse(200, contextBody('ctx-old', ctxExpires));
      if (url === '/api/v1/documents') {
        writes += 1;
        if (conflict) {
          return jsonResponse(409, { code: 'CONTEXT_STALE', message: CONTEXT_EXPIRED_MESSAGE, request_id: 'req-409' });
        }
        return jsonResponse(200, { id: 'doc-1', request_id: 'req-2' });
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const sdk = makeSdk({ fetchImpl, now: () => current });
    await sdk.loadSession();
    await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' });
    current = Date.parse('2026-12-31T23:45:00Z');
    const expired = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '旧表单' },
      idempotencyKey: 'w-old',
    });
    expect(expired.status).toBe('expired');
    expect(expired.code).toBe('CONTEXT_EXPIRED');
    expect(expired.message).toBe(CONTEXT_EXPIRED_MESSAGE);
    expect(writes).toBe(0);
    expect(sdk.getState().context).toBeNull();
    const retry = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '旧表单' },
      idempotencyKey: 'w-old',
    });
    expect(retry.status).toBe('rejected');
    expect(retry.code).toBe('CONTEXT_REQUIRED');
    expect(writes).toBe(0);

    // 服务端判定上下文过期（409）时同样不自动换租户重提
    ctxExpires = FUTURE_EXPIRES_AT;
    await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' });
    conflict = true;
    const stale = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '旧表单' },
      idempotencyKey: 'w-old-2',
    });
    expect(stale.status).toBe('conflict');
    expect(stale.message).toBe(CONTEXT_EXPIRED_MESSAGE);
    expect(writes).toBe(1);
  });

  it('ac05 entryOrConfigVersionChangeDropsOldContextAndRejectsInvalidVersion', async () => {
    const fetchImpl: FetchLike = async (url) => {
      if (url === '/api/v1/session') return jsonResponse(200, SESSION_BODY);
      if (url === '/api/v1/contexts') return jsonResponse(200, contextBody('ctx-1'));
      if (url === '/api/v1/navigation') {
        return jsonResponse(200, {
          actions: ['doc.read'],
          menus: [{ resource_id: 'docList', name: '文档列表', kind: 'MENU', enabled: true }],
          fields: [],
          request_id: 'req-1',
        });
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const sdk = makeSdk({ fetchImpl });
    await sdk.loadSession();
    await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' });
    await sdk.loadNavigation();
    const epochBefore = sdk.getState().epoch;
    const same = sdk.onConfigChanged({ appId: 'sandbox-web', configVersion: '2026.12.31-1' });
    expect(same.status).toBe('ok');
    expect(same.data?.reset).toBe(false);
    expect(sdk.getState().context).not.toBeNull();

    const changed = sdk.onConfigChanged({ appId: 'sandbox-web', configVersion: '2027.01.01-2' });
    expect(changed.status).toBe('ok');
    expect(changed.data?.reset).toBe(true);
    expect(sdk.getState().context).toBeNull();
    expect(sdk.getState().navigation).toBeNull();
    expect(sdk.getState().epoch).toBeGreaterThan(epochBefore);

    const invalid = sdk.onConfigChanged({ appId: 'sandbox-web', configVersion: 'bad version!' });
    expect(invalid.status).toBe('rejected');
    expect(invalid.code).toBe('INVALID_CONFIG');
  });

  it('ac05 externalOriginProtocolRelativeAndInvalidVersionCannotTriggerLoginRedirect', async () => {
    const allowed = ['https://id.example.invalid'];
    expect(validateAuthRedirect('https://id.example.invalid/P/authorize', allowed).ok).toBe(true);
    expect(validateAuthRedirect('/login', allowed).ok).toBe(true);
    expect(validateAuthRedirect('https://evil.example/P/authorize', allowed).ok).toBe(false);
    expect(validateAuthRedirect('//evil.example/P/authorize', allowed).ok).toBe(false);
    expect(validateAuthRedirect('javascript:alert(1)', allowed).ok).toBe(false);
    expect(validateAuthRedirect('http://id.example.invalid/P/authorize', allowed).ok).toBe(false);
    expect(validateAuthRedirect('https://user:pass@id.example.invalid/P', allowed).ok).toBe(false);

    let location = 'https://id.example.invalid/P/authorize';
    const fetchImpl: FetchLike = async (url) => {
      if (url.startsWith('/api/v1/auth/start')) return jsonResponse(303, {}, { location });
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const sdk = makeSdk({ fetchImpl });
    const good = await sdk.startLogin({ entryId: 'webA', poolId: 'P', returnKey: 'home' });
    expect(good.status).toBe('ok');
    expect(good.data?.redirect).toBe('https://id.example.invalid/P/authorize');

    location = 'https://evil.example/P/authorize';
    const bad = await sdk.startLogin({ entryId: 'webA', poolId: 'P', returnKey: 'home' });
    expect(bad.status).toBe('rejected');
    expect(bad.code).toBe('AUTH_REDIRECT_REJECTED');

    location = '//evil.example/P/authorize';
    const relative = await sdk.startLogin({ entryId: 'webA', poolId: 'P', returnKey: 'home' });
    expect(relative.status).toBe('rejected');

    // 无效配置版本不能创建 SDK，也不能发起登录跳转
    expect(() => makeSdk({ fetchImpl, configVersion: 'invalid version' })).toThrow();
  });

  it('v3a04 cookieAttributesStorageAndWriteMatrixHaveNoIllegalSideEffects', async () => {
    const writes: RecordedCall[] = [];
    const setCookie = '__Host-hh=opaque-session-value; Path=/; Secure; HttpOnly; SameSite=Lax';
    const fetchImpl: FetchLike = async (url, init = {}) => {
      const call = record([], url, init);
      if (url === '/api/v1/session') {
        return jsonResponse(200, SESSION_BODY, { 'set-cookie': setCookie });
      }
      if (url === '/api/v1/contexts') return jsonResponse(200, contextBody('ctx-T1'));
      if (url === '/api/v1/documents') {
        if (call.headers['X-CSRF-Token'] !== 'csrf-1' || call.headers['X-HH-Context'] !== 'ctx-T1') {
          return jsonResponse(403, { code: 'DENIED', message: '非法写入', request_id: 'req-403' });
        }
        writes.push(call);
        return jsonResponse(200, { id: 'doc-1', request_id: 'req-2' });
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const sdk = makeSdk({ fetchImpl });
    const cookieSnapshot = document.cookie;
    await sdk.loadSession();
    await sdk.createContext({ entryId: 'webA', tenantId: 'T1', memberId: 'm1', orgId: 'o1' });
    // 脱敏 Cookie 属性：HttpOnly、Secure、仅本主机前缀，脚本不可读
    expect(setCookie).toContain('HttpOnly');
    expect(setCookie).toContain('Secure');
    expect(setCookie.startsWith('__Host-')).toBe(true);
    expect(setCookie).toContain('Path=/');
    expect(document.cookie).toBe(cookieSnapshot);
    expect(document.cookie).not.toContain('opaque-session-value');
    // 浏览器存储检查：不持有任何令牌或会话值
    expect(window.localStorage.length).toBe(0);
    expect(window.sessionStorage.length).toBe(0);
    expect(
      findSensitiveStorageKeys([...Object.keys(window.localStorage), ...Object.keys(window.sessionStorage)]),
    ).toEqual([]);
    // 合法写入成功
    const ok = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '合法写入' },
      idempotencyKey: 'v-1',
    });
    expect(ok.status).toBe('ok');
    expect(writes).toHaveLength(1);
    // 非法来源与缺失 CSRF：拒绝且零副作用
    const evil = await sdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '非法来源' },
      origin: 'https://evil.example',
      idempotencyKey: 'v-2',
    });
    expect(evil.status).toBe('rejected');
    expect(evil.code).toBe('ORIGIN_MISMATCH');
    expect(writes).toHaveLength(1);
    const missingCsrfSdk = makeSdk({ fetchImpl });
    const missing = await missingCsrfSdk.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '缺 CSRF' },
      idempotencyKey: 'v-3',
    });
    expect(missing.status).toBe('rejected');
    expect(missing.code).toBe('CSRF_MISSING');
    expect(writes).toHaveLength(1);
  });

  it('v3a10 twoTabsSameResourceInDifferentTenantsRejectOldContextAndDiscardLateResponses', async () => {
    interface Ctx {
      tenantId: string;
      revision: number;
      valid: boolean;
    }
    const contexts = new Map<string, Ctx>();
    const writes: Array<{ context: string; tenant: string; body: unknown }> = [];
    let sessionRevision = 1;
    let seq = 0;
    let switchingTenant = false;
    let releaseLate: (() => void) | null = null;
    const lateGate = new Promise<void>((resolve) => {
      releaseLate = resolve;
    });
    let navigationCalls = 0;
    let delayNextNavigation = false;
    const fetchImpl: FetchLike = async (url, init = {}) => {
      const headers = (init.headers ?? {}) as Record<string, string>;
      if (url === '/api/v1/session') return jsonResponse(200, SESSION_BODY);
      if (url === '/api/v1/contexts') {
        const body = JSON.parse(String(init.body)) as { tenant_id: string };
        // 切换租户：会话上下文代次递增，旧代次上下文全部失效
        if (switchingTenant) {
          switchingTenant = false;
          sessionRevision += 1;
          for (const ctx of contexts.values()) ctx.valid = false;
        }
        seq += 1;
        const ref = `ctx-${body.tenant_id}-${seq}`;
        contexts.set(ref, { tenantId: body.tenant_id, revision: sessionRevision, valid: true });
        return jsonResponse(200, contextBody(ref, FUTURE_EXPIRES_AT, sessionRevision));
      }
      if (url === '/api/v1/navigation') {
        const ctx = contexts.get(headers['X-HH-Context']);
        navigationCalls += 1;
        if (delayNextNavigation) {
          delayNextNavigation = false;
          await lateGate;
        }
        if (!ctx || !ctx.valid) {
          return jsonResponse(409, { code: 'CONTEXT_STALE', message: CONTEXT_EXPIRED_MESSAGE, request_id: 'req-409' });
        }
        return jsonResponse(200, {
          actions: ['doc.read'],
          menus: [
            {
              resource_id: 'docList',
              name: ctx.tenantId === 'T-A' ? '甲租户文档列表' : '乙租户文档列表',
              kind: 'MENU',
              enabled: true,
            },
          ],
          fields: [],
          request_id: 'req-1',
        });
      }
      if (url === '/api/v1/documents') {
        const ctx = contexts.get(headers['X-HH-Context']);
        if (!ctx || !ctx.valid) {
          return jsonResponse(409, { code: 'CONTEXT_STALE', message: CONTEXT_EXPIRED_MESSAGE, request_id: 'req-409' });
        }
        writes.push({ context: headers['X-HH-Context'], tenant: ctx.tenantId, body: JSON.parse(String(init.body)) });
        return jsonResponse(200, { id: 'doc-1', request_id: 'req-2' });
      }
      return jsonResponse(404, { code: 'NOT_FOUND', message: 'not found' });
    };
    const tabA = makeSdk({ fetchImpl });
    const tabB = makeSdk({ fetchImpl });
    await tabA.loadSession();
    await tabB.loadSession();
    const ctxA = await tabA.createContext({ entryId: 'webA', tenantId: 'T-A', memberId: 'm1', orgId: 'o1' });
    const ctxB = await tabB.createContext({ entryId: 'webA', tenantId: 'T-B', memberId: 'm2', orgId: 'o2' });
    expect(ctxA.status).toBe('ok');
    expect(ctxB.status).toBe('ok');
    expect(ctxA.data?.tenantId).toBe('T-A');
    expect(ctxB.data?.tenantId).toBe('T-B');
    // 两页同号资源分别属于甲乙租户
    expect((await tabA.loadNavigation()).status).toBe('ok');
    expect((await tabB.loadNavigation()).status).toBe('ok');
    expect(tabA.getState().navigation?.menus[0]?.name).toBe('甲租户文档列表');
    expect(tabB.getState().navigation?.menus[0]?.name).toBe('乙租户文档列表');
    expect(navigationCalls).toBe(2);

    // 页 A 读取旧租户导航（模拟旧响应迟到），随后切换到乙租户
    delayNextNavigation = true;
    const lateNavA = tabA.loadNavigation();
    const oldRefA = ctxA.data?.contextRef ?? '';
    switchingTenant = true;
    const switchedA = await tabA.switchTenant({ entryId: 'webA', tenantId: 'T-B', memberId: 'm1', orgId: 'o1' });
    expect(switchedA.status).toBe('ok');
    expect(switchedA.data?.tenantId).toBe('T-B');
    releaseLate?.();
    const lateResult = await lateNavA;
    expect(lateResult.status).toBe('stale');
    expect(lateResult.stale).toBe(true);
    expect(tabA.getState().navigation).toBeNull();
    expect(tabA.isContextCurrent(oldRefA)).toBe(false);
    expect((await tabA.loadNavigation()).status).toBe('ok');
    expect(tabA.getState().navigation?.menus[0]?.name).toBe('乙租户文档列表');

    // 页 B 仍持有旧代次上下文，提交旧表单被服务端拒绝且零写入
    const oldSubmitB = await tabB.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '乙租户旧表单' },
      idempotencyKey: 'tab-b-old',
    });
    expect(oldSubmitB.status).toBe('conflict');
    expect(writes).toHaveLength(0);

    // 页 A 使用新代次上下文提交成功，写入只落在当前租户
    const submitA = await tabA.write({
      method: 'POST',
      path: '/v1/documents',
      body: { title: '新上下文表单' },
      idempotencyKey: 'tab-a-new',
    });
    expect(submitA.status).toBe('ok');
    expect(writes).toHaveLength(1);
    expect(writes[0].tenant).toBe('T-B');
    expect(writes.some((item) => item.tenant === 'T-A')).toBe(false);
  });
});
