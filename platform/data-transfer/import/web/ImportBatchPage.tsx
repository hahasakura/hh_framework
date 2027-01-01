/**
 * S09 批量导入与错误回执页（PAGE-018 /exchange/imports）：
 * 展示版本化 CSV 模板、上传文件试校验与行级错误回执；无错误才允许确认导入，
 * 角色/字段权限或租户状态变化时整批拒绝并提示重新试校验。页面只提交受控命令与本地草稿。
 */
import React, { useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHForm from '../../../foundation/web/components/HHForm';
import HHStatus from '../../../foundation/web/components/HHStatus';
import type { FieldDef, Values } from '../../../foundation/web/components/formModel';

export interface ImportTemplateView {
  source: string;
  version: number;
  columns: readonly string[];
  sensitiveColumns: readonly string[];
  expired?: boolean;
}

export interface ImportRowErrorView {
  row: number;
  column: number;
  columnName: string;
  code: string;
  message: string;
}

export interface ImportBatchView {
  batchId: string;
  source: string;
  templateVersion: number;
  status: 'VALIDATED' | 'INVALID' | 'COMMITTED' | 'FAILED';
  version: number;
  digest: string;
  errorsCount: number;
  errorRef?: string;
  jobId?: string;
  errors?: readonly ImportRowErrorView[];
}

export interface ImportBatchPageProps {
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  errorText?: string;
  tenantId?: string;
  templates?: readonly ImportTemplateView[];
  batches?: readonly ImportBatchView[];
  onValidate?: (values: Values) => void | Promise<void>;
  onConfirm?: (batchId: string, digest: string, expectedVersion: number) => void | Promise<void>;
  onReadReceipt?: (errorRef: string) => void | Promise<void>;
  onRetry?: () => void;
}

const fields: FieldDef[] = [
  { name: 'source', label: '导入数据源', type: 'select', required: true, options: [] },
  { name: 'templateVersion', label: '模板版本', type: 'text', required: true, maxLength: 10 },
  { name: 'fileRef', label: '文件引用', type: 'text', required: true, maxLength: 120 },
];

/** 页面不会解析或执行 CSV 内容，只提交文件引用与模板版本，行级错误由服务端校验返回。 */
export default function ImportBatchPage({
  phase = 'ready',
  requestId,
  errorText,
  tenantId = '',
  templates = [],
  batches = [],
  onValidate,
  onConfirm,
  onReadReceipt,
  onRetry,
}: ImportBatchPageProps) {
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState('');

  if (phase !== 'ready') {
    return (
      <main className="hh-imports" aria-label="批量导入">
        <HHStatus phase={phase} requestId={requestId} errorText={errorText} onRetry={onRetry} />
      </main>
    );
  }

  const formFields = fields.map((field) =>
    field.name === 'source'
      ? { ...field, options: templates.map((item) => ({ label: `${item.source} v${item.version}`, value: item.source })) }
      : field,
  );

  const run = async (task: () => void | Promise<void>) => {
    if (submitting) return;
    setSubmitting(true);
    setError('');
    try {
      await task();
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : '操作失败，请核对模板与权限后重试');
    } finally {
      setSubmitting(false);
    }
  };

  const handleValidate = (values: Values) => {
    const source = String(values.source ?? '').trim();
    const fileRef = String(values.fileRef ?? '').trim();
    const version = Number(String(values.templateVersion ?? '').trim());
    const template = templates.find((item) => item.source === source && item.version === version);
    if (!fileRef) throw new Error('文件引用不能为空');
    if (!template) throw new Error('模板版本未登记或已失效');
    if (template.expired) throw new Error('模板已过期，请升级模板后重试');
    return run(() => onValidate?.({ source, templateVersion: version, fileRef }));
  };

  return (
    <main className="hh-imports" aria-label="批量导入">
      <header>
        <h1>批量导入</h1>
        <p>租户：{tenantId || '当前租户'}；先试校验并检查错误回执，无错误才可确认导入，整批成功或零写。</p>
        <Space wrap>
          <Tag>版本化模板</Tag>
          <Tag>试校验不写业务数据</Tag>
          <Tag color="orange">权限变化整批回滚</Tag>
        </Space>
      </header>

      <section aria-label="试校验导入文件">
        <h2>试校验</h2>
        <p>选择已登记模板版本与文件引用；跨租户引用、敏感列越权或过期模板将被拒绝。</p>
        <HHForm
          fields={formFields}
          initial={{
            source: templates[0]?.source ?? '',
            templateVersion: String(templates[0]?.version ?? ''),
            fileRef: '',
          }}
          onSubmit={handleValidate}
          onCancel={() => undefined}
          submitText="试校验"
        />
      </section>

      {error ? <p role="alert" className="hh-field-error">{error}</p> : null}

      <section aria-label="导入批次列表">
        <h2>导入批次</h2>
        {batches.length === 0 ? (
          <HHStatus phase="empty" emptyText="暂无导入批次，请先试校验文件" />
        ) : (
          <ul>
            {batches.map((batch) => (
              <li key={batch.batchId}>
                <article>
                  <h3>{batch.batchId} · {batch.source} v{batch.templateVersion}</h3>
                  <p>
                    状态：<Tag>{batch.status}</Tag>；版本：{batch.version}；错误数：{batch.errorsCount}
                    {batch.errorRef ? `；回执：${batch.errorRef}` : ''}
                    {batch.jobId ? `；任务：${batch.jobId}` : ''}
                  </p>
                  {batch.status === 'INVALID' && batch.errorRef ? (
                    <Button
                      disabled={submitting}
                      onClick={() => void run(() => onReadReceipt?.(batch.errorRef!))}
                    >
                      查看错误回执
                    </Button>
                  ) : null}
                  {batch.status === 'VALIDATED' ? (
                    <Button
                      disabled={submitting}
                      onClick={() => void run(() => onConfirm?.(batch.batchId, batch.digest, batch.version))}
                    >
                      确认导入
                    </Button>
                  ) : null}
                  {batch.errors && batch.errors.length > 0 ? (
                    <ul aria-label="行级错误回执">
                      {batch.errors.map((item, index) => (
                        <li key={`${item.row}-${item.column}-${item.code}-${index}`}>
                          第 {item.row} 行第 {item.column} 列（{item.columnName || '—'}）：{item.code} · {item.message}
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </article>
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  );
}
