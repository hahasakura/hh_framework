/**
 * S07 作业与调度运维页（PAGE-016 /operations/jobs）：
 * 展示计划表达式、时区、下次触发、错过策略、暂停状态与执行历史；
 * 支持暂停/恢复、手动触发与按代次取消。页面只提交命令并防连点，规则由 Schedule 聚合裁决。
 */
import React, { useMemo, useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHForm from '../../../foundation/web/components/HHForm';
import HHStatus from '../../../foundation/web/components/HHStatus';
import type { FieldDef, Values } from '../../../foundation/web/components/formModel';

export type MissedPolicy = 'SKIP' | 'ONCE';

export interface ScheduleTriggerView {
  jobId: string;
  triggerKey: string;
  scheduledFor: string;
  kind: 'SCHEDULED' | 'CATCH_UP' | 'MANUAL' | string;
  createdAt: string;
  generation: number;
}

export interface SchedulePlanView {
  id: string;
  tenantId: string;
  expression: string;
  kind: 'ONCE' | 'PERIODIC' | string;
  zone: string;
  nextAt: string | null;
  paused: boolean;
  missedPolicy: MissedPolicy;
  version: number;
  history: readonly ScheduleTriggerView[];
}

export interface SchedulePageProps {
  phase?: 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';
  requestId?: string;
  errorText?: string;
  tenantId?: string;
  canOperate?: boolean;
  plans?: readonly SchedulePlanView[];
  receiptReady?: boolean;
  onRetry?: () => void;
  onSave?: (values: Values, expectedVersion: number) => void | Promise<void>;
  onPause?: (planId: string, expectedVersion: number) => void | Promise<void>;
  onResume?: (planId: string, expectedVersion: number) => void | Promise<void>;
  onTriggerManual?: (planId: string, expectedVersion: number) => void | Promise<void>;
  onCancel?: (planId: string, jobId: string, generation: number, expectedVersion: number, reason: string) => void | Promise<void>;
}

const fields: FieldDef[] = [
  { name: 'expression', label: '调度表达式', type: 'text', required: true, maxLength: 80 },
  { name: 'zone', label: '执行时区', type: 'text', required: true, maxLength: 60 },
  {
    name: 'missedPolicy',
    label: '错过执行策略',
    type: 'select',
    required: true,
    options: [
      { label: 'SKIP 不补跑', value: 'SKIP' },
      { label: 'ONCE 最多补一次', value: 'ONCE' },
    ],
  },
];

const kindText: Record<string, string> = {
  ONCE: '一次性',
  PERIODIC: '周期计划',
  SCHEDULED: '计划触发',
  CATCH_UP: '补跑一次',
  MANUAL: '手动触发',
};

/** 管理页内存持有筛选与表单草稿，不把凭据或敏感信息写入 URL。 */
export default function SchedulePage({
  phase = 'ready',
  requestId,
  errorText,
  tenantId = '',
  canOperate = false,
  plans = [],
  receiptReady = true,
  onRetry,
  onSave,
  onPause,
  onResume,
  onTriggerManual,
  onCancel,
}: SchedulePageProps) {
  const [query, setQuery] = useState('');
  const [selectedId, setSelectedId] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const visible = useMemo(() => {
    const text = query.trim().toLowerCase();
    return plans.filter((plan) =>
      !text || plan.id.toLowerCase().includes(text) || plan.expression.toLowerCase().includes(text));
  }, [plans, query]);
  const selected = plans.find((plan) => plan.id === selectedId) ?? null;

  if (phase !== 'ready') {
    return (
      <main className="hh-schedules" aria-label="作业与调度">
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

  const parsePlan = (values: Values, version: number) => {
    const expression = String(values.expression ?? '').trim().toUpperCase();
    const zone = String(values.zone ?? '').trim();
    const missedPolicy = values.missedPolicy as MissedPolicy;
    if (!expression) throw new Error('调度表达式不能为空');
    if (!/^ONCE$|^PT?[0-9A-Z.]+$/i.test(expression)) throw new Error('调度表达式仅支持 ONCE 或 ISO-8601 周期（如 PT1H）');
    if (!zone) throw new Error('执行时区不能为空');
    if (missedPolicy !== 'SKIP' && missedPolicy !== 'ONCE') throw new Error('未知错过执行策略');
    return { ...values, expression, zone, missedPolicy, version };
  };

  return (
    <main className="hh-schedules" aria-label="作业与调度">
      <header>
        <h1>作业与调度</h1>
        <p>租户：{tenantId || '当前租户'}；当前操作权限：{canOperate ? '任务运维' : '只读'}</p>
        <label>
          搜索计划
          <input aria-label="搜索调度计划" value={query} onChange={(event) => setQuery(event.target.value)} />
        </label>
      </header>

      {plans.length === 0 ? <HHStatus phase="empty" emptyText="暂无调度计划" /> : null}

      <section aria-label="调度计划列表">
        {visible.map((plan) => (
          <article key={plan.id}>
            <h2>{plan.id}</h2>
            <p>
              表达式：{plan.expression}（{kindText[plan.kind] ?? plan.kind}）；时区：{plan.zone}；错过策略：{plan.missedPolicy}；
              状态：<Tag>{plan.paused ? '已暂停' : '运行中'}</Tag>；版本：{plan.version}
            </p>
            <p>下次触发：{plan.nextAt ?? '无'}；执行实例：{plan.history.length}</p>
            <Space wrap>
              <Button onClick={() => setSelectedId(selectedId === plan.id ? '' : plan.id)}>
                {selectedId === plan.id ? '收起执行历史' : '查看执行历史'}
              </Button>
              {plan.paused ? (
                <Button
                  disabled={submitting || !canOperate}
                  onClick={() => void run(() => onResume?.(plan.id, plan.version))}
                >
                  恢复计划
                </Button>
              ) : (
                <Button
                  disabled={submitting || !canOperate}
                  onClick={() => void run(() => onPause?.(plan.id, plan.version))}
                >
                  暂停计划
                </Button>
              )}
              <Button
                type="primary"
                disabled={submitting || !canOperate || plan.paused || !receiptReady}
                title={!receiptReady ? '请先查回执后再触发' : undefined}
                onClick={() => void run(() => onTriggerManual?.(plan.id, plan.version))}
              >
                手动触发
              </Button>
            </Space>
            {!receiptReady ? <p>上一执行回执尚未确认，需先查询回执后才可再次触发。</p> : null}
            {selectedId === plan.id ? (
              <div>
                <h3>执行历史</h3>
                {plan.history.length === 0 ? <p>暂无执行实例</p> : (
                  <ul aria-label={`${plan.id} 执行历史`}>
                    {plan.history.map((trigger) => (
                      <li key={trigger.triggerKey}>
                        作业：{trigger.jobId}；触发键：{trigger.triggerKey}；计划时间：{trigger.scheduledFor}；
                        类型：{kindText[trigger.kind] ?? trigger.kind}；代次：{trigger.generation}；创建时间：{trigger.createdAt}
                        <Button
                          size="small"
                          danger
                          disabled={submitting || !canOperate}
                          onClick={() => void run(() => onCancel?.(
                            plan.id, trigger.jobId, trigger.generation, plan.version, 'operator-cancel'))}
                        >
                          取消执行（校验代次）
                        </Button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            ) : null}
          </article>
        ))}
      </section>

      <section aria-label="保存调度计划">
        <h2>新增或修订调度计划</h2>
        <HHForm
          fields={fields}
          initial={{ zone: 'Asia/Shanghai', missedPolicy: 'SKIP' }}
          onSubmit={(values) => {
            const version = selected?.version ?? plans[0]?.version ?? 0;
            return run(() => onSave?.(parsePlan(values, version), version));
          }}
          onCancel={() => undefined}
          submitText="保存计划"
        />
      </section>
    </main>
  );
}
