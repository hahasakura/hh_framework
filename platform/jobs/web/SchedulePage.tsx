/**
 * S07 作业与调度运维页（PAGE-016 /operations/jobs）：展示持有者、当前执行代次、最后续租、
 * 重试次数与结果未知原因；支持暂停/恢复计划、取消作业与手动触发（须先查回执再触发）。
 * 所有请求走同源 BFF，URL 只保留非敏感筛选，敏感草稿仅内存持有并在拒绝后清空。
 */
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button } from 'antd';
import HHShell from '../../../foundation/web/shell/HHShell';
import HHStatus from '../../../foundation/web/components/HHStatus';
import HHConfirmDiff from '../../../foundation/web/components/HHConfirmDiff';
import HHList from '../../../foundation/web/templates/HHList';
import HHDetail from '../../../foundation/web/templates/HHDetail';
import { joinSitePath, isSameOriginSitePath } from '../../../foundation/web/auth-sdk/session';
import type { DiffItem } from '../../../foundation/web/components/formModel';
import type { Query, TemplateField, Values } from '../../../foundation/web/schema/templateSchema';
import type { MenuResource } from '../../../foundation/web/shell/shellModel';

/** API-047 作业项：包含持有者、代次、最后续租、重试与结果未知原因。 */
export interface JobRow extends Record<string, unknown> {
  job_id: string;
  status: string;
  handler: string;
  generation: number;
  owner_id: string;
  attempts: number;
  version: number;
  updated_at: string;
  created_at: string;
  lease_owner: string;
  last_renewed: string;
  unknown_reason: string;
}

/** API-049 调度计划项。 */
export interface PlanRow extends Record<string, unknown> {
  plan_id: string;
  kind: string;
  expression: string;
  zone: string;
  next_at: string;
  missed: string;
  status: string;
  version: number;
  generation: number;
}

export interface SchedulePageProps {
  entry: string;
  menus: MenuResource[];
  contextId: string;
  csrfToken: string;
  canRead: boolean;
  canOperate: boolean;
  apiBase?: string;
  onRoute: (id: string) => void;
  onBack?: () => void;
}

/** PAGE-016 列表字段：作业、状态、持有者、代次、最后续租、重试、结果未知原因。 */
const JOB_FIELDS: TemplateField[] = [
  { name: 'job_id', label: '作业', type: 'text', queryable: true, listable: true, width: 180, editable: false },
  { name: 'handler', label: '处理器', type: 'text', queryable: true, listable: true, width: 120, editable: false },
  { name: 'status', label: '状态', type: 'text', queryable: true, listable: true, width: 120, editable: false },
  { name: 'lease_owner', label: '持有者', type: 'text', queryable: false, listable: true, width: 120, editable: false },
  { name: 'generation', label: '执行代次', type: 'number', queryable: false, listable: true, width: 100, editable: false },
  { name: 'last_renewed', label: '最后续租', type: 'text', queryable: false, listable: true, width: 200, editable: false },
  { name: 'attempts', label: '重试次数', type: 'number', queryable: false, listable: true, width: 100, editable: false },
  { name: 'unknown_reason', label: '结果未知原因', type: 'text', queryable: false, listable: true, width: 200, editable: false },
  { name: 'owner_id', label: '归属团队', type: 'text', queryable: false, listable: false, detailable: true, editable: false },
  { name: 'version', label: '版本', type: 'number', queryable: false, listable: false, detailable: true, editable: false },
];

const PLAN_FIELDS: TemplateField[] = [
  { name: 'plan_id', label: '计划', type: 'text', queryable: true, listable: true, width: 160, editable: false },
  { name: 'kind', label: '类型', type: 'text', queryable: false, listable: true, width: 110, editable: false },
  { name: 'expression', label: '表达式', type: 'text', queryable: false, listable: true, width: 140, editable: false },
  { name: 'zone', label: '时区', type: 'text', queryable: false, listable: true, width: 140, editable: false },
  { name: 'next_at', label: '下次触发', type: 'text', queryable: false, listable: true, width: 200, editable: false },
  { name: 'missed', label: '错过策略', type: 'text', queryable: false, listable: true, width: 100, editable: false },
  { name: 'status', label: '状态', type: 'text', queryable: false, listable: true, width: 100, editable: false },
  { name: 'version', label: '版本', type: 'number', queryable: false, listable: false, detailable: true, editable: false },
];

