import React from 'react';
import { App as AntdApp, ConfigProvider } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { RuntimeConfigGate, type RuntimeConfig } from '@hh/web-core';
import Home from '@/pages/Home';

const config: RuntimeConfig = {
  schemaVersion: '1.0',
  appId: 'sandbox-web',
  configVersion: '2026.12.30-1',
  apiBase: '/',
  loginPath: '/login',
  featureFlags: { baseRuntime: true, probeRefresh: true },
};

function response(status: number, body: unknown, headers: Record<string, string> = {}) {
  const text = body === undefined ? '' : JSON.stringify(body);
  return {
    status,
    ok: status >= 200 && status < 300,
    headers: { get: (name: string) => headers[name] ?? headers[name.toLowerCase()] ?? null },
    text: async () => text,
  } as unknown as Response;
}

const versionBody = { version: '0.1.0', digest: 'b'.repeat(64), request_id: 'req-ver' };
const readyBody = { status: 'READY', request_id: 'req-ready' };
const liveBody = { status: 'UP', request_id: 'req-live' };

function probeFetch(mode: 'ready' | 'not-ready' = 'ready', calls: Array<RequestInfo | URL> = []) {
  return vi.fn(async (input: RequestInfo | URL) => {
    calls.push(input);
    const url = String(input);
    if (url === '/v1/version') return response(200, versionBody, { 'X-Request-Id': 'req-ver' });
    if (url === '/v1/health/ready') {
      if (mode === 'not-ready') {
        return response(503, { code: 'UNAVAILABLE', request_id: 'req-ready', message: 'UNAVAILABLE', retryable: true }, { 'X-Request-Id': 'req-ready' });
      }
      return response(200, readyBody, { 'X-Request-Id': 'req-ready' });
    }
    if (url === '/v1/health/live') return response(200, liveBody, { 'X-Request-Id': 'req-live' });
    return response(404, { code: 'NOT_VISIBLE', request_id: 'req-404' });
  });
}

function renderHome(fetchImpl: typeof fetch) {
  return render(
    <RuntimeConfigGate loader={async () => ({ ok: true, config, digest: 'c'.repeat(64), requestId: 'cfg-1' })}>
      <ConfigProvider locale={zhCN}>
        <AntdApp>
          <Home fetchImpl={fetchImpl} />
        </AntdApp>
      </ConfigProvider>
    </RuntimeConfigGate>,
  );
}

