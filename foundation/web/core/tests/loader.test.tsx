import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  RUNTIME_CONFIG_PATH,
  RuntimeConfigGate,
  loadRuntimeConfig,
  useRuntimeConfig,
  type LoadRuntimeConfigResult,
} from '../src/index';

afterEach(cleanup);

const config = {
  schemaVersion: '1.0',
  appId: 'sandbox-web',
  configVersion: '2026.12.30-1',
  apiBase: '/',
  loginPath: '/login',
  featureFlags: { baseRuntime: true },
};

function response(status: number, body: string, headers: Record<string, string> = {}) {
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: { get: (name: string) => headers[name] ?? headers[name.toLowerCase()] ?? null },
    text: async () => body,
  } as unknown as Response;
}

function Child() {
  const value = useRuntimeConfig();
  return <div>已挂载 {value.config.appId} {value.config.configVersion}</div>;
}

describe('外置公开运行配置加载', () => {
  it('挂载前以同源无凭据方式读取配置并校验请求号', async () => {
    const fetchImpl = vi.fn(async () => response(200, JSON.stringify(config), { 'X-Request-Id': 'cfg-req-1' }));
    const result = await loadRuntimeConfig({ fetchImpl: fetchImpl as unknown as typeof fetch, requestId: 'local-1' });
    expect(fetchImpl).toHaveBeenCalledWith(RUNTIME_CONFIG_PATH, expect.objectContaining({
      method: 'GET', credentials: 'omit', cache: 'no-store', redirect: 'error',
    }));
    expect(result).toMatchObject({ ok: true, requestId: 'cfg-req-1' });
    if (result.ok) expect(result.digest).toMatch(/^[0-9a-f]{64}$/);
  });

  it('缺配置、非 JSON、请求失败和网络失败均有稳定错误码', async () => {
    const missing = await loadRuntimeConfig({ fetchImpl: (async () => response(404, '')) as unknown as typeof fetch, requestId: 'r1' });
    expect(missing).toMatchObject({ ok: false, code: 'CONFIG_MISSING', requestId: 'r1' });
    const empty = await loadRuntimeConfig({ fetchImpl: (async () => response(200, '  ')) as unknown as typeof fetch, requestId: 'r2' });
    expect(empty).toMatchObject({ ok: false, code: 'CONFIG_MISSING' });
    const badJson = await loadRuntimeConfig({ fetchImpl: (async () => response(200, '{')) as unknown as typeof fetch, requestId: 'r3' });
    expect(badJson).toMatchObject({ ok: false, code: 'CONFIG_INVALID' });
    const failed = await loadRuntimeConfig({ fetchImpl: (async () => response(500, 'x')) as unknown as typeof fetch, requestId: 'r4' });
    expect(failed).toMatchObject({ ok: false, code: 'CONFIG_REQUEST_FAILED' });
    const down = await loadRuntimeConfig({ fetchImpl: (async () => { throw new Error('offline'); }) as unknown as typeof fetch, requestId: 'r5' });
    expect(down).toMatchObject({ ok: false, code: 'CONFIG_UNAVAILABLE' });
  });

  it('配置版本不兼容时停在错误页，重试成功后挂载应用', async () => {
    const results: LoadRuntimeConfigResult[] = [
      { ok: false, code: 'CONFIG_VERSION_UNSUPPORTED', message: '不支持的配置版本：2.0', requestId: 'cfg-retry-1' },
      { ok: true, config: config as unknown as import('../src/index').RuntimeConfig, digest: 'a'.repeat(64), requestId: 'cfg-retry-2' },
    ];
    const loader = vi.fn(async () => results.shift() as LoadRuntimeConfigResult);
    render(<RuntimeConfigGate loader={loader}><Child /></RuntimeConfigGate>);
    expect(screen.getByRole('status').textContent).toContain('正在加载运行配置');
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
    expect(screen.getByText('不支持的配置版本：2.0')).toBeTruthy();
    expect(screen.getByText('cfg-retry-1')).toBeTruthy();
    expect(screen.queryByText(/已挂载/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '重试' }));
    await waitFor(() => expect(screen.getByText('已挂载 sandbox-web 2026.12.30-1')).toBeTruthy());
    expect(loader).toHaveBeenCalledTimes(2);
  });
});