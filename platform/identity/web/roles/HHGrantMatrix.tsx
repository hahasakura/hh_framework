/**
 * U08 角色与授权工作台（PAGE-009）：左侧角色列表、右侧功能矩阵、动作数据范围、
 * 字段授权、变更预览与保存。页面只消费公开 DTO 与同源回调，复用 HH 模板与组件，
 * 不直写认证引擎、不绕过同源 BFF、不新建第二套 UI。
 */
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Space, Tag } from 'antd';
import HHConfirmDiff from '../../../../foundation/web/components/HHConfirmDiff';
import HHForm from '../../../../foundation/web/components/HHForm';
import HHStatus from '../../../../foundation/web/components/HHStatus';
import type { DiffItem, FieldDef, Values } from '../../../../foundation/web/components/formModel';
import HHDetail from '../../../../foundation/web/templates/HHDetail';
import HHList from '../../../../foundation/web/templates/HHList';
import type { ActionDef, Query, TemplateField } from '../../../../foundation/web/templates';
import {
  API_PATHS,
  applyGrants,
  applyGrantsToState,
  buildCandidateRows,
  formatGrantWindow,
  formatTimeWithZone,
  normalizeErrorText,
  previewGrants,
  previewRoleSave,
  requestRoleSwitch,
  resolveVisibleFields,
  searchRoles,
  selectionState,
  subjectKey,
  type ApplyOutcome,
  type FieldPolicy,
  type Grant,
  type GrantCandidate,
  type GrantChange,
  type GrantPreview,
  type MemberGroup,
  type PolicyPreview,
  type Role,
  type ScopeRule,
} from './model';

export type GrantPhase = 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';

export interface HHGrantMatrixProps {
  phase?: GrantPhase;
  requestId?: string;
  errorText?: string;
  roles?: readonly Role[];
  grants?: readonly Grant[];
  candidates?: readonly GrantCandidate[];
  groups?: readonly MemberGroup[];
  rules?: readonly ScopeRule[];
  fields?: readonly FieldPolicy[];
  actor?: string;
  tenantId?: string;
  actorCeiling?: readonly string[];
  now?: number;
  onQueryRoles?: (query: Query) => void | Promise<unknown>;
  onPreviewGrants?: (preview: GrantPreview) => void | Promise<void>;
  onApplyGrants?: (preview: GrantPreview, outcome: ApplyOutcome) => void | Promise<void>;
  onSaveRole?: (role: Role) => void | Promise<void>;
  onSavePolicies?: (preview: PolicyPreview) => void | Promise<void>;
  onLookup?: (action: string, idemKey: string) => void | Promise<void>;
  onSwitchRole?: (roleId: string) => void;
}

interface RoleRow {
  id: string;
  name: string;
  version: number;
  enabled: string;
  bindingTotal: number;
}

interface GrantRow {
  id: string;
  grantId: string;
  subject: string;
  action: string;
  orgId: string;
  window: string;
  generation: string;
  status: string;
  operation: string;
  reauthorize: string;
  resourceId: string;
}

const roleFields: TemplateField[] = [
  { name: 'keyword', label: '搜索角色', type: 'text', queryable: true, listable: false, maxLength: 60 },
  { name: 'name', label: '角色', type: 'text', queryable: false, width: 160 },
  { name: 'enabled', label: '状态', type: 'text', queryable: false, width: 80 },
  { name: 'version', label: '版本', type: 'text', queryable: false, width: 70 },
];

const grantFields: TemplateField[] = [
  { name: 'keyword', label: '搜索主体或动作', type: 'text', queryable: true, listable: false, maxLength: 60 },
  { name: 'subject', label: '成员/成员组', type: 'text', queryable: false, width: 160 },
  { name: 'action', label: '动作范围', type: 'text', queryable: false, width: 140 },
  { name: 'orgId', label: '任职组织', type: 'text', queryable: false, width: 110 },
  { name: 'window', label: '期限', type: 'text', queryable: false, width: 220 },
  { name: 'generation', label: '目录代次', type: 'text', queryable: false, width: 100 },
  { name: 'status', label: '状态', type: 'text', queryable: false, width: 120 },
];

