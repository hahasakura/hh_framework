/**
 * M03 实时通知外壳组件（CMP-001/003/006/007/013）：
 * 展示通知角标、SSE 重连状态和持久序号游标；断线重连按游标补读，重复序号不重复计数；
 * 实时功能关闭或断流时可手动刷新收件箱，普通 HTTP 刷新不受 SSE 会话撤销影响。
 */
import React, { useRef, useState } from 'react';
import { Badge, Button, Space, Tag } from 'antd';

export interface HHNoticeEvent {
  seq: number;
  summary: string;
  read?: boolean;
}

export interface HHNoticeProps {
  unread?: number;
  events?: readonly HHNoticeEvent[];
  cursor?: number;
  liveEnabled?: boolean;
  connection?: 'connected' | 'reconnecting' | 'offline' | 'disabled';
  onRefresh?: () => void | Promise<void>;
  onReconnect?: (after: number) => void | Promise<void>;
  onMarkRead?: (seq: number) => void | Promise<void>;
}

/** 将异步操作异常收敛为用户可读文案，避免未捕获拒绝冒泡到全局。 */
function formatActionError(failure: unknown): string {
  if (failure instanceof Error && failure.message.trim()) return failure.message.trim().slice(0, 200);
  if (typeof failure === 'string' && failure.trim()) return failure.trim().slice(0, 200);
  if (failure && typeof failure === 'object' && 'message' in failure) {
    const message = (failure as { message?: unknown }).message;
    if (typeof message === 'string' && message.trim()) return message.trim().slice(0, 200);
  }
  return '操作失败，请重试';
}

/** 组件仅持有提交中状态，不将令牌等敏感信息写入 URL 或本地存储。 */
export default function HHNotice({
  unread = 0,
  events = [],
  cursor = 0,
  liveEnabled = true,
  connection = 'connected',
  onRefresh,
  onReconnect,
  onMarkRead,
}: HHNoticeProps) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const busyRef = useRef(false);
  const run = async (task: () => void | Promise<void>) => {
    if (busyRef.current) return;
    // 同步忙碌锁防止同一帧内重复点击触发多次请求
    busyRef.current = true;
    setBusy(true);
    setError('');
    try {
      await task();
    } catch (failure) {
      setError(formatActionError(failure));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };
  const statusText: Record<string, string> = {
    connected: '实时连接中',
    reconnecting: '断线重连中',
    offline: '实时连接已断开',
    disabled: '实时功能已关闭',
  };

  return (
    <section className="hh-notice" aria-label="实时通知">
      <header>
        <Badge count={unread} showZero aria-label={`未读通知 ${unread}`}>
          <Button type="text" aria-label="通知入口">通知</Button>
        </Badge>
        <Tag>{statusText[connection] ?? connection}</Tag>
        <Tag>游标 {cursor}</Tag>
        {!liveEnabled ? <Tag color="orange">实时已关闭</Tag> : null}
      </header>

      <p>
        断线重连后按持久序号游标补读；重复序号不会重复计数；关闭实时功能后可手动刷新收件箱。
      </p>

      <Space wrap>
        <Button disabled={busy} onClick={() => void run(() => onRefresh?.())}>
          手动刷新收件箱
        </Button>
        <Button
          disabled={busy || !liveEnabled || !onReconnect}
          onClick={() => void run(() => onReconnect?.(cursor))}
        >
          按游标重连
        </Button>
      </Space>

      {error ? (
        <p className="hh-notice-error" role="alert">
          {error}
        </p>
      ) : null}

      {events.length === 0 ? (
        <p role="status">暂无通知，断线期间消息将在重连后完整补读。</p>
      ) : (
        <ul aria-label="通知消息列表">
          {events.map((event) => (
            <li key={event.seq}>
              <span>序号 {event.seq}</span>
              <p>{event.summary}</p>
              {event.read ? (
                <Tag>已读</Tag>
              ) : (
                <Button
                  size="small"
                  disabled={busy}
                  onClick={() => void run(() => onMarkRead?.(event.seq))}
                >
                  标为已读
                </Button>
              )}
            </li>
          ))}
        </ul>
      )}
      {connection === 'offline' || connection === 'disabled' ? (
        <p>实时不可用时仍可使用手动刷新收件箱。</p>
      ) : null}
    </section>
  );
}
