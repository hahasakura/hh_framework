import React from 'react';
import { Button } from 'antd';
import HHStatus from '../components/HHStatus';
import { PAGE_EXPIRED_MESSAGE, type GuardPhase } from './model';

export interface HHPageGuardProps {
  phase: GuardPhase;
  requestId?: string;
  onRetry?: () => void;
  /** 过期状态下的刷新动作；缺省复用 onRetry。 */
  onRefresh?: () => void;
  emptyText?: string;
  errorText?: string;
  children?: React.ReactNode;
}

/**
 * 页面授权守卫（CMP-003 组合）：只按服务端授权结果渲染正文，
 * 无权时不挂载子节点，过期时明确提示刷新，绝不自动换租户重提或循环跳转。
 */
export default function HHPageGuard({
  phase,
  requestId,
  onRetry,
  onRefresh,
  emptyText,
  errorText,
  children,
}: HHPageGuardProps) {
  if (phase === 'ok') return <>{children}</>;
  if (phase === 'loading') return <HHStatus phase="loading" />;
  if (phase === 'empty') return <HHStatus phase="empty" emptyText={emptyText} onRetry={onRetry} />;
  if (phase === 'denied') return <HHStatus phase="unauthorized" requestId={requestId} />;
  if (phase === 'expired') {
    return (
      <div className="hh-status hh-status-unauthorized" role="alert" data-guard="expired">
        <span className="hh-status-icon" aria-hidden="true">!</span>
        <div className="hh-status-body">
          <span className="hh-status-text">{PAGE_EXPIRED_MESSAGE}</span>
          {requestId ? <span className="hh-status-request">请求编号：{requestId}</span> : null}
          {onRefresh || onRetry ? (
            <Button className="hh-btn" onClick={onRefresh ?? onRetry}>
              刷新页面
            </Button>
          ) : null}
        </div>
      </div>
    );
  }
  return <HHStatus phase="error" requestId={requestId} onRetry={onRetry} errorText={errorText} />;
}
