/**
 * U05 示例与类型反例：两个示例复用同一份 TemplateField 定义驱动列表、
 * 查询表单与详情/编辑，不引入任何业务 CSS；反例仅用于检查器拒绝验证。
 */
import React from 'react';
import HHList from './HHList';
import HHDetail from './HHDetail';
import HHTreePane from './HHTreePane';
import HHHistory from './HHHistory';
import type { ActionDef, HistoryItem, Query, TemplateField, TreeNode, Values } from './index';

/** 组织与成员示例字段：同一份定义同时传给 HHList 和 HHDetail（内部复用 HHForm）。 */
export const memberFields: TemplateField[] = [
  { name: 'name', label: '成员姓名', type: 'text', required: true, queryable: true, listable: true, width: 160, maxLength: 40 },
  { name: 'department', label: '所属部门', type: 'text', required: true, queryable: true, listable: true, width: 240, maxLength: 120 },
  {
    name: 'role',
    label: '角色',
    type: 'select',
    required: true,
    queryable: true,
    listable: true,
    width: 140,
    options: [
      { label: '系统管理员', value: 'admin' },
      { label: '安全审计员', value: 'auditor' },
      { label: '只读成员', value: 'viewer' },
    ],
  },
  {
    name: 'status',
    label: '账号状态',
    type: 'text',
    queryable: false,
    listable: true,
    width: 120,
    component: 'status-badge',
    componentProps: { tone: 'success' },
  },
  { name: 'note', label: '备注说明', type: 'textarea', queryable: false, listable: false, detailable: true, maxLength: 200, editable: true },
  { name: 'version', label: '数据版本', type: 'readonly', queryable: false, listable: false, editable: false },
];

/** 审计中心示例字段：复用类型化 schema 与已注册扩展组件。 */
export const auditFields: TemplateField[] = [
  { name: 'seq', label: '序号', type: 'text', queryable: false, listable: true, width: 90, editable: false },
  { name: 'action', label: '操作', type: 'text', queryable: true, listable: true, width: 180, component: 'copyable-text' },
  { name: 'target', label: '对象', type: 'text', queryable: true, listable: true, width: 220 },
  {
    name: 'result',
    label: '结果',
    type: 'select',
    queryable: true,
    listable: true,
    width: 120,
    options: [
      { label: '成功', value: 'ok' },
      { label: '拒绝', value: 'denied' },
    ],
  },
  { name: 'at', label: '发生时间', type: 'text', queryable: false, listable: true, width: 180 },
  { name: 'detail', label: '详情', type: 'textarea', queryable: false, listable: false, detailable: true },
];

export const memberActions: ActionDef[] = [
  { id: 'create', label: '新增成员', scope: 'toolbar', kind: 'primary' },
  { id: 'edit', label: '编辑', scope: 'row' },
  { id: 'disable', label: '停用', scope: 'row', kind: 'danger' },
];

export const memberTree: TreeNode[] = [
  {
    id: 'org-root',
    label: '平台研发中心（超长部门名称示例用于验证换行与无横向溢出）',
    children: [
      { id: 'org-auth', label: '身份与权限组', children: [{ id: 'org-iam', label: 'IAM 小组' }] },
      { id: 'org-audit', label: '安全审计组' },
    ],
  },
];

export const sampleHistory: HistoryItem[] = [
  { id: 'evt-2', seq: 2, label: '管理员调整角色为系统管理员', at: '2026-12-31 10:02:00' },
  { id: 'evt-1', seq: 1, label: '创建成员账号', at: '2026-12-31 10:00:00' },
];

/** 示例一：组织与成员（列表 + 树 + 详情/编辑），仅使用模板内置样式。 */
export function OrganizationTemplateExample(props: {
  rows: Array<Record<string, unknown> & { id: string }>;
  total: number;
  treeNodes?: TreeNode[];
  activeNode?: string;
  detailItem?: (Record<string, unknown> & { id: string }) | null;
  onQuery: (q: Query) => void;
  onOpen: (id: string) => void;
  onAction?: (actionId: string, rowId?: string) => void;
  onPick?: (id: string) => void;
  onClose?: () => void;
}) {
  const { rows, total, treeNodes = memberTree, activeNode, detailItem, onQuery, onOpen, onAction, onPick, onClose } = props;
  return (
    <div className="hh-template-example hh-example-org">
      <HHTreePane nodes={treeNodes} active={activeNode} onPick={(id) => onPick?.(id)} />
      <HHList
        title="组织与成员"
        fields={memberFields}
        rows={rows}
        total={total}
        actions={memberActions}
        onQuery={onQuery}
        onOpen={onOpen}
        onAction={onAction}
      />
      {detailItem && onClose ? (
        <HHDetail item={detailItem} fields={memberFields} readOnly={false} onSave={() => undefined} onClose={onClose} />
      ) : null}
    </div>
  );
}

/** 示例二：审计中心（列表 + 历史），仅使用模板内置样式。 */
export function AuditTemplateExample(props: {
  rows: Array<Record<string, unknown> & { id: string }>;
  total: number;
  events?: HistoryItem[];
  onQuery: (q: Query) => void;
  onOpen: (id: string) => void;
  onInspect: (id: string) => void;
}) {
  const { rows, total, events = sampleHistory, onQuery, onOpen, onInspect } = props;
  return (
    <div className="hh-template-example hh-example-audit">
      <HHList
        title="审计中心"
        fields={auditFields}
        rows={rows}
        total={total}
        actions={[{ id: 'export', label: '导出', scope: 'toolbar' }]}
        onQuery={onQuery}
        onOpen={onOpen}
      />
      <HHHistory events={events} onInspect={onInspect} />
    </div>
  );
}

/** 不参与运行时渲染；供检查器与单测验证错误字段类型、未注册组件与非法操作被拒绝。 */
export const invalidFieldTypeCounterexample = [
  { name: 'badField', label: '错误类型字段', type: 'script' },
] as unknown as TemplateField[];

export const unregisteredComponentCounterexample = [
  { name: 'ext', label: '未注册扩展', type: 'text', component: 'not-registered-widget' },
] as unknown as TemplateField[];

export const illegalActionsCounterexample = [
  { id: 'drop-table', label: '删除全部', scope: 'row' },
  { id: '../delete', label: '越界操作', scope: 'toolbar' },
] as unknown as ActionDef[];

export const submittedValuesSample: Values = { department: '平台研发中心' };
