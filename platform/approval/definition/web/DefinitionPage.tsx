/**
 * M04 审批定义管理页（PAGE-021 /workflow/definitions）：
 * 展示生效定义、修订版本、顺序节点（指定成员或岗位）与修改影响；
 * 支持保存草稿、发布冻结与停用。发布后只读，停用只拒新发起，存量实例仍引用原发布版本。
 */
import React, { useMemo, useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHForm from '../../../../foundation/web/components/HHForm';
import HHStatus from '../../../../foundation/web/components/HHStatus';
import type { FieldDef, Values } from '../../../../foundation/web/components/formModel';

export interface DefinitionStepView {
  ordinal: number;
  type: 'MEMBER' | 'POSITION' | string;
  assigneeId: string;
}

export interface DefinitionVersionView {
  id: string;
  code: string;
  revision: number;
  steps: readonly DefinitionStepView[];
  status: 'DRAFT' | 'PUBLISHED' | 'DISABLED' | string;
  version: number;
}

export interface DefinitionPageProps {
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  errorText?: string;
  tenantId?: string;
  canManage?: boolean;
  definitions?: readonly DefinitionVersionView[];
  effectiveId?: string | null;
  affected?: number;
  onRetry?: () => void;
  onSaveDraft?: (values: Values, expectedVersion: number) => void | Promise<void>;
  onPublish?: (definitionId: string, expectedVersion: number) => void | Promise<void>;
  onDisable?: (definitionId: string, expectedVersion: number) => void | Promise<void>;
}

const fields: FieldDef[] = [
  { name: 'id', label: '定义编号', type: 'text', required: true, maxLength: 80 },
  { name: 'code', label: '流程编码', type: 'text', required: true, maxLength: 80 },
  {
    name: 'steps',
    label: '顺序节点（序号:类型:审批人，逗号分隔）',
    type: 'text',
    required: true,
    maxLength: 1000,
  },
];

const statusText: Record<string, string> = {
  DRAFT: '草稿',
  PUBLISHED: '已发布',
  DISABLED: '已停用',
};

const typeText: Record<string, string> = {
  MEMBER: '指定成员',
  POSITION: '指定岗位',
};

/** 页面仅在内存持有筛选与草稿，生产环境只提交命令并防止连点。 */
export default function DefinitionPage({
  phase = 'ready',
  requestId,
  errorText,
  tenantId = '',
  canManage = false,
  definitions = [],
  effectiveId = null,
  affected = 0,
  onRetry,
  onSaveDraft,
  onPublish,
  onDisable,
}: DefinitionPageProps) {
  const [query, setQuery] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const visible = useMemo(() => {
    const text = query.trim().toLowerCase();
    return definitions.filter((item) =>
      !text || item.code.toLowerCase().includes(text) || item.id.toLowerCase().includes(text));
  }, [definitions, query]);
  const selected = definitions.find((item) => item.id === selectedId) ?? null;

  if (phase !== 'ready') {
    return (
      <main className="hh-definitions" aria-label="审批定义">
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

  const parseDraft = (values: Values, expectedVersion: number) => {
    const id = String(values.id ?? '').trim();
    const code = String(values.code ?? '').trim();
    const rawSteps = String(values.steps ?? '').trim();
    if (!id || !code || !rawSteps) throw new Error('定义编号、流程编码与顺序节点不能为空');
    const steps = rawSteps.split(',').map((item) => {
      const parts = item.split(':').map((part) => part.trim());
      if (parts.length !== 3) throw new Error('节点格式必须为 序号:类型:审批人');
      const ordinal = Number(parts[0]);
      if (!Number.isInteger(ordinal) || ordinal <= 0) throw new Error('节点序号必须为正整数');
      if (parts[1] !== 'MEMBER' && parts[1] !== 'POSITION') throw new Error('节点类型仅支持 MEMBER 或 POSITION');
      if (!parts[2]) throw new Error('节点审批人不能为空');
      return { ordinal, type: parts[1], assigneeId: parts[2] };
    });
    const ordinals = new Set<number>();
    steps.forEach((step) => {
      if (ordinals.has(step.ordinal)) throw new Error('节点序号重复或成环');
      ordinals.add(step.ordinal);
    });
    const sorted = [...steps].sort((a, b) => a.ordinal - b.ordinal);
    sorted.forEach((step, index) => {
      if (step.ordinal !== index + 1) throw new Error('节点序号必须从 1 连续递增');
    });
    return { id, code, steps: sorted, expectedVersion };
  };

  return (
    <main className="hh-definitions" aria-label="审批定义">
      <header>
        <h1>审批定义</h1>
        <p>
          租户：{tenantId || '当前租户'}；修改影响：当前生效定义 {affected} 个；
          草稿可修改，发布后冻结只读，停用只拒新发起且不影响存量实例。
        </p>
        <label>
          搜索流程编码
          <input aria-label="搜索审批定义" value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
      </header>

      {definitions.length === 0 ? <HHStatus phase="empty" emptyText="暂无审批定义" /> : null}

      <section aria-label="审批定义列表">
        {visible.map((definition) => (
          <article key={definition.id}>
            <h2>{definition.code}</h2>
            <p>
              编号：{definition.id}；修订：{definition.revision}；版本：{definition.version}；
              状态：<Tag>{statusText[definition.status] ?? definition.status}</Tag>
              {effectiveId === definition.id ? <Tag color="green">当前生效定义</Tag> : null}
            </p>
            <ol aria-label={`${definition.code} 顺序节点`}>
              {definition.steps.map((step) => (
                <li key={step.ordinal}>
                  顺序 {step.ordinal} · {typeText[step.type] ?? step.type} · {step.assigneeId}
                </li>
              ))}
            </ol>
            <Space wrap>
              <Button onClick={() => setSelectedId(selectedId === definition.id ? '' : definition.id)}>
                {selectedId === definition.id ? '收起操作' : '查看定义操作'}
              </Button>
              {selectedId === definition.id ? (
                <>
                  <Button
                    type="primary"
                    disabled={submitting || !canManage || definition.status !== 'DRAFT'}
                    onClick={() => void run(() => onPublish?.(definition.id, definition.version))}
                  >
                    发布定义
                  </Button>
                  <Button
                    danger
                    disabled={submitting || !canManage || definition.status !== 'PUBLISHED'}
                    onClick={() => void run(() => onDisable?.(definition.id, definition.version))}
                  >
                    停用定义
                  </Button>
                  <p>发布冻结后不可原地改写；停用仅拒绝新发起，原发布版本保持可查。</p>
                </>
              ) : null}
            </Space>
          </article>
        ))}
      </section>

      <section aria-label="保存定义草稿">
        <h2>新增或修改草稿</h2>
        <HHForm
          fields={fields}
          initial={{ steps: '1:MEMBER:m1' }}
          onSubmit={(values) => {
            const version = selected?.version ?? 0;
            const draft = parseDraft(values, version);
            return run(() => onSaveDraft?.(draft as unknown as Values, version));
          }}
          onCancel={() => undefined}
          submitText="保存草稿"
        />
      </section>
    </main>
  );
}
