/**
 * M02 消息模板与站内信页面（PAGE-019 /messages/templates 与 PAGE-020 /messages/inbox）：
 * 模板后台保存新版本并校验变量；个人收件箱展示未读计数、分页消息与标已读，
 * 断线后按游标补读。页面只提交命令并防连点，变量、接收人与已读规则由 InboxMessage 聚合裁决。
 */
import React, { useMemo, useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHForm from '../../../foundation/web/components/HHForm';
import HHStatus from '../../../foundation/web/components/HHStatus';
import type { FieldDef, Values } from '../../../foundation/web/components/formModel';

export interface TemplateView {
  id: string;
  code: string;
  revision: number;
  variables: readonly string[];
  body: string;
}

export interface InboxMessageView {
  messageId: string;
  cursor: number;
  templateId: string;
  templateVersion: number;
  summary: string;
  eventId: string;
  createdAt: string;
  read: boolean;
}

export interface InboxMessagePageProps {
  view?: 'templates' | 'inbox';
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  errorText?: string;
  tenantId?: string;
  templates?: readonly TemplateView[];
  messages?: readonly InboxMessageView[];
  unread?: number;
  cursor?: number;
  onRetry?: () => void;
  onSaveTemplate?: (values: Values, expectedVersion: number) => void | Promise<void>;
  onMarkRead?: (messageId: string) => void | Promise<void>;
  onLoadMore?: (cursor: number) => void | Promise<void>;
}

const fields: FieldDef[] = [
  { name: 'id', label: '模板编号', type: 'text', required: true, maxLength: 80 },
  { name: 'code', label: '模板编码', type: 'text', required: true, maxLength: 80 },
  { name: 'variables', label: '声明变量（逗号分隔）', type: 'text', required: false, maxLength: 300 },
  { name: 'body', label: '模板正文', type: 'text', required: true, maxLength: 2000 },
];

/** 页面只持有当前视图与本地表单草稿，不将令牌或敏感信息写入 URL。 */
export default function InboxMessagePage({
  view = 'inbox',
  phase = 'ready',
  requestId,
  errorText,
  tenantId = '',
  templates = [],
  messages = [],
  unread = 0,
  cursor = 0,
  onRetry,
  onSaveTemplate,
  onMarkRead,
  onLoadMore,
}: InboxMessagePageProps) {
  const [query, setQuery] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const visibleTemplates = useMemo(() => {
    const text = query.trim().toLowerCase();
    return templates.filter((item) =>
      !text || item.code.toLowerCase().includes(text) || item.id.toLowerCase().includes(text));
  }, [templates, query]);

  if (phase !== 'ready') {
    return (
      <main className="hh-messages" aria-label={view === 'templates' ? '站内模板' : '我的站内信'}>
        <HHStatus phase={phase} requestId={requestId} errorText={errorText} onRetry={onRetry} />
      </main>
    );
  }

  const run = async (task: () => void | Promise<void>) => {
    if (submitting) return;
    setSubmitting(true);
    try {
      await task();
    } finally {
      setSubmitting(false);
    }
  };

  const handleSave = (values: Values) => {
    const id = String(values.id ?? '').trim();
    const code = String(values.code ?? '').trim();
    const body = String(values.body ?? '').trim();
    const variables = String(values.variables ?? '')
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean);
    if (!id || !code || !body) throw new Error('模板编号、编码与正文不能为空');
    const placeholders = Array.from(body.matchAll(/\{([A-Za-z_][A-Za-z0-9_]*)\}/g)).map((match) => match[1]);
    const undeclared = placeholders.find((name) => !variables.includes(name));
    if (undeclared) throw new Error(`正文占位符未声明：${undeclared}`);
    const current = templates.find((item) => item.id === id);
    const expectedVersion = current?.revision ?? 0;
    return run(() => onSaveTemplate?.({ ...values, id, code, body, variables }, expectedVersion));
  };

  if (view === 'templates') {
    return (
      <main className="hh-messages" aria-label="站内模板">
        <header>
          <h1>站内模板</h1>
          <p>租户：{tenantId || '当前租户'}；保存时生成新版本，未声明变量阻止发布。</p>
          <label>
            搜索模板
            <input aria-label="搜索模板" value={query} onChange={(event) => setQuery(event.target.value)} />
          </label>
        </header>
        {templates.length === 0 ? <HHStatus phase="empty" emptyText="暂无消息模板" /> : null}
        <section aria-label="模板列表">
          {visibleTemplates.map((item) => (
            <article key={item.id}>
              <h2>{item.code}</h2>
              <p>
                编号：{item.id}；<Tag>版本 {item.revision}</Tag>；声明变量：{item.variables.length ? item.variables.join('、') : '无'}
              </p>
              <p>正文：{item.body}</p>
            </article>
          ))}
        </section>
        <section aria-label="保存模板新版本">
          <h2>保存模板新版本</h2>
          <HHForm
            fields={fields}
            initial={{ variables: 'name' }}
            onSubmit={handleSave}
            onCancel={() => undefined}
            submitText="保存新版本"
          />
        </section>
      </main>
    );
  }

  return (
    <main className="hh-messages" aria-label="我的站内信">
      <header>
        <h1>我的站内信</h1>
        <p>租户：{tenantId || '当前租户'}；未读：{unread}；当前游标：{cursor}</p>
      </header>
      {messages.length === 0 ? <HHStatus phase="empty" emptyText="暂无站内信" /> : null}
      <section aria-label="站内信列表">
        {messages.map((message) => (
          <article key={message.messageId}>
            <h2>{message.summary}</h2>
            <p>
              模板：{message.templateId} · 版本 {message.templateVersion}；事件：{message.eventId}；时间：{message.createdAt}；
              状态：<Tag>{message.read ? '已读' : '未读'}</Tag>
            </p>
            <Space wrap>
              <Button
                disabled={submitting || message.read}
                onClick={() => void run(() => onMarkRead?.(message.messageId))}
              >
                标为已读
              </Button>
            </Space>
          </article>
        ))}
      </section>
      <Button
        disabled={submitting}
        onClick={() => void run(() => onLoadMore?.(cursor))}
      >
        加载更多（按游标补读）
      </Button>
      <p>断线后按游标补读；实时连接关闭时可手动刷新收件箱。</p>
    </main>
  );
}
