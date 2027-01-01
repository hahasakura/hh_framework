/**
 * S05 审计中心页面（PAGE-012）：按租户、产品、动作、时间与请求号检索审计，
 * 只展示服务端脱敏结果；留存配置需确认差异后提交，清理预览只读零删除。
 * 所有请求走同源 BFF 路径，不直接拼接外域地址，也不在 URL 或存储中保存敏感筛选。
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

/** API-034 审计项：服务端已脱敏，页面只读展示。 */
export interface AuditRow extends Record<string, unknown> {
  id: string;
  request_id: string;
  actor_id: string;
  object_id: string;
  action: string;
  outcome: string;
  occurred_at: string;
  diff: string;
  app_id: string;
}

/** API-044 留存预览结果：只读计数，不触发任何删除。 */
export interface RetentionPreview {
  count: number;
  frozen: number;
  version: number;
  days: number;
}

export interface AuditPageProps {
  entry: string;
  menus: MenuResource[];
  contextId: string;
  csrfToken: string;
  canAudit: boolean;
  canManage: boolean;
  apiBase?: string;
  onRoute: (id: string) => void;
  onBack?: () => void;
}

/** PAGE-012 字段：产品、动作、时间、请求号、结果、脱敏差异。 */
const AUDIT_FIELDS: TemplateField[] = [
  { name: 'app_id', label: '产品', type: 'text', queryable: true, listable: true, width: 120, editable: false },
  { name: 'action', label: '动作', type: 'text', queryable: true, listable: true, width: 180, editable: false },
  { name: 'occurred_at', label: '时间', type: 'text', queryable: true, listable: true, width: 200, editable: false },
  { name: 'request_id', label: '请求号', type: 'text', queryable: true, listable: true, width: 180, editable: false },
  {
    name: 'outcome',
    label: '结果',
    type: 'select',
    queryable: true,
    listable: true,
    width: 120,
    editable: false,
    options: [
      { label: '成功', value: 'SUCCESS' },
      { label: '拒绝', value: 'REJECTED' },
      { label: '失败', value: 'FAILED' },
    ],
  },
  { name: 'actor_id', label: '操作者', type: 'text', queryable: true, listable: false, detailable: true, editable: false },
  { name: 'object_id', label: '资源', type: 'text', queryable: true, listable: false, detailable: true, editable: false },
  { name: 'diff', label: '脱敏差异', type: 'textarea', queryable: false, listable: false, detailable: true, editable: false },
];

type Phase = 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';

function randomKey(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') return crypto.randomUUID();
  return `audit-${Date.now()}-${Math.floor(Math.random() * 1e6)}`;
}

function toRows(payload: unknown): { rows: AuditRow[]; total: number; requestId: string } {
  if (!payload || typeof payload !== 'object') return { rows: [], total: 0, requestId: '' };
  const data = payload as { items?: unknown; total?: unknown; request_id?: unknown };
  const items = Array.isArray(data.items) ? data.items : [];
  const rows: AuditRow[] = items.map((raw, index) => {
    const item = (raw ?? {}) as Record<string, unknown>;
    const requestId = String(item.request_id ?? '');
    return {
      ...item,
      id: `${requestId || 'audit'}-${index}`,
      request_id: requestId,
      actor_id: String(item.actor_id ?? ''),
      object_id: String(item.object_id ?? ''),
      action: String(item.action ?? ''),
      outcome: String(item.outcome ?? ''),
      occurred_at: String(item.occurred_at ?? ''),
      diff: String(item.diff ?? ''),
      app_id: String(item.app_id ?? ''),
    };
  });
  return {
    rows,
    total: typeof data.total === 'number' ? data.total : rows.length,
    requestId: String(data.request_id ?? ''),
  };
}

