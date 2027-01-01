/**
 * TASK-V05 只读版本管理页（BC-015）。
 * 使用 React 19 + Ant Design Pro v6，复用 HH 列表/详情/历史/状态模板，
 * 只消费公开只读 DTO（API-076/077/078），不实现登记、发布、审批、改策略、豁免或回滚能力。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import HHDetail from '../../foundation/web/templates/HHDetail';
import HHHistory from '../../foundation/web/templates/HHHistory';
import HHList from '../../foundation/web/templates/HHList';
import HHStatus from '../../foundation/web/components/HHStatus';
import type { HistoryItem, TemplateField } from '../../foundation/web/schema/templateSchema';
import './version.css';

export type VersionStatus = 'MIXED' | 'UNVERIFIED' | 'ROLLED_BACK' | 'VERIFIED' | string;

export interface Target {
  app_id: string;
  env: string;
  baseline: string | null;
  owner_id: string;
  capabilities: string[];
  revision_id: string;
  status: VersionStatus;
  missing_declaration?: boolean;
}

export interface BuildResolved {
  key: string;
  value: string;
}

export interface Build {
  digest: string;
  revision_id: string;
  resolved: BuildResolved[];
  evidence_ref: string;
  built_at: string;
}

export interface Receipt {
  app_id: string;
  env: string;
  batch: string;
  digest: string;
  config_ver: string;
  migration: string;
  traffic: number;
  healthy: boolean | null;
  observed_at: string;
  evidence_ref?: string;
  mixed?: boolean;
}

export interface Upgrade {
  upgrade_id: string;
  status: string;
  decision: string;
  rule_id: string;
  owner_id: string;
  reason: string;
  target: string;
  affected: string[];
  deadline: string;
  evidence_ref: string;
  overdue?: boolean;
}

interface ListResponse {
  items: Target[];
  unknown: number;
  total: number;
  request_id: string;
}

interface DetailResponse {
  targets: Target[];
  builds: Build[];
  batches: Receipt[];
  confidence: string;
  request_id: string;
}

interface UpgradesResponse {
  items: Upgrade[];
  pending: number;
  total: number;
  request_id: string;
}

interface ApiErrorBody {
  code?: string;
  message?: string;
  request_id?: string;
  retryable?: boolean;
  error?: { code?: string; message?: string; request_id?: string; retryable?: boolean };
}

/** 查询上下文仅驻留内存，不写入 URL；页面只通过同源 GET 读取公开 DTO。 */
let memoryContext = 'ctx-a';

export function setVersionContext(next: string): void {
  memoryContext = next || 'ctx-a';
  if (typeof window !== 'undefined') {
    window.dispatchEvent(new Event('hh-version-context'));
  }
}

if (typeof window !== 'undefined') {
  (window as unknown as { __hhVersionApp?: unknown }).__hhVersionApp = {
    setContext: setVersionContext,
    getContext: () => memoryContext,
    navigate: (to: string) => navigate(to),
  };
}

class ApiError extends Error {
  status: number;
  code: string;
  requestId: string;

  constructor(status: number, body: ApiErrorBody, fallback: string) {
    const raw = body.error ?? body;
    super(raw.message || fallback);
    this.status = status;
    this.code = raw.code || 'HTTP_ERROR';
    this.requestId = raw.request_id || '';
  }
}

async function apiGet<T>(path: string, params: Record<string, string | number | boolean | undefined>): Promise<T> {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value === undefined || value === null || value === '') continue;
    search.set(key, String(value));
  }
  const url = search.toString() ? `${path}?${search.toString()}` : path;
  // 只读接口仅允许 GET；上下文头来自内存，不拼进 URL。
  const response = await fetch(url, {
    method: 'GET',
    credentials: 'same-origin',
    headers: { 'X-HH-Context': memoryContext },
  });
  let body: unknown = {};
  try {
    body = await response.json();
  } catch {
    body = {};
  }
  if (!response.ok) {
    throw new ApiError(response.status, body as ApiErrorBody, `请求失败（${response.status}）`);
  }
  return body as T;
}

function errorPhase(error: unknown): { denied: boolean; requestId: string; message: string } {
  if (error instanceof ApiError) {
    const denied = error.status === 401 || error.status === 403;
    return {
      denied,
      requestId: error.requestId,
      message: denied ? '无权访问，已隐藏正文内容。' : error.message || '版本查询失败，请重试',
    };
  }
  return { denied: false, requestId: '', message: '版本查询失败，请重试' };
}

function queryOf(locationKey: string): URLSearchParams {
  const index = locationKey.indexOf('?');
  return new URLSearchParams(index >= 0 ? locationKey.slice(index + 1) : '');
}

function pathOf(locationKey: string): string {
  return locationKey.split('?')[0] || '/versions';
}

function navigate(to: string): void {
  window.history.pushState({}, '', to);
  window.dispatchEvent(new Event('hh-route'));
}

