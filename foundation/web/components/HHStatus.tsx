import React from 'react';
import { Button } from 'antd';
import { normalizeError } from './formModel';
import './components.css';

export type HHStatusPhase = 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';

export interface HHStatusProps {
  phase: HHStatusPhase;
  requestId?: string;
  onRetry?: () => void;
  emptyText?: string;
  errorText?: string;
  children?: React.ReactNode;
}

/**
 * 统一状态区（CMP-003）：无权时丢弃正文不显示原数据，错误展示请求号并可重试；
 * 图标 16、正文 14、间距 8，全部继承 ConfigProvider 主题变量。
 */
export default function HHStatus({
  phase,
  requestId,
  onRetry,
  emptyText = '暂无数据',
  errorText = '请求失败，请重试',
  children,
}: HHStatusProps) {
  if (phase === 'ready') return <>{children}</>;
  if (phase === 'loading') {
    return (
      <div className="hh-status" role="status" aria-live="polite">
        <span className="hh-status-icon" aria-hidden="true">…</span>
        <span className="hh-status-text">加载中…</span>
      </div>
    );
  }
  if (phase === 'unauthorized') {
    return (
      <div className="hh-status hh-status-unauthorized" role="alert">
        <span className="hh-status-icon" aria-hidden="true">!</span>
        <div className="hh-status-body">
          <span className="hh-status-text">无权访问，已隐藏正文内容。</span>
          {requestId ? <span className="hh-status-request">请求编号：{requestId}</span> : null}
        </div>
      </div>
    );
  }
  if (phase === 'empty') {
    return (
      <div className="hh-status hh-status-empty" role="status">
        <span className="hh-status-icon" aria-hidden="true">○</span>
        <div className="hh-status-body">
          <span className="hh-status-text">{normalizeError(emptyText) || '暂无数据'}</span>
          {onRetry ? (
            <Button className="hh-btn" onClick={onRetry}>
              返回或重试
            </Button>
          ) : null}
        </div>
      </div>
    );
  }
  return (
    <div className="hh-status hh-status-error" role="alert">
      <span className="hh-status-icon" aria-hidden="true">×</span>
      <div className="hh-status-body">
        <span className="hh-status-text">{normalizeError(errorText) || '请求失败，请重试'}</span>
        {requestId ? <span className="hh-status-request">请求编号：{requestId}</span> : null}
        {onRetry ? (
          <Button className="hh-btn" onClick={onRetry}>
            重新读取
          </Button>
        ) : null}
      </div>
    </div>
  );
}