export default function AuditPage(props: AuditPageProps) {
  const {
    entry,
    menus,
    contextId,
    csrfToken,
    canAudit,
    canManage,
    apiBase = '/',
    onRoute,
    onBack,
  } = props;

  const [phase, setPhase] = useState<Phase>(canAudit ? 'loading' : 'unauthorized');
  const [rows, setRows] = useState<AuditRow[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [size, setSize] = useState(20);
  const [filters, setFilters] = useState<Values>({});
  const [requestId, setRequestId] = useState('');
  const [errorText, setErrorText] = useState('');
  const [detail, setDetail] = useState<AuditRow | null>(null);
  const [preview, setPreview] = useState<RetentionPreview | null>(null);
  const [policyDays, setPolicyDays] = useState(30);
  const [policyFreeze, setPolicyFreeze] = useState(false);
  const [policyVersion, setPolicyVersion] = useState(1);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const requestSeq = useRef(0);

  const auditPath = useMemo(() => joinSitePath(apiBase, '/v1/audit'), [apiBase]);
  const previewPath = useMemo(() => joinSitePath(apiBase, '/v1/retention/preview'), [apiBase]);
  const retentionPath = useMemo(() => joinSitePath(apiBase, '/v1/retention'), [apiBase]);

  /** 拒绝后立即清空敏感草稿与旧数据，避免残留。 */
  const clearSensitive = useCallback(() => {
    setDetail(null);
    setPreview(null);
    setFilters({});
    setErrorText('');
    setPhase('unauthorized');
  }, []);

  const loadAudit = useCallback(async (query: Query) => {
    if (!canAudit) {
      clearSensitive();
      return;
    }
    if (!isSameOriginSitePath(auditPath)) {
      setPhase('error');
      setErrorText('接口路径非法');
      return;
    }
    const ticket = ++requestSeq.current;
    setPhase('loading');
    setErrorText('');
    const params = new URLSearchParams();
    const f = query.filters ?? {};
    for (const key of ['app_id', 'action', 'object_id', 'request_id', 'actor_id', 'from', 'to']) {
      const value = f[key];
      if (typeof value === 'string' && value.trim()) params.set(key, value.trim());
    }
    params.set('page', String(query.page));
    params.set('size', String(query.size));
    try {
      const response = await fetch(`${auditPath}?${params.toString()}`, {
        method: 'GET',
        credentials: 'same-origin',
        headers: { 'X-HH-Context': contextId, Accept: 'application/json' },
      });
      if (ticket !== requestSeq.current) return; // 旧请求丢弃，避免覆盖新筛选结果
      if (response.status === 401 || response.status === 403) {
        clearSensitive();
        return;
      }
      const payload = await response.json().catch(() => null);
      if (!response.ok) {
        setPhase('error');
        setErrorText('读取审计失败');
        setRequestId(String((payload as { request_id?: string } | null)?.request_id ?? ''));
        return;
      }
      const parsed = toRows(payload);
      setRows(parsed.rows);
      setTotal(parsed.total);
      setPage(query.page);
      setSize(query.size);
      setFilters(query.filters ?? {});
      setRequestId(parsed.requestId);
      setPhase(parsed.rows.length === 0 ? 'empty' : 'ready');
    } catch {
      if (ticket !== requestSeq.current) return;
      setPhase('error');
      setErrorText('读取审计失败');
    }
  }, [auditPath, canAudit, clearSensitive, contextId]);

  const loadPreview = useCallback(async (before?: string) => {
    if (!canAudit) {
      clearSensitive();
      return;
    }
    if (!isSameOriginSitePath(previewPath)) return;
    const params = new URLSearchParams();
    if (before) params.set('before', before);
    try {
      const response = await fetch(`${previewPath}${params.size ? `?${params.toString()}` : ''}`, {
        method: 'GET',
        credentials: 'same-origin',
        headers: { 'X-HH-Context': contextId, Accept: 'application/json' },
      });
      if (response.status === 401 || response.status === 403) {
        clearSensitive();
        return;
      }
      const payload = (await response.json().catch(() => null)) as RetentionPreview | null;
      if (!response.ok || !payload) return;
      setPreview({
        count: Number(payload.count ?? 0),
        frozen: Number(payload.frozen ?? 0),
        version: Number(payload.version ?? 1),
        days: Number(payload.days ?? 0),
      });
      setPolicyVersion(Number(payload.version ?? 1));
      setPolicyDays(Number(payload.days ?? 30));
    } catch {
      // 预览失败保留当前只读结果，不执行任何删除
    }
  }, [canAudit, clearSensitive, contextId, previewPath]);

  useEffect(() => {
    if (!canAudit) {
      clearSensitive();
      return;
    }
    void loadAudit({ page: 1, size: 20, filters: {} });
    void loadPreview();
  }, [canAudit, clearSensitive, loadAudit, loadPreview]);

  const handleQuery = (query: Query) => {
    void loadAudit(query);
  };

  const handleOpen = (id: string) => {
    const row = rows.find((item) => item.id === id) ?? null;
    setDetail(row);
  };

  const changes: DiffItem[] = useMemo(() => [
    { id: 'days', label: '保留天数', before: String(preview?.days ?? 0), after: String(policyDays) },
    { id: 'freeze', label: '冻结清理', before: preview?.days ? '否' : '未定', after: policyFreeze ? '是' : '否' },
  ], [policyDays, policyFreeze, preview]);

  const submitRetention = async () => {
    if (!canManage || busy || !isSameOriginSitePath(retentionPath)) return;
    setBusy(true);
    try {
      const response = await fetch(retentionPath, {
        method: 'POST',
        credentials: 'same-origin',
        headers: {
          'Content-Type': 'application/json',
          'X-HH-Context': contextId,
          'X-CSRF-Token': csrfToken,
          'Idempotency-Key': randomKey(),
        },
        body: JSON.stringify({ days: policyDays, freeze: policyFreeze, expected_version: policyVersion }),
      });
      if (response.status === 401 || response.status === 403) {
        clearSensitive();
        return;
      }
      const payload = (await response.json().catch(() => null)) as { version?: number; request_id?: string } | null;
      if (!response.ok || !payload) {
        setErrorText('更新留存策略失败，请按请求号查证后重试');
        if (payload?.request_id) setRequestId(String(payload.request_id));
        return;
      }
      setPolicyVersion(Number(payload.version ?? policyVersion + 1));
      setConfirmOpen(false);
      setRequestId(String(payload.request_id ?? ''));
      await loadPreview();
    } catch {
      setErrorText('写入结果未知，请按原请求键查证，不要重复提交');
    } finally {
      setBusy(false);
    }
  };

  const content = !canAudit || phase === 'unauthorized' ? (
    <HHStatus phase="unauthorized" requestId={requestId} onRetry={() => onRoute('audit')} />
  ) : phase === 'error' ? (
    <HHStatus phase="error" requestId={requestId} errorText={errorText || '读取审计失败'} onRetry={() => void loadAudit({ page, size, filters })} />
  ) : (
    <div className="hh-audit-page">
      <div className="hh-audit-toolbar" role="toolbar" aria-label="审计工具">
        <Button className="hh-btn" disabled={phase === 'loading'} onClick={() => void loadPreview(filters.to as string | undefined)}>
          只读清理预览
        </Button>
        {canManage ? (
          <Button type="primary" className="hh-btn" disabled={busy || phase === 'loading'} onClick={() => setConfirmOpen(true)}>
            调整留存策略
          </Button>
        ) : null}
        {preview ? (
          <span className="hh-audit-preview" role="status">
            可清 {preview.count} 条，冻结 {preview.frozen} 条，版本 {preview.version}，保留 {preview.days} 天（仅预览，不删除）
          </span>
        ) : null}
      </div>
      <HHList<AuditRow>
        title="审计中心"
        fields={AUDIT_FIELDS}
        rows={rows}
        total={total}
        page={page}
        size={size}
        loading={phase === 'loading'}
        unauthorized={phase === 'unauthorized'}
        error={phase === 'error' ? errorText : null}
        requestId={requestId}
        onRetry={() => void loadAudit({ page, size, filters })}
        actions={[{ id: 'view', label: '查看详情', scope: 'row' }]}
        onQuery={handleQuery}
        onOpen={handleOpen}
        emptyText="暂无审计中心数据"
      />
      {phase === 'empty' ? <HHStatus phase="empty" emptyText="暂无审计中心数据" onRetry={() => onRoute('audit')} /> : null}
      {detail ? (
        <HHDetail<AuditRow>
          title="审计详情"
          item={detail}
          fields={AUDIT_FIELDS}
          readOnly
          onClose={() => setDetail(null)}
        />
      ) : null}
      {confirmOpen ? (
        <HHConfirmDiff
          changes={changes}
          blocked={!canManage || busy}
          onConfirm={submitRetention}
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