function statusLabel(status: string): string {
  if (status === 'MIXED') return '混合 MIXED';
  if (status === 'UNVERIFIED') return '待核实 UNVERIFIED';
  if (status === 'ROLLED_BACK') return '回退 ROLLED_BACK';
  if (status === 'VERIFIED') return '已核对 VERIFIED';
  if (status === 'GRAYSCALE') return '灰度中 GRAYSCALE（不关单）';
  if (status === 'BLOCKED') return '已阻塞 BLOCKED';
  if (status === 'REOPENED') return '已重开 REOPENED';
  if (status === 'PENDING') return '待处理 PENDING';
  return status || '待核实';
}

function isMissingReceipt(batch: Receipt): boolean {
  return !batch.digest || !batch.observed_at || batch.healthy === null || batch.healthy === undefined;
}

function receiptState(batch: Receipt): { text: string; tone: 'warn' | 'danger' | 'neutral' } {
  if (isMissingReceipt(batch)) return { text: '待核实（回执缺失）', tone: 'warn' };
  if (batch.mixed) return { text: '混合批次·不关单', tone: 'danger' };
  if (batch.healthy === true) return { text: '在线', tone: 'neutral' };
  return { text: '异常', tone: 'danger' };
}

export interface HHVersionCompareProps {
  targets: Target[];
  builds: Build[];
  batches: Receipt[];
  stale?: boolean;
  onBatch: (id: string) => void;
}

