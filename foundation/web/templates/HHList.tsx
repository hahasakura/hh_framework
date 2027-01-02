/**
 * HHList（CMP-006）：基于 ProTable 与 U04 HHForm 封装的受控列表模板。
 * 同一份 TemplateField 生成查询栏、列表列和操作区；查询切换回到第一页，
 * 空态、无权、失败分开；旧请求按序号丢弃，操作按标识白名单校验。
 */
import React, { useMemo, useRef, useState } from 'react';
import { Button } from 'antd';
import { ProTable, type ProColumns } from '@ant-design/pro-components';
import HHForm from '../components/HHForm';
import HHStatus from '../components/HHStatus';
import { toQueryFormFields } from '../schema/templateSchema';
import {
  DEFAULT_ALLOWED_ACTION_IDS,
  TemplateConfigError,
  assertValidTemplateConfig,
  createRequestGuard,
  normalizeQuery,
  queryFields,
  queryWithFilters,
  queryWithPage,
  resetQuery,
  resolveListPhase,
  validateActions,
  type ActionDef,
  type Query,
  type TemplateField,
  type Values,
} from '../schema/templateSchema';
import { isRegisteredTemplateComponent, resolveTemplateComponent } from './componentRegistry';
import './template.css';

export interface HHListProps<T extends { id: string }> {
  /** 同一份字段定义同时用于查询表单与列表列。 */
  fields: TemplateField[];
  rows: T[];
  total: number;
  size?: number;
  page?: number;
  /** 外部加载态；为 true 且无数据时显示加载状态区。 */
  loading?: boolean;
  /** 无权时只显示隐藏提示，不渲染工具栏与任何行数据。 */
  unauthorized?: boolean;
  /** 失败文案（检查器裁剪到 200 字）；为空表示无失败。 */
  error?: string | null;
  requestId?: string;
  onRetry?: () => void;
  /** 工具栏与行内操作配置；未登记标识会被拒绝。 */
  actions?: ActionDef[];
  allowedActionIds?: readonly string[];
  /** 查询事件，可由页面返回 Promise 以便回传耗时；迟到结果由内部守卫丢弃。 */
  onQuery: (q: Query) => void | Promise<unknown>;
  /** 打开详情。 */
  onOpen: (id: string) => void;
  /** 合法操作回调；写入类回调可返回 Promise 以防连点。 */
  onAction?: (actionId: string, rowId?: string) => void | Promise<void>;
  title?: string;
  emptyText?: string;
}

function displayCell(field: TemplateField, value: unknown): string {
  if (value === undefined || value === null || value === '') return '—';
  if (field.type === 'select' && field.options) {
    const matched = field.options.find((option) => option.value === String(value));
    if (matched) return matched.label;
  }
  return String(value);
}

