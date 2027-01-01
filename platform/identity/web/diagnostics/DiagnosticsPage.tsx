/**
 * U08 授权诊断页（PAGE-011）：输入受管主体查询判定与来源。
 * 仅受权且同域返回来源，越域无详情；撤权后重新查询来源减少。
 */
import React, { useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHForm from '../../../../foundation/web/components/HHForm';
import HHStatus from '../../../../foundation/web/components/HHStatus';
import type { FieldDef, Values } from '../../../../foundation/web/components/formModel';
import {
  API_PATHS,
  diagnose,
  formatTimeWithZone,
  normalizeErrorText,
  type DiagnosticResult,
  type Grant,
  type MemberGroup,
  type ScopeRule,
} from '../roles/model';

export type DiagnosticsPhase = 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';

export interface DiagnosticsPageProps {
  phase?: DiagnosticsPhase;
  requestId?: string;
  errorText?: string;
  authorized?: boolean;
  actorTenantId?: string;
  targetTenantId?: string;
  memberId?: string;
  action?: string;
  objectRef?: string;
  grants?: readonly Grant[];
  groups?: readonly MemberGroup[];
  rules?: readonly ScopeRule[];
  revokedGrantIds?: readonly string[];
  revision?: number;
  now?: number;
  objectOwnerId?: string;
  onQuery?: (input: { memberId: string; action: string; objectRef: string }) => void | Promise<void>;
  onBack?: () => void;
}

const diagnosticFields: FieldDef[] = [
  { name: 'memberId', label: '成员', type: 'text', required: true, maxLength: 80 },
  { name: 'action', label: '动作', type: 'text', required: true, maxLength: 80 },
  { name: 'objectRef', label: '对象', type: 'text', required: true, maxLength: 80 },
];

export default function DiagnosticsPage(props: DiagnosticsPageProps) {
  const {
    phase = 'ready',
    requestId,
    errorText,
    authorized = true,
    actorTenantId = 'T1',
    targetTenantId = 'T1',
    memberId = '',
    action = '',
    objectRef = '',
    grants = [],
    groups = [],
    rules = [],
    revokedGrantIds = [],
    revision = 0,
    now = Date.parse('2027-01-01T00:00:00Z'),
    objectOwnerId,
    onQuery,
    onBack,
  } = props;
  const [query, setQuery] = useState({ memberId, action, objectRef });
  const [result, setResult] = useState<DiagnosticResult | null>(null);
  const [message, setMessage] = useState('');

  if (phase !== 'ready' || !authorized) {
    return (
      <main className="hh-diagnostics" aria-label="授权诊断">
        <h1>授权诊断</h1>
        <HHStatus
          phase={phase === 'ready' ? 'unauthorized' : phase}
          requestId={requestId}
          errorText={errorText}
          onRetry={onBack}
        />
      </main>
    );
  }

  const runQuery = (values: { memberId: string; action: string; objectRef: string }) => {
    const next = diagnose({
      authorized,
      actorTenantId,
      targetTenantId,
      memberId: values.memberId,
      action: values.action,
      objectRef: values.objectRef,
      grants,
      groups,
      rules,
      revokedGrantIds,
      revision,
      now,
      objectOwnerId,
    });
    setQuery(values);
    setResult(next);
    setMessage(next.detailHidden ? '越域无详情' : next.allowed ? '命中有效授予' : '未命中有效授予');
    onQuery?.(values);
  };

  const handleSubmit = (values: Values) => {
    const next = {
      memberId: String(values.memberId ?? '').trim(),
      action: String(values.action ?? '').trim(),
      objectRef: String(values.objectRef ?? '').trim(),
    };
    if (!next.memberId || !next.action || !next.objectRef) throw new Error('请填写成员、动作与对象');
    runQuery(next);
  };

  return (
    <main className="hh-diagnostics" aria-label="授权诊断">
      <header>
        <h1>授权诊断</h1>
        <Space>
          <Tag>入口：{API_PATHS.diagnostics}</Tag>
          <Tag>查询时间：{formatTimeWithZone(new Date(now).toISOString())}</Tag>
        </Space>
      </header>

      {message ? (
        <div role="status" aria-live="polite">
          {normalizeErrorText(message)}
        </div>
      ) : null}

      <HHForm
        fields={diagnosticFields}
        initial={query}
        submitText="查询判定"
        cancelText="返回"
        onSubmit={handleSubmit}
        onCancel={() => onBack?.()}
      />

      {!result ? (
        <HHStatus phase="empty" emptyText="暂无授权诊断数据" />
      ) : result.detailHidden ? (
        <section aria-label="诊断结果">
          <p>越域无详情，已隐藏来源与判定细节。</p>
        </section>
      ) : (
        <section aria-label="诊断结果">
          <dl>
            <dt>成员</dt>
            <dd>{query.memberId}</dd>
            <dt>动作</dt>
            <dd>{query.action}</dd>
            <dt>对象</dt>
            <dd>{query.objectRef}</dd>
            <dt>判定</dt>
            <dd>{result.allowed ? '允许' : '拒绝'}</dd>
            <dt>理由</dt>
            <dd>{result.reason}</dd>
            <dt>来源</dt>
            <dd>{result.sources.length > 0 ? result.sources.join('、') : '无'}</dd>
            <dt>版本</dt>
            <dd>{result.revision}</dd>
          </dl>
          <Space>
            <Tag>来源数量 {result.sources.length}</Tag>
            <Button onClick={() => runQuery(query)}>重新查询</Button>
          </Space>
        </section>
      )}
    </main>
  );
}
