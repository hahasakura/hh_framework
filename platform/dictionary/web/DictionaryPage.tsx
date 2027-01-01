/**
 * S01 数据字典管理页：按租户与产品隔离，编辑排序/启停并展示历史标签。
 * 旧记录仍按历史版本解析标签，停用条目从新选择项中消失。
 */
import React, { useMemo, useState } from 'react';
import { Button } from 'antd';
import HHForm from '../../../foundation/web/components/HHForm';
import HHStatus from '../../../foundation/web/components/HHStatus';
import type { FieldDef, Values } from '../../../foundation/web/components/formModel';

export interface DictionaryItemView {
  appId: string;
  kind: string;
  code: string;
  label: string;
  ordinal: number;
  enabled: boolean;
  revision: number;
}

export interface DictionaryHistoryView {
  revision: number;
  label: string;
  ordinal: number;
  enabled: boolean;
}

export interface DictionaryPageProps {
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  errorText?: string;
  tenantId?: string;
  appId?: string;
  kind?: string;
  items?: readonly DictionaryItemView[];
  history?: Readonly<Record<string, readonly DictionaryHistoryView[]>>;
  revision?: number;
  onRetry?: () => void;
  onSave?: (values: Values, expectedVersion: number) => void | Promise<void>;
}

const fields: FieldDef[] = [
  { name: 'code', label: '条目编码', type: 'text', required: true, maxLength: 60 },
  { name: 'label', label: '显示标签', type: 'text', required: true, maxLength: 120 },
  { name: 'ordinal', label: '排序号', type: 'text', required: true, maxLength: 6 },
  {
    name: 'enabled',
    label: '是否启用',
    type: 'select',
    required: true,
    options: [
      { label: '启用', value: 'true' },
      { label: '停用', value: 'false' },
    ],
  },
];

/** 管理界面只提交字典命令，不自行实现聚合规则；历史版本展开可查旧标签。 */
export default function DictionaryPage({
  phase = 'ready',
  requestId,
  errorText,
  tenantId = '',
  appId = '',
  kind = 'status',
  items = [],
  history = {},
  revision = 0,
  onRetry,
  onSave,
}: DictionaryPageProps) {
  const [query, setQuery] = useState('');
  const [expandedCode, setExpandedCode] = useState('');
  const visible = useMemo(() => {
    const text = query.trim().toLowerCase();
    return items.filter((item) =>
      !text || item.code.toLowerCase().includes(text) || item.label.toLowerCase().includes(text),
    );
  }, [items, query]);

  if (phase !== 'ready') {
    return (
      <main className="hh-dictionary" aria-label="数据字典">
        <HHStatus phase={phase} requestId={requestId} errorText={errorText} onRetry={onRetry} />
      </main>
    );
  }

  const handleSave = async (values: Values) => {
    const ordinal = Number(values.ordinal);
    if (!Number.isInteger(ordinal) || ordinal < 0) throw new Error('排序号必须为非负整数');
    await onSave?.({ ...values, ordinal, enabled: values.enabled === 'true' }, revision);
  };

  return (
    <main className="hh-dictionary" aria-label="数据字典">
      <header>
        <h1>数据字典</h1>
        <p>
          租户：{tenantId || '当前租户'}；产品：{appId || '当前产品'}；类型：{kind}；版本：{revision}
        </p>
        <label>
          搜索编码或标签
          <input aria-label="搜索字典" value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
      </header>

      {items.length === 0 ? <HHStatus phase="empty" emptyText="暂无字典条目" /> : null}

      <section aria-label="字典条目">
        {visible.map((item) => (
          <article key={item.code}>
            <h2>{item.label}</h2>
            <p>
              编码：{item.code}；排序：{item.ordinal}；状态：{item.enabled ? '启用' : '停用'}；修订：{item.revision}
            </p>
            <Button onClick={() => setExpandedCode(expandedCode === item.code ? '' : item.code)}>
              {expandedCode === item.code ? '收起历史' : '查看历史标签'}
            </Button>
            {expandedCode === item.code ? (
              <ul aria-label={`${item.code} 历史标签`}>
                {(history[item.code] ?? []).map((entry) => (
                  <li key={entry.revision}>
                    版本 {entry.revision}：{entry.label}（排序 {entry.ordinal}，{entry.enabled ? '启用' : '停用'}）
                  </li>
                ))}
              </ul>
            ) : null}
          </article>
        ))}
      </section>

      <section aria-label="保存字典条目">
        <h2>新增或修订条目</h2>
        <HHForm
          fields={fields}
          initial={{ enabled: 'true' }}
          onSubmit={handleSave}
          onCancel={() => undefined}
          submitText="保存字典"
        />
      </section>
    </main>
  );
}