type Phase = 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';

function randomKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  return `jobs-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
}

function toJobs(payload: unknown): { rows: JobRow[]; total: number; requestId: string } {
  if (!payload || typeof payload !== 'object') return { rows: [], total: 0, requestId: '' };
  const data = payload as { items?: unknown; total?: unknown; request_id?: unknown };
  const items = Array.isArray(data.items) ? data.items : [];
  const rows = items.map((raw) => {
    const item = (raw ?? {}) as Record<string, unknown>;
    return {
      ...item,
      job_id: String(item.job_id ?? ''),
      status: String(item.status ?? ''),
      handler: String(item.handler ?? ''),
      generation: Number(item.generation ?? 0),
      owner_id: String(item.owner_id ?? ''),
      attempts: Number(item.attempts ?? 0),
      version: Number(item.version ?? 1),
      updated_at: String(item.updated_at ?? ''),
      created_at: String(item.created_at ?? ''),
      lease_owner: String(item.lease_owner ?? ''),
      last_renewed: String(item.last_renewed ?? ''),
      unknown_reason: String(item.unknown_reason ?? ''),
    } as JobRow;
  });
  return {
    rows,
    total: typeof data.total === 'number' ? data.total : rows.length,
    requestId: String(data.request_id ?? ''),
  };
}

function toPlans(payload: unknown): PlanRow[] {
  if (!payload || typeof payload !== 'object') return [];
  const data = payload as { plans?: unknown };
  const items = Array.isArray(data.plans) ? data.plans : [];
  return items.map((raw) => {
    const item = (raw ?? {}) as Record<string, unknown>;
    return {
      ...item,
      plan_id: String(item.plan_id ?? ''),
      kind: String(item.kind ?? ''),
      expression: String(item.expression ?? ''),
      zone: String(item.zone ?? ''),
      next_at: String(item.next_at ?? ''),
      missed: String(item.missed ?? ''),
      status: String(item.status ?? ''),
      version: Number(item.version ?? 1),
      generation: Number(item.generation ?? 1),
    } as PlanRow;
  });
}

export default function SchedulePage(props: SchedulePageProps) {
  const { entry, menus, contextId, csrfToken, canRead, canOperate, apiBase = '/', onRoute, onBack } = props;
  const [phase, setPhase] = useState<Phase>(canRead ? 'loading' : 'unauthorized');
  const [rows, setRows] = useState<JobRow[]>([]);
  const [plans, setPlans] = useState<PlanRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [filters, setFilters] = useState<Values>({});
  const [requestId, setRequestId] = useState('');
  const [errorText, setErrorText] = useState('');
  const [detail, setDetail] = useState<JobRow | null>(null);
  const [selectedPlan, setSelectedPlan] = useState<PlanRow | null>(null);
  const [cancelReason, setCancelReason] = useState('');
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const requestSeq = useRef(0);

  const jobsPath = useMemo(() => joinSitePath(apiBase, '/v1/jobs'), [apiBase]);
  const schedulesPath = useMemo(() => joinSitePath(apiBase, '/v1/schedules'), [apiBase]);
  const updatePath = useMemo(() => joinSitePath(apiBase, '/v1/schedules/update'), [apiBase]);
  const cancelPath = useMemo(() => joinSitePath(apiBase, '/v1/jobs/cancel'), [apiBase]);
  const resultsPath = useMemo(() => joinSitePath(apiBase, '/v1/results'), [apiBase]);

  /** 拒绝后清空敏感草稿与旧数据，避免残留。 */
  const clearSensitive = useCallback(() => {
    setDetail(null);
    setSelectedPlan(null);
    setCancelReason('');
    setFilters({});
    setErrorText('');
    setPhase('unauthorized');
  }, []);

  const load = useCallback(async (query: Query) => {
    if (!canRead) {
      clearSensitive();
      return;
    }
    if (!isSameOriginSitePath(jobsPath) || !isSameOriginSitePath(schedulesPath)) {
      setPhase('error');
      setErrorText('接口路径非法');
      return;
    }
    const ticket = ++requestSeq.current;
    setPhase('loading');
    setErrorText('');
    const params = new URLSearchParams();
    const f = query.filters ?? {};
    for (const key of ['job_id', 'plan_id', 'status']) {
      const value = f[key];
      if (typeof value === 'string' && value.trim()) params.set(key, value.trim());
    }
    params.set('page', String(query.page));
    params.set('size', String(query.size));
    try {
      const headers = { 'X-HH-Context': contextId, Accept: 'application/json' };
      const [jobRes, planRes] = await Promise.all([
        fetch(`${jobsPath}?${params.toString()}`, { method: 'GET', credentials: 'same-origin', headers }),
        fetch(`${schedulesPath}?${params.toString()}`, { method: 'GET', credentials: 'same-origin', headers }),
      ]);
      if (ticket !== requestSeq.current) return; // 旧请求丢弃
      if (jobRes.status === 401 || jobRes.status === 403 || planRes.status === 401 || planRes.status === 403) {
        clearSensitive();
        return;
      }
      const jobPayload = await jobRes.json().catch(() => null);
      const planPayload = await planRes.json().catch(() => null);
      if (!jobRes.ok || !planRes.ok) {
        setPhase('error');
        setErrorText('读取作业与调度失败');
        setRequestId(String((jobPayload as { request_id?: string } | null)?.request_id ?? ''));
        return;
      }
      const parsed = toJobs(jobPayload);
      setRows(parsed.rows);
      setPlans(toPlans(planPayload));
      setTotal(parsed.total);
      setPage(query.page);
      setSize(query.size);
      setFilters(query.filters ?? {});
      setRequestId(parsed.requestId);
      setPhase(parsed.rows.length === 0 ? 'empty' : 'ready');
    } catch {
      if (ticket !== requestSeq.current) return;
      setPhase('error');
      setErrorText('读取作业与调度失败');
    }
  }, [canRead, clearSensitive, contextId, jobsPath, schedulesPath]);

  useEffect(() => {
    if (!canRead) {
      clearSensitive();
      return;
    }
    void load({ page: 1, size: 20, filters: {} });
  }, [canRead, clearSensitive, load]);

  const handleQuery = (query: Query) => {
    void load(query);
  };

  const handleOpen = (id: string) => {
    setDetail(rows.find((item) => item.job_id === id) ?? null);
  };

  const changes: DiffItem[] = useMemo(() => [
    { id: 'plan', label: '计划', before: selectedPlan?.status ?? '-', after: selectedPlan ? '暂停/恢复/触发' : '-' },
    { id: 'reason', label: '取消原因', before: '-', after: cancelReason || '未填写' },
  ], [cancelReason, selectedPlan]);

  /** 统一写请求：同源头、CSRF 与幂等键；拒绝即清敏感值；未知结果先按原键查回执。 */
  const write = async (url: string, body: Record<string, unknown>, idemKey: string) => {
    if (!canOperate || busy || !isSameOriginSitePath(url)) return null;
    setBusy(true);
    try {
      const response = await fetch(url, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-HH-Context': contextId,
          'X-CSRF-Token': csrfToken,
          'Idempotency-Key': idemKey,
        },
        body: JSON.stringify(body),
      });
      if (response.status === 401 || response.status === 403) {
        clearSensitive();
        return null;
      }
      const payload = (await response.json().catch(() => null)) as Record<string, unknown> | null;
      if (!response.ok || !payload) {
        setErrorText('操作失败或结果未知，请按幂等键查回执后再决定是否重试');
        return null;
      }
      setRequestId(String(payload.request_id ?? ''));
      setConfirmOpen(false);
      setCancelReason('');
      await load({ page, size, filters });
      return payload;
    } catch {
      setErrorText('写入结果未知，请按原幂等键查证，不要重复提交');
      return null;
    } finally {
      setBusy(false);
    }
  };

  const confirmReceipt = async (idemKey: string) => {
    if (!canRead || !isSameOriginSitePath(resultsPath)) return;
    const params = new URLSearchParams({ action: 'schedule-trigger', idem_key: idemKey });
    try {
      const response = await fetch(`${resultsPath}?${params.toString()}`, {
        method: 'GET',
        credentials: 'same-origin',
        headers: { 'X-HH-Context': contextId, Accept: 'application/json' },
      });
      if (response.status === 401 || response.status === 403) clearSensitive();
    } catch {
      setErrorText('查询回执失败，暂不再次触发');
    }
  };

  const submitPlanAction = async (action: 'PAUSE' | 'RESUME' | 'TRIGGER') => {
    if (!selectedPlan) return;
    const idemKey = randomKey();
    await confirmReceipt(idemKey);
    await write(updatePath, { plan_id: selectedPlan.plan_id, action, expected_version: selectedPlan.version }, idemKey);
  };

  const submitCancel = async () => {
    if (!detail) return;
    const idemKey = randomKey();
    await write(cancelPath, {
      job_id: detail.job_id,
      generation: detail.generation,
      expected_version: detail.version,
      reason: cancelReason,
    }, idemKey);
  };

  const content = !canRead || phase === 'unauthorized' ? (
    <HHStatus phase="unauthorized" requestId={requestId} onRetry={() => onRoute('jobs')} />
  ) : phase === 'error' ? (
    <HHStatus phase="error" requestId={requestId} errorText={errorText || '读取作业与调度失败'} onRetry={() => void load({ page, size, filters })} />
  ) : (
    <div className="hh-schedule-page">
      <div className="hh-schedule-toolbar" role="toolbar" aria-label="调度操作">
        {canOperate ? (
          <>
            <Button className="hh-btn" disabled={busy || !selectedPlan} onClick={() => void submitPlanAction('PAUSE')}>暂停计划</Button>
            <Button className="hh-btn" disabled={busy || !selectedPlan} onClick={() => void submitPlanAction('RESUME')}>恢复计划</Button>
            <Button type="primary" className="hh-btn" disabled={busy || !selectedPlan} onClick={() => void submitPlanAction('TRIGGER')}>手动触发</Button>
            <Button danger className="hh-btn" disabled={busy || !detail} onClick={() => setConfirmOpen(true)}>取消作业</Button>
          </>
        ) : null}
        {errorText ? <span role="alert">{errorText}</span> : null}
      </div>
      <HHList<PlanRow>
        title="调度计划"
        fields={PLAN_FIELDS}
        rows={plans}
        total={plans.length}
        page={1}
        size={20}
        loading={phase === 'loading'}
        unauthorized={phase === 'unauthorized'}
        error={phase === 'error' ? errorText : null}
        requestId={requestId}
        onRetry={() => void load({ page, size, filters })}
        actions={[{ id: 'select', label: '选择计划', scope: 'row' }]}
        onOpen={(id) => setSelectedPlan(plans.find((item) => item.plan_id === id) ?? null)}
        emptyText="暂无调度计划"
      />
      <HHList<JobRow>
        title="作业与执行历史"
        fields={JOB_FIELDS}
        rows={rows}
        total={total}
        page={page}
        size={size}
        loading={phase === 'loading'}
        unauthorized={phase === 'unauthorized'}
        error={phase === 'error' ? errorText : null}
        requestId={requestId}
        onRetry={() => void load({ page, size, filters })}
        actions={[{ id: 'view', label: '查看详情', scope: 'row' }]}
        onQuery={handleQuery}
        onOpen={handleOpen}
        emptyText="暂无作业与调度数据"
      />
      {phase === 'empty' ? <HHStatus phase="empty" emptyText="暂无作业与调度数据" onRetry={() => onRoute('jobs')} /> : null}
      {detail ? (
        <HHDetail<JobRow>
          title="作业详情"
          item={detail}
          fields={JOB_FIELDS}
          readOnly
          onClose={() => setDetail(null)}
        />
      ) : null}
      {confirmOpen ? (
        <HHConfirmDiff
          changes={changes}
          blocked={!canOperate || busy || !detail}
          onConfirm={() => void submitCancel()}
          onCancel={() => setConfirmOpen(false)}
        />
      ) : null}
    </div>
  );

  return (
    <HHShell entry={entry} menus={menus} onRoute={onRoute} onBack={onBack}>
      {content}
    </HHShell>
  );
}