export default function HHList<T extends { id: string }>(props: HHListProps<T>) {
  const {
    fields,
    rows = [],
    total = 0,
    size = 20,
    page = 1,
    loading = false,
    unauthorized = false,
    error = null,
    requestId,
    onRetry,
    actions = [],
    allowedActionIds = DEFAULT_ALLOWED_ACTION_IDS,
    onQuery,
    onOpen,
    onAction,
    title = '数据列表',
    emptyText = '暂无数据',
  } = props;

  // 非数组字段配置在运行期同样按配置错误拒绝，避免初始化查询状态时抛错
  const safeFields = Array.isArray(fields) ? fields : [];

  // 配置错误直接拒绝渲染，避免未登记组件或错误类型进入页面
  const schemaError = useMemo(() => {
    try {
      assertValidTemplateConfig(fields, isRegisteredTemplateComponent);
      return '';
    } catch (failure) {
      return failure instanceof TemplateConfigError ? failure.message : '模板配置无效';
    }
  }, [fields]);

  const [query, setQuery] = useState<Query>(() => normalizeQuery(safeFields, { page, size, filters: {} }));
  const [formKey, setFormKey] = useState(0);
  const [pendingTicket, setPendingTicket] = useState<number | null>(null);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const requestGuard = useRef(createRequestGuard());
  const actionLocks = useRef<Set<string>>(new Set());

  const validation = useMemo(() => validateActions(actions, allowedActionIds), [actions, allowedActionIds]);
  const safeRows = Array.isArray(rows) ? rows : [];
  const phase = resolveListPhase({ loading, unauthorized, error, rowCount: safeRows.length });

  const issueQuery = (nextQuery: Query) => {
    const ticket = requestGuard.current.next();
    setPendingTicket(ticket);
    let result: void | Promise<unknown>;
    try {
      result = onQuery(nextQuery);
    } catch {
      requestGuard.current.accept(ticket, () => setPendingTicket(null));
      return;
    }
    if (result && typeof (result as Promise<unknown>).then === 'function') {
      Promise.resolve(result)
        .catch(() => undefined)
        .finally(() => {
          // 仅最新请求可以清理忙碌标记，旧请求晚到直接丢弃
          requestGuard.current.accept(ticket, () => setPendingTicket(null));
        });
    } else {
      requestGuard.current.accept(ticket, () => setPendingTicket(null));
    }
  };

  const handleSearch = (values: Values) => {
    const nextQuery = queryWithFilters(safeFields, query, values);
    setQuery(nextQuery);
    issueQuery(nextQuery);
  };

  const handleReset = () => {
    const nextQuery = resetQuery(safeFields, query.size);
    setQuery(nextQuery);
    setFormKey((value) => value + 1);
    issueQuery(nextQuery);
  };

  const handlePageChange = (nextPage: number) => {
    const nextQuery = queryWithPage(safeFields, query, nextPage);
    setQuery(nextQuery);
    issueQuery(nextQuery);
  };

  const handleAction = (action: ActionDef, rowId?: string) => {
    if (action.disabled || !onAction) return;
    const lockKey = `${action.id}:${rowId ?? 'toolbar'}`;
    if (actionLocks.current.has(lockKey)) return;
    actionLocks.current.add(lockKey);
    setBusyAction(lockKey);
    let result: void | Promise<void>;
    try {
      result = onAction(action.id, rowId);
    } catch {
      actionLocks.current.delete(lockKey);
      setBusyAction(null);
      return;
    }
    if (result && typeof (result as Promise<void>).then === 'function') {
      Promise.resolve(result)
        .catch(() => undefined)
        .finally(() => {
          actionLocks.current.delete(lockKey);
          setBusyAction((current) => (current === lockKey ? null : current));
        });
    } else {
      // 同步回调也保留一个事件循环的锁，阻止同一帧双击重复触发
      setTimeout(() => {
        actionLocks.current.delete(lockKey);
        setBusyAction((current) => (current === lockKey ? null : current));
      }, 0);
    }
  };

  // onAction 变化时重建列，避免行内操作按钮持有旧回调
  const columns = useMemo<ProColumns<T>[]>(() => {
    if (schemaError) return [];
    const listFields = safeFields.filter((field) => field.listable !== false);
    const derived: ProColumns<T>[] = listFields.map((field) => ({
      title: field.label,
      dataIndex: field.name,
      key: field.name,
      width: field.width,
      render: (_value: unknown, record: T) => {
        const raw = (record as unknown as Record<string, unknown>)[field.name];
        if (field.component) {
          const Component = resolveTemplateComponent(field.component);
          if (!Component) {
            return <span className="hh-template-rejected" role="alert">扩展组件未注册，已拒绝渲染</span>;
          }
          return <Component {...(field.componentProps ?? {})} value={raw} record={record} />;
        }
        // 敏感字段不在列表回显原值
        const text = field.sensitive ? '••••••' : displayCell(field, raw);
        return (
          <span className="hh-cell-text" data-word-wrap="anywhere">
            {text}
          </span>
        );
      },
    }));
    if (derived.length === 0) {
      derived.push({ title: '标识', dataIndex: 'id', key: 'id' });
    }
    const rowActions = validation.valid.filter((action) => action.scope !== 'toolbar');
    derived.push({
      title: '操作',
      key: '__actions',
      width: 180,
      render: (_value: unknown, record: T) => {
        const openKey = `open:${record.id}`;
        return (
          <div className="hh-row-actions">
            <Button
              className="hh-btn"
              size="small"
              loading={busyAction === openKey}
              onClick={() => onOpen(record.id)}
            >
              查看
            </Button>
            {rowActions.map((action) => {
              const lockKey = `${action.id}:${record.id}`;
              return (
                <Button
                  key={`${record.id}:${action.id}`}
                  className={`hh-btn hh-action-${action.kind ?? 'default'}`}
                  size="small"
                  danger={action.kind === 'danger'}
                  type={action.kind === 'primary' ? 'primary' : 'default'}
                  disabled={action.disabled}
                  loading={busyAction === lockKey}
                  onClick={() => handleAction(action, record.id)}
                >
                  {action.label}
                </Button>
              );
            })}
          </div>
        );
      },
    });
    return derived;
  }, [busyAction, fields, onAction, onOpen, schemaError, validation.valid]);

  if (schemaError) {
    return (
      <section className="hh-template hh-list" aria-label={title}>
        <div className="hh-template-rejected" role="alert">
          模板配置被拒绝：{schemaError}
        </div>
      </section>
    );
  }

  if (phase === 'unauthorized') {
    return (
      <section className="hh-template hh-list" aria-label={title} data-phase="unauthorized">
        <HHStatus phase="unauthorized" requestId={requestId} />
      </section>
    );
  }

  const queryFormFields = toQueryFormFields(safeFields);
  const toolbarActions = validation.valid.filter((action) => action.scope === 'toolbar');

  return (
    <section
      className="hh-template hh-list"
      aria-label={title}
      data-phase={phase}
      aria-busy={loading || pendingTicket !== null}
    >
      <div className="hh-list-toolbar">
        <div className="hh-list-query" data-testid="list-query">
          {queryFields(safeFields).length > 0 ? (
            <HHForm
              key={formKey}
              fields={queryFormFields}
              initial={query.filters}
              submitText="查询"
              cancelText="重置"
              onSubmit={handleSearch}
              onCancel={handleReset}
            />
          ) : null}
        </div>
        <div className="hh-list-actions">
          {toolbarActions.map((action) => {
            const lockKey = `${action.id}:toolbar`;
            return (
              <Button
                key={action.id}
                className={`hh-btn hh-action-${action.kind ?? 'default'}`}
                type={action.kind === 'primary' ? 'primary' : 'default'}
                danger={action.kind === 'danger'}
                disabled={action.disabled}
                loading={busyAction === lockKey}
                onClick={() => handleAction(action)}
              >
                {action.label}
              </Button>
            );
          })}
          {validation.rejected.length > 0 ? (
            <span className="hh-template-rejected-count" data-testid="rejected-actions" role="status">
              已拒绝 {validation.rejected.length} 个未登记操作
            </span>
          ) : null}
        </div>
      </div>

      {phase === 'error' ? (
        <HHStatus
          phase="error"
          requestId={requestId}
          errorText={error ?? '列表加载失败'}
          onRetry={onRetry}
        />
      ) : phase === 'loading' ? (
        <HHStatus phase="loading" />
      ) : phase === 'empty' ? (
        <HHStatus phase="empty" emptyText={emptyText} onRetry={onRetry} />
      ) : (
        <ProTable<T>
          className="hh-list-table"
          columns={columns}
          dataSource={safeRows}
          rowKey="id"
          search={false}
          options={false}
          loading={loading}
          headerTitle={title}
          toolBarRender={false}
          pagination={{
            current: query.page,
            pageSize: query.size,
            total,
            showSizeChanger: false,
            onChange: (nextPage) => handlePageChange(nextPage),
          }}
        />
      )}
    </section>
  );
}
