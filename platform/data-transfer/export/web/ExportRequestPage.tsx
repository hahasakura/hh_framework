/**
 * S08 受控异步导出页（PAGE-017 /exchange/exports）：
 * 选择注册数据源与字段创建导出申请，展示执行结果、当前有效范围与审计摘要；
 * 范围收窄或字段策略变化时提示旧制品废止并重建，页面只提交受控命令，不拼接 SQL。
 */
import React, { useMemo, useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHForm from '../../../foundation/web/components/HHForm';
import HHStatus from '../../../foundation/web/components/HHStatus';
import type { FieldDef, Values } from '../../../foundation/web/components/formModel';

export interface ExportSourceView {
  source: string;
  fields: readonly string[];
  filters: readonly string[];
}

export interface ExportJobView {
  jobId: string;
  source: string;
  fields: readonly string[];
  filterRef: string;
  subjectId: string;
  status: 'CREATED' | 'COMPLETED' | 'STALE' | 'FAILED';
  refId?: string;
  rowCount?: number;
  policyVersion?: number;
  staleReason?: string;
}

export interface ExportAuditView {
  action: string;
  jobId: string;
  detail: string;
}

export interface ExportRequestPageProps {
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  errorText?: string;
  tenantId?: string;
  purpose?: string;
  sources?: readonly ExportSourceView[];
  jobs?: readonly ExportJobView[];
  audits?: readonly ExportAuditView[];
  onCreate?: (values: Values) => void | Promise<void>;
  onExecute?: (jobId: string) => void | Promise<void>;
  onRebuild?: (jobId: string) => void | Promise<void>;
  onDownload?: (jobId: string) => void | Promise<void>;
  onRetry?: () => void;
}

const fields: FieldDef[] = [
  { name: 'source', label: '注册数据源', type: 'select', required: true, options: [] },
  { name: 'fields', label: '导出字段（逗号分隔，仅白名单）', type: 'text', required: true, maxLength: 300 },
  { name: 'filterRef', label: '筛选引用', type: 'text', required: true, maxLength: 80 },
];

/** 页面仅持有本地筛选和表单草稿，字段与筛选均经服务端注册表校验，不在 URL 存放敏感参数。 */
export default function ExportRequestPage({
  phase = 'ready',
  requestId,
  errorText,
  tenantId = '',
  purpose = '',
  sources = [],
  jobs = [],
  audits = [],
  onCreate,
  onExecute,
  onRebuild,
  onDownload,
  onRetry,
}: ExportRequestPageProps) {
  const [query, setQuery] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');
  const visibleJobs = useMemo(() => {
    const text = query.trim().toLowerCase();
    return jobs.filter((job) =>
      !text || job.jobId.toLowerCase().includes(text) || job.source.toLowerCase().includes(text));
  }, [jobs, query]);

  if (phase !== 'ready') {
    return (
      <main className="hh-exports" aria-label="导出记录">
        <HHStatus phase={phase} requestId={requestId} errorText={errorText} onRetry={onRetry} />
      </main>
    );
  }

  const run = async (task: () => void | Promise<void>) => {
    if (submitting) return;
    setSubmitting(true);
    setError('');
    try {
      await task();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '操作失败，请核对授权与范围后重试');
    } finally {
      setSubmitting(false);
    }
  };

  const formFields = fields.map((field) =>
    field.name === 'source'
      ? {
          ...field,
          options: sources.map((item) => ({ label: item.source, value: item.source })),
        }
      : field,
  );

  const handleCreate = (values: Values) => {
    const source = String(values.source ?? '').trim();
    const filterRef = String(values.filterRef ?? '').trim();
    const selected = String(values.fields ?? '')
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean);
    const def = sources.find((item) => item.source === source);
    if (!def) throw new Error('请选择已注册的数据源');
    if (!filterRef || !def.filters.includes(filterRef)) throw new Error('筛选引用未注册或包含非法字符');
    if (selected.length === 0) throw new Error('至少选择一个导出字段');
    const denied = selected.find((field) => !def.fields.includes(field));
    if (denied) throw new Error(`字段不在白名单：${denied}`);
    return run(() => onCreate?.({ ...values, source, filterRef, fields: selected }));
  };

  return (
    <main className="hh-exports" aria-label="导出记录">
      <header>
        <h1>导出记录</h1>
        <p>
          租户：{tenantId || '当前租户'}；用途：{purpose || '未填写'}；
          创建、执行、下载分别授权，范围收窄或字段策略变化将废止旧文件并提示重建。
        </p>
        <Space wrap>
          <Tag>字段白名单</Tag>
          <Tag>三次授权</Tag>
          <Tag color="orange">范围收窄即废止旧件</Tag>
        </Space>
      </header>

      <section aria-label="创建导出申请">
        <h2>创建导出申请</h2>
        <p>仅可选择注册数据源、已登记筛选引用和字段白名单；任意 SQL 或列名不能作为客户端输入。</p>
        <HHForm
          fields={formFields}
          initial={{ source: sources[0]?.source ?? '', fields: '', filterRef: sources[0]?.filters[0] ?? '' }}
          onSubmit={handleCreate}
          onCancel={() => undefined}
          submitText="创建导出申请"
        />
      </section>

      {error ? <p role="alert" className="hh-field-error">{error}</p> : null}

      <section aria-label="导出任务列表">
        <h2>导出任务</h2>
        <label>
          搜索导出任务
          <input aria-label="搜索导出任务" value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
        {visibleJobs.length === 0 ? (
          <HHStatus phase="empty" emptyText="暂无导出记录，请先创建导出申请" />
        ) : (
          <ul>
            {visibleJobs.map((job) => (
              <li key={job.jobId}>
                <article>
                  <h3>{job.jobId} · {job.source}</h3>
                  <p>
                    字段：{job.fields.join('、')}；筛选引用：{job.filterRef}；主体：{job.subjectId}；
                    状态：<Tag>{job.status}</Tag>
                    {job.refId ? `；交付编号：${job.refId}` : ''}
                    {typeof job.rowCount === 'number' ? `；记录数：${job.rowCount}` : ''}
                    {typeof job.policyVersion === 'number' ? `；字段策略版本：${job.policyVersion}` : ''}
                  </p>
                  {job.status === 'STALE' ? (
                    <p role="status">范围或字段策略已变化，旧文件和直链已废止：{job.staleReason || '需按当前权限重建'}</p>
                  ) : null}
                  <Space wrap>
                    <Button disabled={submitting || job.status === 'COMPLETED'} onClick={() => void run(() => onExecute?.(job.jobId))}>
                      执行导出
                    </Button>
                    <Button disabled={submitting || job.status !== 'STALE'} onClick={() => void run(() => onRebuild?.(job.jobId))}>
                      按当前范围重建
                    </Button>
                    <Button disabled={submitting || job.status !== 'COMPLETED'} onClick={() => void run(() => onDownload?.(job.jobId))}>
                      下载当前文件
                    </Button>
                  </Space>
                </article>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section aria-label="导出审计">
        <h2>审计摘要</h2>
        {audits.length === 0 ? (
          <HHStatus phase="empty" emptyText="暂无导出审计记录" />
        ) : (
          <ul>
            {audits.map((event, index) => (
              <li key={`${event.action}-${event.jobId}-${index}`}>
                {event.action}：{event.jobId || '—'}；{event.detail}
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
