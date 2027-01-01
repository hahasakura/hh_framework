/**
 * S02 分层参数与功能开关管理页（PAGE-014 /data/settings）：
 * 展示实际生效值与来源层级，支持按层级预览差异、应用变更、删除覆盖与版本回退。
 * 页面只负责交互与草稿，所有权限、类型、优先级和历史规则由 SettingHistory 领域层裁决。
 */
import React, { useMemo, useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHForm from '../../../foundation/web/components/HHForm';
import HHStatus from '../../../foundation/web/components/HHStatus';
import type { FieldDef, Values } from '../../../foundation/web/components/formModel';

export type SettingLayer = 'DEFAULT' | 'TENANT' | 'APP';
export type SettingValueType = 'STRING' | 'BOOL' | 'INT';

export interface SettingHistoryItemView {
  revision: number;
  layer: SettingLayer;
  type: SettingValueType;
  value: string | null;
  removed: boolean;
  action: string;
}

export interface SettingView {
  key: string;
  value: string;
  type: SettingValueType;
  source: SettingLayer;
  version: number;
  history: readonly SettingHistoryItemView[];
}

export interface SettingChangePreview {
  key: string;
  previous: string | null;
  next: string | null;
  source: SettingLayer | null;
  version: number;
}

export interface SettingHistoryPageProps {
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  errorText?: string;
  tenantId?: string;
  appId?: string;
  settings?: readonly SettingView[];
  preview?: SettingChangePreview | null;
  onRetry?: () => void;
  onPreview?: (values: Values, expectedVersion: number) => void | Promise<void>;
  onApply?: (values: Values, expectedVersion: number) => void | Promise<void>;
  onRemoveOverride?: (key: string, layer: SettingLayer, expectedVersion: number) => void | Promise<void>;
  onRestore?: (key: string, revision: number, expectedVersion: number) => void | Promise<void>;
}

const fields: FieldDef[] = [
  { name: 'key', label: '参数键', type: 'text', required: true, maxLength: 120 },
  {
    name: 'layer',
    label: '变更层级',
    type: 'select',
    required: true,
    options: [
      { label: '默认值 DEFAULT', value: 'DEFAULT' },
      { label: '租户覆盖 TENANT', value: 'TENANT' },
      { label: '产品覆盖 APP', value: 'APP' },
    ],
  },
  {
    name: 'type',
    label: '值类型',
    type: 'select',
    required: true,
    options: [
      { label: '字符串 STRING', value: 'STRING' },
      { label: '布尔 BOOL', value: 'BOOL' },
      { label: '整数 INT', value: 'INT' },
    ],
  },
  { name: 'value', label: '参数值', type: 'text', required: true, maxLength: 500 },
];

const layerText: Record<SettingLayer, string> = {
  DEFAULT: '默认值',
  TENANT: '租户覆盖',
  APP: '产品覆盖',
};

/** 过滤非敏感筛选文本，仅按参数键搜索；不把管理凭据写入 URL 或持久存储。 */
export default function SettingHistoryPage({
  phase = 'ready',
  requestId,
  errorText,
  tenantId = '',
  appId = '',
  settings = [],
  preview = null,
  onRetry,
  onPreview,
  onApply,
  onRemoveOverride,
  onRestore,
}: SettingHistoryPageProps) {
  const [query, setQuery] = useState('');
  const [activeKey, setActiveKey] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const visible = useMemo(() => {
    const text = query.trim().toLowerCase();
    return settings.filter((item) => !text || item.key.toLowerCase().includes(text));
  }, [settings, query]);
  const active = settings.find((item) => item.key === activeKey) ?? null;

  if (phase !== 'ready') {
    return (
      <main className="hh-settings" aria-label="参数与开关">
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

  const parseValues = (values: Values, version: number) => {
    const layer = values.layer as SettingLayer;
    const type = values.type as SettingValueType;
    const key = String(values.key ?? '').trim();
    const value = String(values.value ?? '').trim();
    if (!key) throw new Error('参数键不能为空');
    if (!value) throw new Error('参数值不能为空');
    if (type === 'BOOL' && value.toLowerCase() !== 'true' && value.toLowerCase() !== 'false') {
      throw new Error('布尔参数只接受 true 或 false');
    }
    if (type === 'INT' && !/^-?\d+$/.test(value)) throw new Error('整数参数格式非法');
    return { key, layer, type, value, version };
  };

  return (
    <main className="hh-settings" aria-label="参数与开关">
      <header>
        <h1>参数与开关</h1>
        <p>
          租户：{tenantId || '当前租户'}；产品：{appId || '当前产品'}；优先级：产品覆盖 &gt; 租户覆盖 &gt; 默认值
        </p>
        <label>
          搜索参数键
          <input aria-label="搜索参数" value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
      </header>

      {settings.length === 0 ? <HHStatus phase="empty" emptyText="暂无参数与开关" /> : null}

      <section aria-label="参数列表">
        {visible.map((item) => (
          <article key={item.key}>
            <h2>{item.key}</h2>
            <p>
              实际值：<strong>{item.value}</strong>；来源：<Tag>{layerText[item.source]}</Tag>；类型：{item.type}；发布版本：{item.version}
            </p>
            <Space wrap>
              <Button onClick={() => setActiveKey(activeKey === item.key ? '' : item.key)}>
                {activeKey === item.key ? '收起详情' : '查看来源与历史'}
              </Button>
              {item.source !== 'DEFAULT' ? (
                <Button
                  danger
                  disabled={submitting}
                  onClick={() => void run(() => onRemoveOverride?.(item.key, item.source, item.version))}
                >
                  删除覆盖
                </Button>
              ) : null}
            </Space>
            {activeKey === item.key ? (
              <div>
                {item.source !== 'DEFAULT' ? (
                  <p>当前生效来源为{layerText[item.source]}；删除该层覆盖后将回退到较低优先级层级。</p>
                ) : (
                  <p>当前生效来源为默认值，未设置租户或产品覆盖。</p>
                )}
                <Button
                  disabled={submitting || item.version <= 1}
                  onClick={() => void run(() => onRestore?.(item.key, item.version - 1, item.version))}
                >
                  回退到上一版本
                </Button>
                <ul aria-label={`${item.key} 历史`}>
                  {item.history.map((entry) => (
                    <li key={`${entry.revision}-${entry.layer}-${entry.action}`}>
                      版本 {entry.revision} · {layerText[entry.layer]} · {entry.action}：
                      {entry.removed ? '已删除覆盖' : entry.value}
                      {entry.action !== 'REMOVE' ? (
                        <Button
                          size="small"
                          disabled={submitting}
                          onClick={() => void run(() => onRestore?.(item.key, entry.revision, item.version))}
                        >
                          恢复到此版本
                        </Button>
                      ) : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
          </article>
        ))}
      </section>

      {preview ? (
        <section aria-label="变更预览">
          <h2>变更预览</h2>
          <p>
            参数：{preview.key}；当前版本：{preview.version}；预期差异：{preview.previous ?? '（未设置）'} → {preview.next ?? '（未设置）'}
            {preview.source ? `；生效来源：${layerText[preview.source]}` : ''}
          </p>
        </section>
      ) : null}

      <section aria-label="变更参数">
        <h2>预览或应用变更</h2>
        <HHForm
          fields={fields}
          initial={{ layer: 'TENANT', type: 'STRING' }}
          onSubmit={(values) => {
            const version = active?.version ?? settings[0]?.version ?? 0;
            return run(() => onApply?.(parseValues(values, version), version));
          }}
          onCancel={() => undefined}
          submitText="应用变更"
        />
        <Button
          disabled={submitting}
          onClick={() => {
            const first = active ?? settings[0];
            if (!first) return;
            const draft = { key: first.key, layer: first.source, type: first.type, value: first.value };
            void run(() => onPreview?.(parseValues(draft, first.version), first.version));
          }}
        >
          预览当前差异
        </Button>
      </section>
    </main>
  );
}