const roleDetailFields: TemplateField[] = [
  { name: 'id', label: '角色标识', type: 'readonly' },
  { name: 'name', label: '角色名称', type: 'readonly' },
  { name: 'version', label: '授予批次版本', type: 'readonly' },
  { name: 'ceiling', label: '授权上限', type: 'readonly' },
  { name: 'conflicts', label: '冲突项', type: 'readonly' },
  { name: 'bindingTotal', label: '绑定总数', type: 'readonly' },
];

const roleEditFields: FieldDef[] = [
  { name: 'name', label: '角色名称', type: 'text', required: true, maxLength: 60 },
  {
    name: 'enabled',
    label: '角色状态',
    type: 'select',
    required: true,
    options: [
      { label: '启用', value: 'true' },
      { label: '停用', value: 'false' },
    ],
  },
];

const previewReasonFields: FieldDef[] = [
  { name: 'reason', label: '变更原因', type: 'text', required: true, maxLength: 200 },
];

const ROLE_ACTIONS: ActionDef[] = [
  { id: 'select', label: '选择', scope: 'row' },
  { id: 'preview', label: '预览变更', scope: 'toolbar' },
  { id: 'apply', label: '确认保存', scope: 'toolbar' },
  { id: 'only-changed', label: '只看变更', scope: 'toolbar' },
  { id: 'reload', label: '重新读取', scope: 'toolbar' },
];
const GRANT_ACTIONS: ActionDef[] = [
  { id: 'select', label: '勾选', scope: 'row' },
  { id: 'unselect', label: '撤销选择', scope: 'row' },
  { id: 'revoke', label: '撤销授权', scope: 'row' },
  { id: 'reauthorize', label: '显式重授权', scope: 'row' },
  { id: 'preview', label: '预览变更', scope: 'toolbar' },
  { id: 'apply', label: '确认保存', scope: 'toolbar' },
  { id: 'only-changed', label: '只看变更', scope: 'toolbar' },
  { id: 'reload', label: '重新读取', scope: 'toolbar' },
];
const ALLOWED_ACTIONS = ['select', 'unselect', 'revoke', 'reauthorize', 'preview', 'apply', 'only-changed', 'reload'] as const;

/** 把预览结果转成 HHConfirmDiff 的差异项；受阻项标记冲突以禁用提交。 */
export function toDiffItems(preview: GrantPreview): DiffItem[] {
  const items: DiffItem[] = [];
  for (const id of preview.added) {
    items.push({ id: `add:${id}`, label: `新增授权 ${id}`, before: '未授予', after: '授予生效' });
  }
  for (const id of preview.removed) {
    items.push({ id: `remove:${id}`, label: `撤销授权 ${id}`, before: '已授予', after: '已撤销' });
  }
  for (const id of preview.blocked) {
    items.push({ id: `blocked:${id}`, label: `受阻项 ${id}`, before: '不可提交', after: '需剔除后重新预览', conflict: true });
  }
  for (const id of preview.unchanged) {
    items.push({ id: `same:${id}`, label: `保持不变 ${id}`, before: '已授予', after: '已授予' });
  }
  return items;
}

