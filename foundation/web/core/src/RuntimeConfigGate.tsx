import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from 'react';
import { loadRuntimeConfig, makeRequestId, type LoadRuntimeConfigResult } from './loader';
import type { RuntimeConfig } from './runtime-config';

export interface RuntimeConfigContextValue {
  config: RuntimeConfig;
  digest: string;
  requestId: string;
}

const RuntimeConfigContext = createContext<RuntimeConfigContextValue | null>(null);

export function useRuntimeConfig(): RuntimeConfigContextValue {
  const value = useContext(RuntimeConfigContext);
  if (!value) throw new Error('RuntimeConfigGate 尚未就绪');
  return value;
}

export interface RuntimeConfigGateProps {
  children: React.ReactNode;
  loader?: () => Promise<LoadRuntimeConfigResult>;
}

type GateState =
  | { status: 'loading' }
  | { status: 'error'; code: string; message: string; requestId: string }
  | { status: 'ready'; value: RuntimeConfigContextValue };

const wrapperStyle: React.CSSProperties = {
  minHeight: '100vh',
  display: 'flex',
  alignItems: 'center',
  justifyContent: 'center',
  padding: 24,
  boxSizing: 'border-box',
  background: '#F5F7FB',
  color: '#141C30',
  fontFamily: "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', 'Microsoft YaHei', sans-serif",
};

const cardStyle: React.CSSProperties = {
  width: '100%',
  maxWidth: 480,
  background: '#FFFFFF',
  border: '1px solid #E9EBF0',
  borderRadius: 12,
  padding: 24,
  boxSizing: 'border-box',
};

/**
 * Validates the external runtime configuration before app pages or auth mount.
 * Failures render only a retryable error with a request id.
 */
export function RuntimeConfigGate({ children, loader }: RuntimeConfigGateProps) {
  const [state, setState] = useState<GateState>({ status: 'loading' });
  const ticket = useRef(0);

  const load = useCallback(() => {
    const current = ticket.current + 1;
    ticket.current = current;
    setState({ status: 'loading' });
    const runner = loader ?? (() => loadRuntimeConfig());
    runner()
      .then((result) => {
        if (current !== ticket.current) return;
        if (result.ok) {
          setState({
            status: 'ready',
            value: { config: result.config, digest: result.digest, requestId: result.requestId },
          });
        } else {
          setState({ status: 'error', code: result.code, message: result.message, requestId: result.requestId });
        }
      })
      .catch(() => {
        if (current !== ticket.current) return;
        setState({
          status: 'error',
          code: 'CONFIG_UNAVAILABLE',
          message: '无法加载运行配置，请稍后重试',
          requestId: makeRequestId(),
        });
      });
  }, [loader]);

  useEffect(() => {
    load();
    return () => {
      ticket.current += 1;
    };
  }, [load]);

  if (state.status === 'loading') {
    return (
      <div style={wrapperStyle}>
        <div style={cardStyle} role="status" aria-live="polite">
          <h1 style={{ fontSize: 18, margin: '0 0 12px' }}>HH Framework</h1>
          <p style={{ margin: 0, color: '#475168' }}>正在加载运行配置…</p>
        </div>
      </div>
    );
  }

  if (state.status === 'error') {
    return (
      <div style={wrapperStyle}>
        <div style={cardStyle} role="alert">
          <h1 style={{ fontSize: 18, margin: '0 0 12px' }}>运行配置不可用</h1>
          <p style={{ margin: '0 0 8px', color: '#475168' }}>{state.message}</p>
          <p style={{ margin: '0 0 4px', fontSize: 13, color: '#596277' }}>
            请求编号：<code>{state.requestId}</code>
          </p>
          <p style={{ margin: '0 0 16px', fontSize: 13, color: '#596277' }}>
            错误码：<code>{state.code}</code>
          </p>
          <button
            type="button"
            onClick={load}
            style={{
              height: 36,
              padding: '0 16px',
              border: 'none',
              borderRadius: 8,
              background: '#245BE7',
              color: '#FFFFFF',
              cursor: 'pointer',
            }}
          >
            重试
          </button>
        </div>
      </div>
    );
  }

  return <RuntimeConfigContext.Provider value={state.value}>{children}</RuntimeConfigContext.Provider>;
}