/** CMP-014 三方核对：声明、构建实际值与在线批次等宽三栏，缺失回执标待核实且无任何写操作。 */
export function HHVersionCompare({ targets, builds, batches, stale = true, onBatch }: HHVersionCompareProps) {
  const [expanded, setExpanded] = useState<Record<string, boolean>>({});
  const toggleBatch = (batch: Receipt) => {
    setExpanded((current) => ({ ...current, [batch.batch]: !current[batch.batch] }));
    onBatch(batch.batch);
  };
  return (
    <section className="hh-version-compare" aria-label="版本三方核对" data-stale={stale ? 'true' : 'false'}>
      {stale ? (
        <div className="version-banner version-banner-warn" role="status" data-testid="stale-banner">
          声明、构建与在线批次存在缺失或混合项，相关条目已标待核实，不绘制成功状态。
        </div>
      ) : null}
      <div className="version-columns">
        <section className="version-panel" aria-label="声明" data-testid="column-targets">
          <h2>声明 · Targets</h2>
          {targets.length === 0 ? (
            <HHStatus phase="empty" emptyText="暂无声明数据" />
          ) : (
            targets.map((target) => (
              <article className="version-item" key={`${target.app_id}:${target.env}:${target.revision_id}`}>
                <div className="version-item-head">
                  <strong>{target.app_id} / {target.env}</strong>
                  <span className={`version-tag ${target.status === 'VERIFIED' ? '' : 'version-tag-warn'}`}>
                    {statusLabel(target.status)}
                  </span>
                </div>
                <dl className="version-kv">
                  <dt>目标版本</dt>
                  <dd data-testid="target-baseline">
                    {target.missing_declaration || !target.baseline ? '声明缺失（待核实）' : target.baseline}
                  </dd>
                  <dt>责任人</dt><dd>{target.owner_id}</dd>
                  <dt>能力</dt><dd>{(target.capabilities || []).join('、') || '—'}</dd>
                  <dt>修订</dt><dd>{target.revision_id}</dd>
                </dl>
              </article>
            ))
          )}
        </section>

        <section className="version-panel" aria-label="构建实际值" data-testid="column-builds">
          <h2>构建实际值 · Builds</h2>
          {builds.length === 0 ? (
            <HHStatus phase="empty" emptyText="暂无构建记录" />
          ) : (
            builds.map((build, index) => (
              <article className="version-item" key={`${build.revision_id}:${index}`}>
                <div className="version-item-head">
                  <strong>修订 {build.revision_id}</strong>
                  <span className="version-tag">构建记录</span>
                </div>
                <dl className="version-kv">
                  <dt>构建摘要</dt><dd className="version-digest">{build.digest || '缺失（待核实）'}</dd>
                  <dt>解析组合</dt>
                  <dd>
                    {(build.resolved || []).length === 0
                      ? '缺失（待核实）'
                      : build.resolved.map((entry) => `${entry.key}=${entry.value}`).join('；')}
                  </dd>
                  <dt>依据</dt><dd>{build.evidence_ref || '缺失（待核实）'}</dd>
                  <dt>构建时间</dt><dd>{build.built_at || '缺失（待核实）'}</dd>
                </dl>
              </article>
            ))
          )}
        </section>

        <section className="version-panel" aria-label="在线批次" data-testid="column-batches">
          <h2>在线批次 · Receipts</h2>
          {batches.length === 0 ? (
            <HHStatus phase="empty" emptyText="暂无在线批次回执" />
          ) : (
            <div className="version-table-wrap">
              <table className="version-batches">
                <thead>
                  <tr>
                    <th>批次</th>
                    <th>摘要/配置</th>
                    <th>迁移</th>
                    <th>流量</th>
                    <th>状态</th>
                    <th>时间</th>
                    <th>展开</th>
                  </tr>
                </thead>
                <tbody>
                  {batches.map((batch) => {
                    const state = receiptState(batch);
                    const open = Boolean(expanded[batch.batch]);
                    return (
                      <React.Fragment key={`${batch.batch}:${batch.config_ver}`}>
                        <tr data-testid={`batch-row-${batch.batch}`} data-mixed={batch.mixed ? 'true' : 'false'}>
                          <td>{batch.batch}</td>
                          <td className="version-cell-wrap">
                            {batch.digest ? batch.digest : '摘要缺失'} / {batch.config_ver || '配置缺失'}
                          </td>
                          <td>{batch.migration || '缺失'}</td>
                          <td>{batch.healthy === null || batch.healthy === undefined ? '未知' : `${batch.traffic}%`}</td>
                          <td><span className={`version-tag ${state.tone === 'warn' ? 'version-tag-warn' : state.tone === 'danger' ? 'version-tag-danger' : ''}`}>{state.text}</span></td>
                          <td>{batch.observed_at || '缺失（待核实）'}</td>
                          <td>
                            <button
                              type="button"
                              className="version-btn version-btn-small"
                              aria-expanded={open}
                              onClick={() => toggleBatch(batch)}
                            >
                              {open ? '收起' : '展开'}
                            </button>
                          </td>
                        </tr>
                        {open ? (
                          <tr className="version-batch-detail" data-testid={`batch-detail-${batch.batch}`}>
                            <td colSpan={7}>
                              <div className="version-batch-detail-grid">
                                <span>批次：{batch.batch}</span>
                                <span>应用/环境：{batch.app_id} / {batch.env}</span>
                                <span>配置版本：{batch.config_ver || '缺失（待核实）'}</span>
                                <span>迁移：{batch.migration || '缺失（待核实）'}</span>
                                <span>流量：{batch.healthy === null || batch.healthy === undefined ? '未知（待核实）' : `${batch.traffic}%`}</span>
                                <span>依据：{batch.evidence_ref || '缺失（待核实）'}</span>
                                <span>混合声明：{batch.mixed ? '是（不关单）' : '否'}</span>
                                <span>回执状态：{state.text}</span>
                              </div>
                              <button
                                type="button"
                                className="version-btn version-btn-small"
                                onClick={() => onBatch(`track:${batch.batch}`)}
                              >
                                查看升级跟踪
                              </button>
                            </td>
                          </tr>
                        ) : null}
                      </React.Fragment>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
        </section>
      </div>
    </section>
  );
}

const LIST_FIELDS: TemplateField[] = [
  { name: 'app_id', label: '应用', type: 'text', queryable: false, editable: false, width: 90 },
  { name: 'env', label: '环境', type: 'text', queryable: false, editable: false, width: 80 },
  { name: 'baselineText', label: '目标基线', type: 'text', queryable: false, editable: false, width: 140 },
  { name: 'owner_id', label: '责任人', type: 'text', queryable: false, editable: false, width: 110 },
  { name: 'capabilitiesText', label: '能力', type: 'text', queryable: false, editable: false, width: 200 },
  { name: 'statusText', label: '状态', type: 'text', queryable: false, editable: false, width: 170 },
  { name: 'oldInstanceText', label: '旧实例标记', type: 'text', queryable: false, editable: false, width: 110 },
];

const UPGRADE_FIELDS: TemplateField[] = [
  { name: 'upgrade_id', label: '升级任务', type: 'text', queryable: false, editable: false, width: 100 },
  { name: 'statusText', label: '状态', type: 'text', queryable: false, editable: false, width: 190 },
  { name: 'owner_id', label: '责任人', type: 'text', queryable: false, editable: false, width: 90 },
  { name: 'rule_id', label: '规则', type: 'text', queryable: false, editable: false, width: 110 },
  { name: 'deadline', label: '期限', type: 'text', queryable: false, editable: false, width: 190 },
  { name: 'reason', label: '阻断原因', type: 'text', queryable: false, editable: false, width: 220 },
  { name: 'target', label: '目标', type: 'text', queryable: false, editable: false, width: 80 },
  { name: 'affectedText', label: '验证/影响能力', type: 'text', queryable: false, editable: false, width: 160 },
  { name: 'evidence_ref', label: '依据', type: 'text', queryable: false, editable: false, width: 100 },
];

const EVIDENCE_FIELDS: TemplateField[] = [
  { name: 'app_env', label: '应用 / 环境', type: 'text', queryable: false, editable: false },
  { name: 'confidence', label: '置信状态', type: 'text', queryable: false, editable: false },
  { name: 'request_id', label: '请求编号', type: 'text', queryable: false, editable: false },
  { name: 'targets_summary', label: '声明摘要', type: 'textarea', queryable: false, editable: false },
  { name: 'builds_summary', label: '构建摘要', type: 'textarea', queryable: false, editable: false },
  { name: 'batches_summary', label: '在线批次摘要', type: 'textarea', queryable: false, editable: false },
];

const UPGRADE_DETAIL_FIELDS: TemplateField[] = [
  { name: 'upgrade_id', label: '升级任务', type: 'text', queryable: false, editable: false },
  { name: 'statusText', label: '状态', type: 'text', queryable: false, editable: false },
  { name: 'decision', label: '判定', type: 'text', queryable: false, editable: false },
  { name: 'rule_id', label: '规则', type: 'text', queryable: false, editable: false },
  { name: 'owner_id', label: '责任人', type: 'text', queryable: false, editable: false },
  { name: 'target', label: '目标', type: 'text', queryable: false, editable: false },
  { name: 'deadline', label: '期限', type: 'text', queryable: false, editable: false },
  { name: 'reason', label: '阻断原因', type: 'textarea', queryable: false, editable: false },
  { name: 'affectedText', label: '影响能力 / 验证', type: 'textarea', queryable: false, editable: false },
  { name: 'evidence_ref', label: '依据', type: 'text', queryable: false, editable: false },
];

function FilterField({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="version-field">
      <span>{label}</span>
      {children}
    </label>
  );
}

function ListPage({ locationKey, reloadToken }: { locationKey: string; reloadToken: number }) {
  const query = useMemo(() => queryOf(locationKey), [locationKey]);
  const [draft, setDraft] = useState({
    app_id: query.get('app_id') || '',
    env: query.get('env') || '',
    owner_id: query.get('owner_id') || '',
    capability: query.get('capability') || '',
    status: query.get('status') || '',
  });
  useEffect(() => {
    const nextQuery = queryOf(locationKey);
    setDraft({
      app_id: nextQuery.get('app_id') || '',
      env: nextQuery.get('env') || '',
      owner_id: nextQuery.get('owner_id') || '',
      capability: nextQuery.get('capability') || '',
      status: nextQuery.get('status') || '',
    });
  }, [locationKey]);

  const [phase, setPhase] = useState<'loading' | 'ready' | 'empty' | 'denied' | 'error'>('loading');
  const [rows, setRows] = useState<Array<Record<string, unknown>>>([]);
  const [meta, setMeta] = useState({ total: 0, unknown: 0, requestId: '' });
  const [errorText, setErrorText] = useState('');
  const [retryTick, setRetryTick] = useState(0);
  const seqRef = useRef(0);

  useEffect(() => {
    const seq = ++seqRef.current;
    setPhase('loading');
    const params = queryOf(locationKey);
    const request = {
      app_id: params.get('app_id') || undefined,
      env: params.get('env') || undefined,
      owner_id: params.get('owner_id') || undefined,
      capability: params.get('capability') || undefined,
      status: params.get('status') || undefined,
      page: 1,
      size: 20,
    };
    apiGet<ListResponse>('/v1/versions', request)
      .then((data) => {
        if (seq !== seqRef.current) return; // 迟到响应直接丢弃
        const mapped = (data.items || []).map((item) => ({
          id: `${item.app_id}:${item.env}`,
          app_id: item.app_id,
          env: item.env,
          baselineText: item.missing_declaration || !item.baseline ? '声明缺失（待核实）' : item.baseline,
          owner_id: item.owner_id,
          capabilitiesText: (item.capabilities || []).join('、') || '—',
          statusText: statusLabel(item.status) + (item.missing_declaration ? ' · 声明缺失' : ''),
          oldInstanceText: item.status === 'ROLLED_BACK' ? '旧实例' : '—',
          _raw: item,
        }));
        setRows(mapped);
        setMeta({ total: data.total ?? mapped.length, unknown: data.unknown ?? 0, requestId: data.request_id || '' });
        setPhase(mapped.length === 0 ? 'empty' : 'ready');
      })
      .catch((error: unknown) => {
        if (seq !== seqRef.current) return;
        const info = errorPhase(error);
        setRows([]);
        setMeta({ total: 0, unknown: 0, requestId: info.requestId });
        setErrorText(info.message);
        setPhase(info.denied ? 'denied' : 'error');
      });
  }, [locationKey, reloadToken, retryTick]);

  const applyFilters = (event: React.FormEvent) => {
    event.preventDefault();
    if (draft.status === 'OVERDUE') {
      const next = new URLSearchParams();
      next.set('overdue', 'true');
      if (draft.app_id) next.set('app_id', draft.app_id);
      if (draft.env) next.set('env', draft.env);
      navigate(`/versions/upgrades?${next.toString()}`);
      return;
    }
    const next = new URLSearchParams();
    for (const key of ['app_id', 'env', 'owner_id', 'capability', 'status'] as const) {
      const value = draft[key].trim();
      if (value) next.set(key, value);
    }
    navigate(next.toString() ? `/versions?${next.toString()}` : '/versions');
  };

  const resetFilters = () => {
    setDraft({ app_id: '', env: '', owner_id: '', capability: '', status: '' });
    navigate('/versions');
  };

  const openDetail = (id: string) => {
    const row = rows.find((item) => item.id === id);
    const raw = row?._raw as Target | undefined;
    if (!raw) return;
    const params = new URLSearchParams({ app_id: raw.app_id, env: raw.env });
    navigate(`/versions/detail?${params.toString()}`);
  };

  return (
    <section className="version-page" aria-label="接入清单">
      <header className="version-page-head">
        <div>
          <p className="version-eyebrow">PAGE-023 · BC-015 版本中心</p>
          <h1>接入清单</h1>
          <p className="version-subtitle">只读查询声明目标基线与在线批次，不提供任何写操作。</p>
        </div>
        <div className="version-head-actions">
          <a className="version-btn" href="/versions/upgrades" onClick={(event) => { event.preventDefault(); navigate('/versions/upgrades'); }}>
            升级跟踪
          </a>
        </div>
      </header>

      <form className="version-filters" role="search" aria-label="接入清单筛选" onSubmit={applyFilters}>
        <FilterField label="应用">
          <input aria-label="应用 app_id" name="app_id" value={draft.app_id} placeholder="如 A" onChange={(event) => setDraft({ ...draft, app_id: event.target.value })} />
        </FilterField>
        <FilterField label="环境">
          <select aria-label="环境 env" name="env" value={draft.env} onChange={(event) => setDraft({ ...draft, env: event.target.value })}>
            <option value="">全部环境</option>
            <option value="test">test</option>
            <option value="prod">prod</option>
          </select>
        </FilterField>
        <FilterField label="责任人">
          <input aria-label="责任人 owner_id" name="owner_id" value={draft.owner_id} placeholder="如 team1" onChange={(event) => setDraft({ ...draft, owner_id: event.target.value })} />
        </FilterField>
        <FilterField label="能力">
          <select aria-label="能力 capability" name="capability" value={draft.capability} onChange={(event) => setDraft({ ...draft, capability: event.target.value })}>
            <option value="">全部能力</option>
            <option value="messages.bulk">messages.bulk</option>
            <option value="files.read">files.read</option>
          </select>
        </FilterField>
        <FilterField label="状态">
          <select aria-label="状态 status" name="status" value={draft.status} onChange={(event) => setDraft({ ...draft, status: event.target.value })}>
            <option value="">全部状态</option>
            <option value="MIXED">混合 MIXED</option>
            <option value="UNVERIFIED">待核实 UNVERIFIED</option>
            <option value="ROLLED_BACK">回退 ROLLED_BACK</option>
            <option value="OVERDUE">逾期（升级跟踪）</option>
          </select>
        </FilterField>
        <div className="version-filter-actions">
          <button type="submit" className="version-btn version-btn-primary">查询</button>
          <button type="button" className="version-btn" onClick={resetFilters}>重置</button>
        </div>
      </form>

      <div className="version-summary" data-testid="list-summary" aria-live="polite">
        <span>应用环境总数：{meta.total}</span>
        <span>未知/缺失声明：{meta.unknown}</span>
        <span>请求编号：{meta.requestId || '—'}</span>
        {meta.unknown > 0 ? <span className="version-tag version-tag-warn">存在未知项，待核实</span> : null}
      </div>

      <div className="version-list-surface" aria-busy={phase === 'loading'}>
        {phase === 'denied' ? (
          <HHStatus phase="unauthorized" requestId={meta.requestId} />
        ) : phase === 'error' ? (
          <HHStatus phase="error" requestId={meta.requestId} errorText={errorText} onRetry={() => setRetryTick((value) => value + 1)} />
        ) : (
          <HHList<Record<string, unknown>>
            fields={LIST_FIELDS}
            rows={rows}
            total={meta.total}
            size={20}
            loading={phase === 'loading'}
            error={null}
            requestId={meta.requestId}
            onQuery={() => undefined}
            onOpen={openDetail}
            actions={[]}
            title="接入清单"
            emptyText="暂无接入清单数据"
          />
        )}
      </div>
      {phase === 'loading' ? <div className="version-loading-hint" role="status">加载中…</div> : null}
    </section>
  );
}

function DetailPage({ locationKey, reloadToken }: { locationKey: string; reloadToken: number }) {
  const params = useMemo(() => queryOf(locationKey), [locationKey]);
  const appId = params.get('app_id') || '';
  const env = params.get('env') || '';
  const [phase, setPhase] = useState<'loading' | 'ready' | 'empty' | 'denied' | 'error'>('loading');
  const [data, setData] = useState<DetailResponse | null>(null);
  const [requestId, setRequestId] = useState('');
  const [errorText, setErrorText] = useState('');
  const [showEvidence, setShowEvidence] = useState(false);
  const [expandedBatch, setExpandedBatch] = useState('');
  const [retryTick, setRetryTick] = useState(0);
  const evidenceButtonRef = useRef<HTMLButtonElement>(null);
  const seqRef = useRef(0);

  useEffect(() => {
    const seq = ++seqRef.current;
    setPhase('loading');
    setExpandedBatch('');
    apiGet<DetailResponse>('/v1/versions/detail', { app_id: appId, env })
      .then((response) => {
        if (seq !== seqRef.current) return;
        setData(response);
        setRequestId(response.request_id || '');
        const empty = !(response.targets || []).length && !(response.builds || []).length && !(response.batches || []).length;
        setPhase(empty ? 'empty' : 'ready');
      })
      .catch((error: unknown) => {
        if (seq !== seqRef.current) return;
        const info = errorPhase(error);
        setData(null); // 拒绝时清空正文，不保留旧数据
        setRequestId(info.requestId);
        setErrorText(info.message);
        setPhase(info.denied ? 'denied' : 'error');
      });
  }, [appId, env, reloadToken, retryTick]);

  const goUpgrades = (batch?: string) => {
    const next = new URLSearchParams();
    if (appId) next.set('app_id', appId);
    if (env) next.set('env', env);
    if (batch) next.set('batch', batch);
    navigate(`/versions/upgrades?${next.toString()}`);
  };

  const handleBatch = (id: string) => {
    if (id.startsWith('track:')) {
      goUpgrades(id.slice('track:'.length));
      return;
    }
    setExpandedBatch(id);
  };

  const evidenceItem = data ? {
    id: 'evidence',
    app_env: `${appId} / ${env}`,
    confidence: statusLabel(data.confidence),
    request_id: requestId,
    targets_summary: (data.targets || []).map((t) => `${t.app_id}/${t.env} 基线=${t.missing_declaration || !t.baseline ? '声明缺失' : t.baseline} 责任=${t.owner_id} 能力=${(t.capabilities || []).join(',')} 状态=${t.status}`).join('；') || '无',
    builds_summary: (data.builds || []).map((b) => `修订=${b.revision_id} 摘要=${b.digest || '缺失'} 依据=${b.evidence_ref || '缺失'}`).join('；') || '无',
    batches_summary: (data.batches || []).map((b) => `${b.batch} 状态=${receiptState(b).text} 流量=${b.traffic} 迁移=${b.migration || '缺失'} 时间=${b.observed_at || '缺失'}`).join('；') || '无',
  } : null;

  return (
    <section className="version-page" aria-label="版本详情">
      <header className="version-page-head">
        <div>
          <p className="version-eyebrow">PAGE-024 · 三方核对</p>
          <h1>版本详情 · {appId || '未选择'} / {env || '未选择'}</h1>
          <p className="version-subtitle">并列核对声明目标、构建实际值与在线批次；缺失回执标待核实，混合批次不关单。</p>
        </div>
        <div className="version-head-actions">
          <a className="version-btn" href="/versions" onClick={(event) => { event.preventDefault(); navigate('/versions'); }}>返回接入清单</a>
          <button ref={evidenceButtonRef} type="button" className="version-btn" onClick={() => setShowEvidence(true)} disabled={!data}>查看脱敏依据</button>
          <button type="button" className="version-btn version-btn-primary" onClick={() => goUpgrades()}>升级跟踪</button>
        </div>
      </header>

      <div className="version-summary" data-testid="detail-summary" aria-live="polite">
        <span>置信状态：{data ? statusLabel(data.confidence) : phase === 'loading' ? '加载中…' : '—'}</span>
        <span>请求编号：{requestId || '—'}</span>
        {expandedBatch ? <span>已展开批次：{expandedBatch}</span> : null}
      </div>

      {phase === 'loading' ? <HHStatus phase="loading" /> : null}
      {phase === 'denied' ? <HHStatus phase="unauthorized" requestId={requestId} /> : null}
      {phase === 'error' ? <HHStatus phase="error" requestId={requestId} errorText={errorText} onRetry={() => setRetryTick((value) => value + 1)} /> : null}
      {phase === 'empty' ? <HHStatus phase="empty" emptyText="暂无版本详情数据" onRetry={() => navigate(locationKey)} /> : null}
      {phase === 'ready' && data ? (
        <>
          <HHVersionCompare
            targets={data.targets || []}
            builds={data.builds || []}
            batches={data.batches || []}
            stale={data.confidence !== 'VERIFIED' || (data.batches || []).some(isMissingReceipt)}
            onBatch={handleBatch}
          />
          <HHDetail<Record<string, unknown>>
            item={showEvidence ? evidenceItem : null}
            fields={EVIDENCE_FIELDS}
            readOnly
            open={showEvidence}
            title="脱敏依据"
            onClose={() => {
              setShowEvidence(false);
              evidenceButtonRef.current?.focus();
            }}
          />
        </>
      ) : null}
    </section>
  );
}

function UpgradesPage({ locationKey, reloadToken }: { locationKey: string; reloadToken: number }) {
  const query = useMemo(() => queryOf(locationKey), [locationKey]);
  const initial = {
    app_id: query.get('app_id') || 'A',
    env: query.get('env') || 'test',
    status: query.get('status') || '',
    overdue: query.get('overdue') || '',
  };
  const [draft, setDraft] = useState(initial);
  useEffect(() => {
    const next = queryOf(locationKey);
    setDraft({
      app_id: next.get('app_id') || 'A',
      env: next.get('env') || 'test',
      status: next.get('status') || '',
      overdue: next.get('overdue') || '',
    });
  }, [locationKey]);

  const [phase, setPhase] = useState<'loading' | 'ready' | 'empty' | 'denied' | 'error'>('loading');
  const [rows, setRows] = useState<Array<Record<string, unknown>>>([]);
  const [rawById, setRawById] = useState<Record<string, Upgrade>>({});
  const [meta, setMeta] = useState({ total: 0, pending: 0, requestId: '' });
  const [errorText, setErrorText] = useState('');
  const [drawerItem, setDrawerItem] = useState<Record<string, unknown> | null>(null);
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [retryTick, setRetryTick] = useState(0);
  const seqRef = useRef(0);
  const historySeq = useRef(0);

  useEffect(() => {
    const seq = ++seqRef.current;
    setPhase('loading');
    const params = queryOf(locationKey);
    const appId = params.get('app_id') || 'A';
    const env = params.get('env') || 'test';
    const status = params.get('status') || undefined;
    const overdueRaw = params.get('overdue');
    const overdue = overdueRaw === 'true' ? true : undefined;
    apiGet<UpgradesResponse>('/v1/versions/upgrades', { app_id: appId, env, status, overdue, page: 1, size: 20 })
      .then((response) => {
        if (seq !== seqRef.current) return;
        const byId: Record<string, Upgrade> = {};
        const mapped = (response.items || []).map((item) => {
          byId[item.upgrade_id] = item;
          return {
            id: item.upgrade_id,
            upgrade_id: item.upgrade_id,
            statusText: statusLabel(item.status),
            decision: item.decision,
            rule_id: item.rule_id,
            owner_id: item.owner_id,
            deadline: `${item.deadline}${item.overdue ? '（已逾期）' : ''}`,
            reason: item.reason,
            target: item.target,
            affectedText: (item.affected || []).join('、') || '—',
            evidence_ref: item.evidence_ref,
            overdueText: item.overdue ? '逾期' : '未逾期',
            _raw: item,
          };
        });
        setRows(mapped);
        setRawById(byId);
        setMeta({ total: response.total ?? mapped.length, pending: response.pending ?? 0, requestId: response.request_id || '' });
        setPhase(mapped.length === 0 ? 'empty' : 'ready');
        const hseq = ++historySeq.current;
        setHistory((events) => [
          ...events,
          {
            id: `query-${hseq}`,
            seq: hseq,
            label: `只读查询 app_id=${appId} env=${env} status=${status || 'ALL'} overdue=${overdue ? 'true' : 'false'}`,
            at: `请求 ${response.request_id || '—'}`,
          },
        ]);
      })
      .catch((error: unknown) => {
        if (seq !== seqRef.current) return;
        const info = errorPhase(error);
        setRows([]);
        setRawById({});
        setMeta({ total: 0, pending: 0, requestId: info.requestId });
        setErrorText(info.message);
        setPhase(info.denied ? 'denied' : 'error');
      });
  }, [locationKey, reloadToken, retryTick]);

  const applyFilters = (event: React.FormEvent) => {
    event.preventDefault();
    const next = new URLSearchParams();
    if (draft.app_id.trim()) next.set('app_id', draft.app_id.trim());
    if (draft.env.trim()) next.set('env', draft.env.trim());
    if (draft.status) next.set('status', draft.status);
    if (draft.overdue === 'true') next.set('overdue', 'true');
    navigate(next.toString() ? `/versions/upgrades?${next.toString()}` : '/versions/upgrades');
  };

  const openDetail = (id: string) => {
    const raw = rawById[id];
    if (!raw) return;
    setDrawerItem({
      id: raw.upgrade_id,
      upgrade_id: raw.upgrade_id,
      statusText: statusLabel(raw.status),
      decision: raw.decision,
      rule_id: raw.rule_id,
      owner_id: raw.owner_id,
      target: raw.target,
      deadline: `${raw.deadline}${raw.overdue ? '（已逾期）' : ''}`,
      reason: raw.reason,
      affectedText: (raw.affected || []).join('、') || '—',
      evidence_ref: raw.evidence_ref,
    });
  };

  return (
    <section className="version-page" aria-label="升级跟踪">
      <header className="version-page-head">
        <div>
          <p className="version-eyebrow">PAGE-025 · 升级跟踪</p>
          <h1>升级跟踪</h1>
          <p className="version-subtitle">只读筛选升级任务；灰度中不关单，逾期按服务端时钟判定，查询身份无写入口。</p>
        </div>
        <div className="version-head-actions">
          <a className="version-btn" href="/versions" onClick={(event) => { event.preventDefault(); navigate('/versions'); }}>返回接入清单</a>
        </div>
      </header>

      <form className="version-filters" role="search" aria-label="升级跟踪筛选" onSubmit={applyFilters}>
        <FilterField label="应用">
          <input aria-label="升级应用 app_id" name="app_id" value={draft.app_id} onChange={(event) => setDraft({ ...draft, app_id: event.target.value })} />
        </FilterField>
        <FilterField label="环境">
          <select aria-label="升级环境 env" name="env" value={draft.env} onChange={(event) => setDraft({ ...draft, env: event.target.value })}>
            <option value="test">test</option>
            <option value="prod">prod</option>
          </select>
        </FilterField>
        <FilterField label="状态">
          <select aria-label="升级状态 status" name="status" value={draft.status} onChange={(event) => setDraft({ ...draft, status: event.target.value })}>
            <option value="">全部状态</option>
            <option value="BLOCKED">已阻塞 BLOCKED</option>
            <option value="GRAYSCALE">灰度中 GRAYSCALE</option>
            <option value="REOPENED">已重开 REOPENED</option>
          </select>
        </FilterField>
        <FilterField label="逾期">
          <select aria-label="逾期筛选 overdue" name="overdue" value={draft.overdue} onChange={(event) => setDraft({ ...draft, overdue: event.target.value })}>
            <option value="">全部</option>
            <option value="true">仅逾期</option>
          </select>
        </FilterField>
        <div className="version-filter-actions">
          <button type="submit" className="version-btn version-btn-primary">查询</button>
          <button type="button" className="version-btn" onClick={() => { setDraft({ app_id: 'A', env: 'test', status: '', overdue: '' }); navigate('/versions/upgrades'); }}>重置</button>
        </div>
      </form>

      <div className="version-summary" data-testid="upgrade-summary" aria-live="polite">
        <span>升级任务总数：{meta.total}</span>
        <span>待关闭 pending：{meta.pending}</span>
        <span>请求编号：{meta.requestId || '—'}</span>
        <span className="version-tag">只读查询</span>
      </div>

      <div className="version-list-surface" aria-busy={phase === 'loading'}>
        {phase === 'denied' ? (
          <HHStatus phase="unauthorized" requestId={meta.requestId} />
        ) : phase === 'error' ? (
          <HHStatus phase="error" requestId={meta.requestId} errorText={errorText} onRetry={() => setRetryTick((value) => value + 1)} />
        ) : (
          <HHList<Record<string, unknown>>
            fields={UPGRADE_FIELDS}
            rows={rows}
            total={meta.total}
            size={20}
            loading={phase === 'loading'}
            error={null}
            requestId={meta.requestId}
            onQuery={() => undefined}
            onOpen={openDetail}
            actions={[]}
            title="升级跟踪"
            emptyText="暂无升级跟踪数据"
          />
        )}
      </div>
      {phase === 'loading' ? <div className="version-loading-hint" role="status">加载中…</div> : null}

      <section className="version-history-block" aria-label="只读查询历史">
        <HHHistory events={history} onInspect={() => undefined} title="只读查询历史" />
      </section>

      <HHDetail<Record<string, unknown>>
        item={drawerItem}
        fields={UPGRADE_DETAIL_FIELDS}
        readOnly
        open={drawerItem !== null}
        title="升级任务详情"
        onClose={() => setDrawerItem(null)}
      />
    </section>
  );
}

export default function VersionManagementApp() {
  const [locationKey, setLocationKey] = useState(() => (typeof window !== 'undefined' ? `${window.location.pathname}${window.location.search}` : '/versions'));
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    const sync = () => setLocationKey(`${window.location.pathname}${window.location.search}`);
    const contextChanged = () => {
      setReloadToken((value) => value + 1);
    };
    window.addEventListener('popstate', sync);
    window.addEventListener('hh-route', sync);
    window.addEventListener('hh-version-context', contextChanged);
    // 拦截普通站内链接，统一走 history 路由保持只读页面无刷新。
    const clickHandler = (event: MouseEvent) => {
      const anchor = (event.target as HTMLElement | null)?.closest?.('a[href]') as HTMLAnchorElement | null;
      if (!anchor || anchor.target === '_blank' || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      const href = anchor.getAttribute('href') || '';
      if (!href.startsWith('/')) return;
      event.preventDefault();
      navigate(href);
    };
    document.addEventListener('click', clickHandler);
    return () => {
      window.removeEventListener('popstate', sync);
      window.removeEventListener('hh-route', sync);
      window.removeEventListener('hh-version-context', contextChanged);
      document.removeEventListener('click', clickHandler);
    };
  }, []);

  const path = pathOf(locationKey);
  const current = path === '/versions/detail' ? 'detail' : path === '/versions/upgrades' ? 'upgrades' : 'list';
  return (
    <div className="version-shell">
      <header className="version-topbar">
        <a className="version-brand" href="/versions" onClick={(event) => { event.preventDefault(); navigate('/versions'); }}>
          <span className="version-brand-mark" aria-hidden="true">HH</span>
          <span>HH Framework · 版本中心</span>
        </a>
        <nav className="version-nav" aria-label="版本管理导航">
          <a className={current === 'list' ? 'active' : ''} href="/versions" aria-current={current === 'list' ? 'page' : undefined}>接入清单</a>
          <a className={current === 'detail' ? 'active' : ''} href="/versions/detail?app_id=A&env=test" aria-current={current === 'detail' ? 'page' : undefined}>版本详情</a>
          <a className={current === 'upgrades' ? 'active' : ''} href="/versions/upgrades" aria-current={current === 'upgrades' ? 'page' : undefined}>升级跟踪</a>
        </nav>
        <span className="version-readonly-badge">只读视图</span>
      </header>
      <main className="version-main">
        {current === 'detail'
          ? <DetailPage locationKey={locationKey} reloadToken={reloadToken} />
          : current === 'upgrades'
            ? <UpgradesPage locationKey={locationKey} reloadToken={reloadToken} />
            : <ListPage locationKey={locationKey} reloadToken={reloadToken} />}
      </main>
    </div>
  );
}