export default function HHGrantMatrix(props: HHGrantMatrixProps) {
  const {
    phase = 'ready',
    requestId,
    errorText,
    roles = [],
    grants = [],
    candidates = [],
    groups = [],
    rules = [],
    fields = [],
    actor = '',
    tenantId = 'T1',
    actorCeiling,
    now = Date.parse('2027-01-01T00:00:00Z'),
    onQueryRoles,
    onPreviewGrants,
    onApplyGrants,
    onSaveRole,
    onSavePolicies,
    onLookup,
    onSwitchRole,
  } = props;

  const [keyword, setKeyword] = useState('');
  const [selectedRoleId, setSelectedRoleId] = useState(roles[0]?.id ?? '');
  const [grantKeyword, setGrantKeyword] = useState('');
  const [selectedKeys, setSelectedKeys] = useState<string[]>([]);
  const [revokedIds, setRevokedIds] = useState<string[]>([]);
  const [onlyChanged, setOnlyChanged] = useState(false);
  const [reason, setReason] = useState('');
  const [preview, setPreview] = useState<GrantPreview | null>(null);
  const [previewChanges, setPreviewChanges] = useState<GrantChange[]>([]);
  const [conflict, setConflict] = useState(false);
  const [message, setMessage] = useState('');
  const [detailOpen, setDetailOpen] = useState(false);
  const [editing, setEditing] = useState(false);
  const [pendingRoleId, setPendingRoleId] = useState('');
  const [pendingSwitch, setPendingSwitch] = useState(false);
  const requestGuard = useRef({ ticket: 0 });

  // 角色列表变化时保持选中角色有效
  useEffect(() => {
    if (!selectedRoleId && roles.length > 0) setSelectedRoleId(roles[0].id);
    if (selectedRoleId && roles.length > 0 && !roles.some((role) => role.id === selectedRoleId)) {
      setSelectedRoleId(roles[0].id);
    }
  }, [roles, selectedRoleId]);

  const selectedRole = roles.find((role) => role.id === selectedRoleId) ?? roles[0];
  const dirty = selectedKeys.length > 0 || revokedIds.length > 0 || preview !== null;

  const roleRows: RoleRow[] = useMemo(
    () =>
      searchRoles(roles, keyword).map((role) => ({
        id: role.id,
        name: role.name,
        version: role.version,
        enabled: role.enabled ? '启用' : '停用',
        bindingTotal: role.bindingTotal,
      })),
    [roles, keyword],
  );

  const candidateRows = useMemo(
    () => (selectedRole ? buildCandidateRows(candidates, selectedRole.bindings) : []),
    [candidates, selectedRole],
  );

  const grantRows: GrantRow[] = useMemo(() => {
    if (!selectedRole) return [];
    const rows: GrantRow[] = [];
    const roleGrants = grants.filter((grant) => grant.roleId === selectedRole.id && grant.operation !== 'REMOVE');
    for (const grant of roleGrants) {
      const key = subjectKey(grant);
      rows.push({
        id: key,
        grantId: grant.id,
        subject: `${grant.principalKind === 'MEMBER' ? '成员' : '成员组'} ${grant.principalId}`,
        action: grant.policyId,
        orgId: grant.orgId,
        window: formatGrantWindow(grant.startsAt, grant.endsAt),
        generation: String(selectedRole.bindings.find((item) => item.resourceId === grant.policyId)?.generation ?? '—'),
        status: revokedIds.includes(grant.id) ? '待撤销' : '有效',
        operation: 'REMOVE',
        reauthorize: '否',
        resourceId: grant.policyId,
      });
    }
    for (const row of candidateRows) {
      const synthetic: GrantChange = {
        principalKind: 'MEMBER',
        principalId: `candidate:${row.resourceId}`,
        orgId: 'O1',
        startsAt: '2027-01-01T00:00:00Z',
        endsAt: '2027-12-31T16:00:00Z',
        policyId: row.resourceId,
        operation: row.recommendedOperation === 'REAUTHORIZE' ? 'REAUTHORIZE' : 'ADD',
        roleId: selectedRole.id,
      };
      const key = subjectKey(synthetic);
      if (rows.some((item) => item.id === key)) continue;
      rows.push({
        id: key,
        grantId: '',
        subject: `成员组 ${row.resourceId}`,
        action: row.resourceId,
        orgId: 'O1',
        window: formatGrantWindow(synthetic.startsAt, synthetic.endsAt),
        generation: String(row.candidateGeneration),
        status: row.stale ? '旧代绑定（不默认勾选）' : row.recommendedOperation,
        operation: synthetic.operation,
        reauthorize: row.recommendedOperation === 'REAUTHORIZE' ? '是' : '否',
        resourceId: row.resourceId,
      });
    }
    const key = grantKeyword.trim().toLowerCase();
    const filtered = key
      ? rows.filter((row) => row.subject.toLowerCase().includes(key) || row.action.toLowerCase().includes(key))
      : rows;
    if (!onlyChanged) return filtered;
    return filtered.filter((row) => selectedKeys.includes(row.id) || revokedIds.includes(row.grantId));
  }, [selectedRole, grants, candidateRows, grantKeyword, onlyChanged, selectedKeys, revokedIds]);

  const selection = selectionState(selectedKeys, grantRows.map((row) => row.id));
  const fieldSummary = useMemo(
    () => resolveVisibleFields(fields, 'document.read', ['title', 'phone', 'privateNote', 'ownerId']),
    [fields],
  );

  if (phase !== 'ready' || !actor) {
    return (
      <main className="hh-grant-matrix" aria-label="角色与授权">
        <h1>角色与授权</h1>
        <HHStatus
          phase={phase === 'ready' ? 'unauthorized' : phase}
          requestId={requestId}
          errorText={errorText}
        />
      </main>
    );
  }

  if (!selectedRole) {
    return (
      <main className="hh-grant-matrix" aria-label="角色与授权">
        <h1>角色与授权</h1>
        <HHStatus phase="empty" emptyText="暂无角色与授权数据" />
      </main>
    );
  }

  const buildChanges = (): GrantChange[] => {
    const changes: GrantChange[] = [];
    for (const row of grantRows) {
      const existing = grants.find((grant) => grant.id === row.grantId);
      if (row.grantId && revokedIds.includes(row.grantId) && existing) {
        changes.push({ ...existing, operation: 'REMOVE' });
        continue;
      }
      if (selectedKeys.includes(row.id)) {
        changes.push({
          principalKind: 'MEMBER',
          principalId: row.subject.replace(/^成员组?\s+/, ''),
          orgId: row.orgId,
          startsAt: '2027-01-01T00:00:00Z',
          endsAt: '2027-12-31T16:00:00Z',
          policyId: row.action,
          operation: row.reauthorize === '是' ? 'REAUTHORIZE' : 'ADD',
          roleId: selectedRole.id,
        });
      }
    }
    return changes;
  };

  const runPreview = (reasonOverride?: string) => {
    const finalReason = (reasonOverride ?? reason).trim() || '页面预览';
    const changes = buildChanges();
    const outcome = previewGrants({
      role: selectedRole,
      existingGrants: grants,
      changes,
      candidates,
      groups,
      actor,
      tenantId,
      reason: finalReason,
      expectedVersion: selectedRole.version,
      now,
      actorCeiling,
    });
    if (!outcome.ok) {
      setMessage(normalizeErrorText(outcome.message));
      setPreview(null);
      return null;
    }
    setPreview(outcome.preview);
    setPreviewChanges(changes);
    setConflict(outcome.preview.blocked.length > 0);
    setMessage(outcome.preview.blocked.length > 0 ? '存在受阻项，整批禁止提交' : '预览已生成，请确认差异');
    onPreviewGrants?.(outcome.preview);
    return outcome.preview;
  };

  const runApply = (applyReason?: string) => {
    const activePreview = preview ?? runPreview();
    if (!activePreview) return;
    const finalReason = (applyReason ?? activePreview.reason).trim();
    const outcome = applyGrants(activePreview, {
      roleId: selectedRole.id,
      roleVersion: selectedRole.version,
      actor,
      tenantId,
      reason: finalReason,
      changes: previewChanges,
      previewRef: activePreview.previewRef,
      expectedVersion: selectedRole.version,
      now,
    });
    if (!outcome.ok) {
      setConflict(outcome.status === 409);
      setMessage(normalizeErrorText(outcome.message));
      if (outcome.status === 409) {
        // 冲突后重新加载并清空选择，重新开放时无默认勾选
        setPreview(null);
        setPreviewChanges([]);
        setSelectedKeys([]);
        setRevokedIds([]);
      }
      return;
    }
    const nextState = applyGrantsToState(grants, activePreview, previewChanges, outcome);
    setMessage(`保存成功：新增 ${outcome.added.length} 项，撤销 ${outcome.removed.length} 项，读回 ${nextState.length} 项，版本 ${outcome.version}`);
    setPreview(null);
    setPreviewChanges([]);
    setSelectedKeys([]);
    setRevokedIds([]);
    setConflict(false);
    onApplyGrants?.(activePreview, outcome);
  };

  const handleRoleSelect = (roleId: string) => {
    const decision = requestRoleSwitch(selectedRole?.id ?? '', roleId, dirty);
    if (decision.action === 'confirm') {
      setPendingRoleId(roleId);
      setPendingSwitch(true);
      return;
    }
    setSelectedRoleId(roleId);
    setSelectedKeys([]);
    setRevokedIds([]);
    setPreview(null);
    onSwitchRole?.(roleId);
  };

  const handleGrantAction = (actionId: string, rowId?: string) => {
    if (actionId === 'preview') {
      runPreview();
      return;
    }
    if (actionId === 'apply') {
      runApply();
      return;
    }
    if (actionId === 'only-changed') {
      setOnlyChanged((value) => !value);
      return;
    }
    if (actionId === 'reload') {
      setPreview(null);
      setPreviewChanges([]);
      setSelectedKeys([]);
      setRevokedIds([]);
      setConflict(false);
      setMessage('已重新读取，选择已清空');
      return;
    }
    if (!rowId) return;
    const row = grantRows.find((item) => item.id === rowId);
    if (!row) return;
    if (actionId === 'select') {
      if (row.status.includes('不默认勾选') && !selectedKeys.includes(rowId)) {
        setMessage('旧代绑定需显式重授权后才可勾选');
        return;
      }
      setSelectedKeys((current) => (current.includes(rowId) ? current : [...current, rowId]));
    } else if (actionId === 'unselect') {
      setSelectedKeys((current) => current.filter((id) => id !== rowId));
    } else if (actionId === 'revoke') {
      if (row.grantId) setRevokedIds((current) => (current.includes(row.grantId) ? current : [...current, row.grantId]));
    } else if (actionId === 'reauthorize') {
      setSelectedKeys((current) => (current.includes(rowId) ? current : [...current, rowId]));
      setMessage('已显式选择重授权，需预览确认');
    }
  };

  const handleRoleQuery = (query: Query) => {
    requestGuard.current.ticket += 1;
    const value = String(query.filters.keyword ?? '').trim();
    setKeyword(value);
    onQueryRoles?.(query);
  };

  const handleRoleSave = async (values: Values) => {
    const name = String(values.name ?? '').trim();
    if (!name) throw new Error('请填写角色名称');
    const updated: Role = { ...selectedRole, name, enabled: String(values.enabled ?? 'true') === 'true' };
    const previewOutcome = previewRoleSave({
      role: selectedRole,
      expectedVersion: selectedRole.version,
      bindingChanges: selectedRole.bindings.map((binding) => ({
        operation: binding.generation === 1 ? 'REAUTHORIZE' : 'REMOVE',
        resourceId: binding.resourceId,
        expectedGeneration: binding.generation,
      })),
      candidates,
      grants,
      groups,
      actor,
      now,
    });
    if (!previewOutcome.ok) throw new Error(previewOutcome.message);
    if (previewOutcome.preview.blocked.length > 0) throw new Error('存在阻断项，整批禁止提交');
    await onSaveRole?.(updated);
    setEditing(false);
    setMessage(`角色已保存，版本 ${previewOutcome.preview.roleVersion + 1}`);
  };

  const handlePolicySave = async () => {
    const previewRef = 'polpv_' + selectedRole.id;
    onSavePolicies?.({
      mode: 'PREVIEW',
      roleId: selectedRole.id,
      version: 1,
      actor,
      reason: reason.trim() || '策略预览',
      blocked: [],
      previewRef,
      previewKey: 'idem_' + previewRef,
      createdAt: now,
      expiresAt: now + 300_000,
    });
    setMessage(`策略预览已生成：${rules.length} 条范围规则，${fields.length} 条字段策略`);
  };

  const diffItems = preview ? toDiffItems(preview) : [];

  return (
    <main className="hh-grant-matrix" aria-label="角色与授权">
      <header className="hh-grant-head">
        <h1>角色与授权</h1>
        <Space>
          <Tag>当前入口：{API_PATHS.roles}</Tag>
          <Tag>时间：{formatTimeWithZone(new Date(now).toISOString())}</Tag>
          {conflict ? <Tag>版本冲突</Tag> : null}
        </Space>
      </header>

      {message ? (
        <div role="status" aria-live="polite">
          {normalizeErrorText(message)}
        </div>
      ) : null}

      <section aria-label="角色列表">
        <HHList<RoleRow>
          title="角色列表"
          fields={roleFields}
          rows={roleRows}
          total={roleRows.length}
          actions={ROLE_ACTIONS}
          allowedActionIds={ALLOWED_ACTIONS}
          onQuery={handleRoleQuery}
          onOpen={handleRoleSelect}
          onAction={(actionId, rowId) => {
            if (actionId === 'select' && rowId) handleRoleSelect(rowId);
          }}
          emptyText="暂无角色与授权数据"
        />
      </section>

      <section aria-label="角色授权工作区">
        <header>
          <h2>当前角色：{selectedRole.name}</h2>
          <Space>
            <Tag>版本 {selectedRole.version}</Tag>
            <Tag>绑定 {selectedRole.bindingTotal}</Tag>
            <Tag>{selection.checked ? '已全选' : selection.indeterminate ? `半选 ${selection.selectedCount}/${grantRows.length}` : '未选择'}</Tag>
            <Button onClick={() => setDetailOpen(true)}>查看角色详情</Button>
            <Button onClick={() => setEditing((value) => !value)}>编辑角色</Button>
            <Button onClick={handlePolicySave}>保存策略</Button>
            <Button onClick={() => onLookup?.('ROLE_SAVE_APPLY', preview?.previewKey ?? '')}>原键查证</Button>
          </Space>
        </header>

        <div>
          <HHForm
            fields={previewReasonFields}
            initial={{ reason }}
            submitText="生成预览"
            cancelText="清空"
            onSubmit={(values) => {
              const nextReason = String(values.reason ?? '').trim();
              setReason(nextReason);
              runPreview(nextReason);
            }}
            onCancel={() => {
              setReason('');
              setPreview(null);
              setPreviewChanges([]);
            }}
          />
        </div>

        {editing ? (
          <HHForm
            fields={roleEditFields}
            initial={{ name: selectedRole.name, enabled: selectedRole.enabled ? 'true' : 'false' }}
            submitText="保存角色"
            cancelText="取消"
            onSubmit={handleRoleSave}
            onCancel={() => setEditing(false)}
          />
        ) : null}

        <section aria-label="字段授权">
          <h3>字段授权（READ）</h3>
          <Space>
            <Tag>可见：{fieldSummary.visible.join('、') || '—'}</Tag>
            <Tag>脱敏：{fieldSummary.masked.join('、') || '—'}</Tag>
            <Tag>拒绝：{fieldSummary.denied.join('、') || '—'}</Tag>
            <Tag>未命中：{fieldSummary.unknown.join('、') || '—'}</Tag>
          </Space>
        </section>

        <HHList<GrantRow>
          title="功能矩阵与数据范围"
          fields={grantFields}
          rows={grantRows}
          total={grantRows.length}
          actions={GRANT_ACTIONS}
          allowedActionIds={ALLOWED_ACTIONS}
          onQuery={(query) => setGrantKeyword(String(query.filters.keyword ?? '').trim())}
          onOpen={(rowId) => handleGrantAction('select', rowId)}
          onAction={handleGrantAction}
          emptyText="暂无授权数据"
        />
      </section>

      {preview ? (
        <section aria-label="变更预览">
          <h3>变更预览</h3>
          <p>影响人数（按主体去重）：{preview.affectedMemberCount}</p>
          <p>
            新增 {preview.added.length} 项，撤销 {preview.removed.length} 项，受阻 {preview.blocked.length} 项，保持不变{' '}
            {preview.unchanged.length} 项
          </p>
          <p>预览引用：{preview.previewRef}</p>
          <p>有效期至：{formatTimeWithZone(new Date(preview.expiresAt).toISOString())}</p>
          <HHConfirmDiff
            changes={diffItems}
            blocked={preview.blocked.length > 0}
            onConfirm={(confirmReason) => runApply(confirmReason)}
            onCancel={() => {
              setPreview(null);
              setPreviewChanges([]);
              setConflict(false);
            }}
          />
        </section>
      ) : null}

      {detailOpen ? (
        <HHDetail<{
          id: string;
          name: string;
          version: number;
          ceiling: string;
          conflicts: string;
          bindingTotal: number;
        }>
          title="角色详情"
          item={{
            id: selectedRole.id,
            name: selectedRole.name,
            version: selectedRole.version,
            ceiling: selectedRole.ceiling.join('、') || '—',
            conflicts: selectedRole.conflicts.join('、') || '无',
            bindingTotal: selectedRole.bindingTotal,
          }}
          fields={roleDetailFields}
          onClose={() => setDetailOpen(false)}
        />
      ) : null}

      {pendingSwitch ? (
        <section role="dialog" aria-label="切换角色确认">
          <p>当前存在未保存修改，切换角色将丢弃这些选择。</p>
          <Space>
            <Button
              type="primary"
              onClick={() => {
                setSelectedRoleId(pendingRoleId);
                setSelectedKeys([]);
                setRevokedIds([]);
                setPreview(null);
                setPendingRoleId('');
                setPendingSwitch(false);
                onSwitchRole?.(pendingRoleId);
              }}
            >
              放弃修改并切换
            </Button>
            <Button onClick={() => setPendingSwitch(false)}>继续编辑</Button>
          </Space>
        </section>
      ) : null}
    </main>
  );
}