describe('PAGE-001 基础运行页', () => {
  it('加载后显示版本、摘要与就绪状态，全部请求为同源 GET', async () => {
    const calls: Array<RequestInfo | URL> = [];
    renderHome(probeFetch('ready', calls) as unknown as typeof fetch);
    await waitFor(() => expect(screen.getByText('基础运行页')).toBeTruthy());
    await waitFor(() => expect(screen.getByText('0.1.0')).toBeTruthy());
    expect(screen.getByText('b'.repeat(64))).toBeTruthy();
    expect(screen.getByText('READY')).toBeTruthy();
    expect(screen.getByText('UP')).toBeTruthy();
    expect(screen.getByText('req-ver')).toBeTruthy();
    expect(calls).toEqual(['/v1/version', '/v1/health/ready', '/v1/health/live']);
    expect((screen.getByRole('button', { name: /刷\s*新/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it('未就绪时显示提示并禁用继续演示操作', async () => {
    renderHome(probeFetch('not-ready') as unknown as typeof fetch);
    await waitFor(() => expect(screen.getByText('服务尚未就绪，已禁止继续演示')).toBeTruthy());
    expect(screen.getByText('UNAVAILABLE')).toBeTruthy();
    expect((screen.getByRole('button', { name: '提交检查备注' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('无权时清空正文并给出返回授权入口', async () => {
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) => {
      if (String(input) === '/v1/version') {
        return response(403, { code: 'DENIED', request_id: 'req-denied' }, { 'X-Request-Id': 'req-denied' });
      }
      return response(200, readyBody);
    });
    renderHome(fetchImpl as unknown as typeof fetch);
    await waitFor(() => expect(screen.getByText('无权访问基础运行页')).toBeTruthy());
    expect(screen.getByText('req-denied')).toBeTruthy();
    expect(screen.queryByText('b'.repeat(64))).toBeNull();
    expect(screen.queryByText('0.1.0')).toBeNull();
    expect(screen.getByText('返回授权入口').getAttribute('href')).toBe('/login');
  });

  it('读取失败显示请求号和重新读取，重试成功后恢复数据', async () => {
    let attempt = 0;
    const fetchImpl = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (attempt === 0) throw new Error('offline');
      if (url === '/v1/version') return response(200, versionBody, { 'X-Request-Id': 'req-ver' });
      if (url === '/v1/health/ready') return response(200, readyBody, { 'X-Request-Id': 'req-ready' });
      return response(200, liveBody, { 'X-Request-Id': 'req-live' });
    });
    renderHome(fetchImpl as unknown as typeof fetch);
    await waitFor(() => expect(screen.getByText('读取失败：无法连接服务')).toBeTruthy());
    expect(screen.getByText(/请求编号/)).toBeTruthy();
    attempt = 1;
    fireEvent.click(screen.getByRole('button', { name: '重新读取' }));
    await waitFor(() => expect(screen.getByText('0.1.0')).toBeTruthy());
  });

  it('空记录提示暂无基础运行页数据', async () => {
    const fetchImpl = vi.fn(async () => response(204, undefined));
    renderHome(fetchImpl as unknown as typeof fetch);
    await waitFor(() => expect(screen.getByText('暂无基础运行页数据')).toBeTruthy());
    expect(screen.getByText('重新读取')).toBeTruthy();
  });

  it('卸载时中止未完成请求', async () => {
    let captured: AbortSignal | undefined;
    const fetchImpl = vi.fn((_: RequestInfo | URL, init?: RequestInit) => {
      captured = init?.signal ?? undefined;
      return new Promise<Response>(() => undefined);
    });
    const view = renderHome(fetchImpl as unknown as typeof fetch);
    await waitFor(() => expect(captured).toBeTruthy());
    view.unmount();
    expect(captured?.aborted).toBe(true);
  });

  it('验证 ProForm 中文校验、确认弹窗与成功消息，刷新不增加写请求', async () => {
    const calls: Array<{ url: string; method: string }> = [];
    const base = probeFetch('ready');
    const fetchImpl = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      calls.push({ url: String(input), method: init?.method ?? 'GET' });
      return base(input);
    });
    renderHome(fetchImpl as unknown as typeof fetch);
    await waitFor(() => expect(screen.getByText('0.1.0')).toBeTruthy());

    fireEvent.click(screen.getByRole('button', { name: '提交检查备注' }));
    await waitFor(() => expect(screen.getByText('请输入检查备注')).toBeTruthy());

    const input = screen.getByLabelText('检查备注');
    fireEvent.change(input, { target: { value: '备注'.repeat(21) } });
    fireEvent.click(screen.getByRole('button', { name: '提交检查备注' }));
    await waitFor(() => expect(screen.getByText('检查备注不能超过40个字符')).toBeTruthy());

    fireEvent.change(input, { target: { value: '巡检完成' } });
    fireEvent.click(screen.getByRole('button', { name: '提交检查备注' }));
    await waitFor(() => expect(screen.getAllByText('确认提交检查备注？').length).toBeGreaterThan(0));
    expect(screen.getAllByText(/巡检完成/).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole('button', { name: /确\s*认/ }));
    await waitFor(() => expect(screen.getByText('已提交检查备注')).toBeTruthy());

    const writes = calls.filter((call) => call.method !== 'GET');
    expect(writes).toEqual([]);
    const before = calls.length;
    fireEvent.click(screen.getByRole('button', { name: /刷\s*新/ }));
    await waitFor(() => expect(calls.length).toBeGreaterThan(before));
    expect(calls.slice(before).every((call) => call.method === 'GET')).toBe(true);
  });
});