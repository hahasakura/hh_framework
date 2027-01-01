import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import HHGrantMatrix from '../HHGrantMatrix';
import DiagnosticsPage from '../../diagnostics/DiagnosticsPage';
import {
  applyGrants,
  applyGrantsToState,
  applyPolicies,
  applyRoleSave,
  buildCandidateRows,
  countAffectedMembers,
  createRequestGuard,
  diagnose,
  formatGrantWindow,
  formatTimeWithZone,
  mergeFieldEffect,
  normalizeErrorText,
  previewGrants,
  previewPolicies,
  previewRoleSave,
  requestRoleSwitch,
  resolveMyPermissions,
  resolveVisibleFields,
  resolveWriteOutcome,
  searchRoles,
  selectionState,
  subjectKey,
  validateLookupPayload,
  validateTimeWindow,
  API_PATHS,
  type FieldPolicy,
  type Grant,
  type GrantCandidate,
  type GrantChange,
  type MemberGroup,
  type Role,
  type ScopeRule,
} from '../model';

const NOW = Date.parse('2027-01-01T00:00:00Z');

const role: Role = {
  id: 'r1',
  name: '研发组角色名称非常长用于验证长文本换行不会破坏布局与可读性',
  appId: 'A1',
  ceiling: ['docList', 'reportList'],
  conflicts: [],
  version: 3,
  enabled: true,
  bindings: [
    { resourceId: 'docList', generation: 2, status: 'ACTIVE' },
    { resourceId: 'oldMenu', generation: 1, status: 'ACTIVE' },
  ],
  bindingTotal: 2,
};

const candidates: GrantCandidate[] = [
  { resourceId: 'docList', name: '文档列表', kind: 'MENU', enabled: true, generation: 2, grantable: true },
  { resourceId: 'reportList', name: '报表列表', kind: 'MENU', enabled: true, generation: 2, grantable: true },
  { resourceId: 'oldMenu', name: '旧菜单', kind: 'MENU', enabled: true, generation: 2, grantable: true },
  { resourceId: 'archived', name: '已下线功能', kind: 'MENU', enabled: false, generation: 1, grantable: false },
];

const grants: Grant[] = [
  {
    id: 'g1', principalKind: 'MEMBER', principalId: 'm1', orgId: 'O1',
    startsAt: '2027-01-01T00:00:00Z', endsAt: '2027-12-31T16:00:00Z',
    policyId: 'docList', operation: 'ADD', roleId: 'r1',
  },
  {
    id: 'g2', principalKind: 'MEMBER', principalId: 'm2', orgId: 'O1',
    startsAt: '2027-01-01T00:00:00Z', endsAt: null,
    policyId: 'reportList', operation: 'ADD', roleId: 'r1',
  },
];

const groups: MemberGroup[] = [{ groupId: 'G1', members: ['m1', 'm2'], version: 1 }];

const addReport: GrantChange = {
  principalKind: 'MEMBER', principalId: 'm3', orgId: 'O1',
  startsAt: '2027-01-01T00:00:00Z', endsAt: null,
  policyId: 'reportList', operation: 'ADD', roleId: 'r1',
};

const removeG1: GrantChange = { ...grants[0], operation: 'REMOVE' };

const rules: ScopeRule[] = [
  { policyId: 'docList', actionId: 'document.read', scope: 'ORG', orgIds: ['O1'] },
  { policyId: 'reportList', actionId: 'document.read', scope: 'ORG', orgIds: ['O1'] },
];

const fieldPolicies: FieldPolicy[] = [
  { policyId: 'docList', field: 'title', usage: 'READ', effect: 'ALLOW', actionId: 'document.read' },
  { policyId: 'docList', field: 'phone', usage: 'READ', effect: 'MASK', actionId: 'document.read' },
  { policyId: 'docList', field: 'privateNote', usage: 'READ', effect: 'DENY', actionId: 'document.read' },
];

function previewValid(overrides: Partial<Parameters<typeof previewGrants>[0]> = {}) {
  const result = previewGrants({
    role,
    existingGrants: grants,
    changes: [addReport, removeG1],
    candidates,
    groups,
    actor: 'alice',
    tenantId: 'T1',
    reason: '调岗增撤',
    expectedVersion: 3,
    now: NOW,
    actorCeiling: ['docList', 'reportList'],
    ...overrides,
  });
  if (!result.ok) throw new Error(result.message);
  return result.preview;
}

describe('U08 角色与数据授权工作台', () => {
  it('ac01 search select half-check only-changed revoke and save readback', () => {
    expect(searchRoles([role], '研发')).toHaveLength(1);
    expect(searchRoles([role], 'missing')).toHaveLength(0);
    expect(selectionState(['a'], ['a', 'b'])).toMatchObject({ checked: false, indeterminate: true, selectedCount: 1 });
    expect(selectionState(['a', 'b'], ['a', 'b'])).toMatchObject({ checked: true, indeterminate: false, selectedCount: 2 });
    expect(selectionState([], ['a', 'b'])).toMatchObject({ checked: false, indeterminate: false, selectedCount: 0 });

    const preview = previewValid();
    expect(preview.added).toEqual([subjectKey(addReport)]);
    expect(preview.removed).toEqual(['g1']);
    expect(preview.blocked).toEqual([]);
    expect(preview.unchanged).toEqual([]);
    expect(preview.affectedMemberCount).toBe(2);
    expect(preview.previewRef.startsWith('pv_')).toBe(true);
    expect(preview.previewKey.startsWith('idem_pv_')).toBe(true);

    const outcome = applyGrants(preview, {
      roleId: 'r1', roleVersion: 3, actor: 'alice', tenantId: 'T1', reason: '调岗增撤',
      changes: [addReport, removeG1], previewRef: preview.previewRef, expectedVersion: 3, now: NOW + 1000,
    });
    expect(outcome.ok).toBe(true);
    if (!outcome.ok) return;
    expect(outcome.version).toBe(4);
    expect(outcome.added).toHaveLength(1);
    expect(outcome.removed).toEqual(['g1']);
    expect(outcome.audit).toMatchObject({ addedCount: 1, removedCount: 1 });
    expect(outcome.applyKey).not.toBe(preview.previewKey);
    const readback = applyGrantsToState(grants, preview, [addReport, removeG1], outcome);
    expect(readback.some((grant) => grant.id === 'g1')).toBe(false);
    expect(readback.filter((grant) => grant.id !== 'g2')).toHaveLength(1);
    expect(readback).toHaveLength(2);
    expect(outcome.added.length).toBe(outcome.audit.addedCount);
    expect(outcome.removed.length).toBe(outcome.audit.removedCount);
    expect(API_PATHS.grants).toBe('/v1/grants');
  });

  it('ac01 unauthorized and empty pages hide body content', () => {
    render(<HHGrantMatrix phase="unauthorized" roles={[role]} actor="alice" />);
    expect(screen.getByText('无权访问，已隐藏正文内容。')).toBeTruthy();
    expect(screen.queryByText(/研发组角色名称/)).toBeNull();
  });

  it('ac01 ready page renders title and current role header', () => {
    render(
      <HHGrantMatrix
        phase="ready"
        roles={[role]}
        grants={grants}
        candidates={candidates}
        groups={groups}
        actor="alice"
        now={NOW}
      />,
    );
    expect(screen.getByText('角色与授权')).toBeTruthy();
    expect(screen.getByText(/当前角色：/)).toBeTruthy();
    expect(screen.getByText(/字段授权/)).toBeTruthy();
  });

  it('ac02 switch role prompts unsaved changes and rejects stale version and ceiling expansion', () => {
    expect(requestRoleSwitch('r1', 'r2', true)).toEqual({ action: 'confirm', targetRoleId: 'r2' });
    expect(requestRoleSwitch('r1', 'r2', false)).toEqual({ action: 'switch', targetRoleId: 'r2' });
    expect(requestRoleSwitch('r1', 'r1', true)).toEqual({ action: 'switch', targetRoleId: 'r1' });

    const stale = previewGrants({
      role, existingGrants: grants, changes: [addReport], candidates, actor: 'alice',
      tenantId: 'T1', reason: '调岗', expectedVersion: 2, now: NOW,
    });
    expect(stale).toMatchObject({ ok: false, code: 'VERSION_CONFLICT' });

    const ceiling = previewGrants({
      role, existingGrants: grants, changes: [addReport], candidates, actor: 'alice',
      tenantId: 'T1', reason: '调岗', expectedVersion: 3, now: NOW, actorCeiling: ['docList'],
    });
    expect(ceiling).toMatchObject({ ok: false, code: 'CEILING' });

    const preview = previewValid();
    const conflict = applyGrants(preview, {
      roleId: 'r1', roleVersion: 3, actor: 'alice', tenantId: 'T1', reason: '调岗增撤',
      changes: [addReport, removeG1], previewRef: preview.previewRef, expectedVersion: 3,
      currentRoleVersion: 4, now: NOW + 1000,
    });
    expect(conflict).toMatchObject({ ok: false, status: 409, code: 'VERSION_CONFLICT', zeroWrite: true });
  });

  it('ec332-u08-01 diff keeps added removed blocked unchanged disjoint and complete', () => {
    const blockedAdd: GrantChange = {
      ...addReport, principalId: 'm4', policyId: 'oldMenu', operation: 'ADD',
    };
    const preview = previewValid({ changes: [addReport, removeG1, blockedAdd] });
    expect(preview.added).toEqual([subjectKey(addReport)]);
    expect(preview.removed).toEqual(['g1']);
    expect(preview.blocked).toEqual([subjectKey(blockedAdd)]);
    const all = [...preview.added, ...preview.removed, ...preview.blocked, ...preview.unchanged];
    expect(new Set(all).size).toBe(all.length);
    expect(all).toHaveLength(3);
  });

  it('ec332-u08-01 impact counts deduplicated principals across groups', () => {
    const changes: GrantChange[] = [
      { ...addReport, principalId: 'm1' },
      { ...addReport, principalId: 'G1', principalKind: 'GROUP' },
      { ...addReport, principalId: 'm2', policyId: 'docList' },
    ];
    expect(countAffectedMembers(changes, groups)).toBe(2);
    expect(countAffectedMembers([{ principalKind: 'MEMBER', principalId: 'm1' }], groups)).toBe(1);
  });

  it('ec332-u08-01 readback matches backend audit counts after apply', () => {
    const preview = previewValid();
    const outcome = applyGrants(preview, {
      roleId: 'r1', roleVersion: 3, actor: 'alice', tenantId: 'T1', reason: '调岗增撤',
      changes: [addReport, removeG1], previewRef: preview.previewRef, expectedVersion: 3, now: NOW + 500,
    });
    expect(outcome.ok).toBe(true);
    if (!outcome.ok) return;
    const readback = applyGrantsToState(grants, preview, [addReport, removeG1], outcome);
    const active = readback.filter((grant) => grant.roleId === 'r1');
    expect(active.filter((grant) => grant.policyId === 'reportList')).toHaveLength(2);
    expect(active.some((grant) => grant.policyId === 'docList')).toBe(false);
    expect(active.length).toBe(grants.length - outcome.removed.length + outcome.added.length);
  });

  it('ec332-u08-01 conflict blocks whole batch zero write and re-preview clears blocked', () => {
    const blockedAdd: GrantChange = { ...addReport, principalId: 'm4', policyId: 'oldMenu', operation: 'ADD' };
    const blockedPreview = previewValid({ changes: [addReport, removeG1, blockedAdd] });
    expect(blockedPreview.blocked).toHaveLength(1);
    const rejected = applyGrants(blockedPreview, {
      roleId: 'r1', roleVersion: 3, actor: 'alice', tenantId: 'T1', reason: '调岗增撤',
      changes: [addReport, removeG1, blockedAdd], previewRef: blockedPreview.previewRef, expectedVersion: 3, now: NOW + 1000,
    });
    expect(rejected).toMatchObject({ ok: false, status: 409, code: 'BLOCKED', zeroWrite: true });
    expect('added' in rejected).toBe(false);
    // 剔除受阻对象后重新预览，整批恢复可提交
    const rePreview = previewValid({ changes: [addReport, removeG1], now: NOW + 2000 });
    expect(rePreview.blocked).toEqual([]);
    const applied = applyGrants(rePreview, {
      roleId: 'r1', roleVersion: 3, actor: 'alice', tenantId: 'T1', reason: '调岗增撤',
      changes: [addReport, removeG1], previewRef: rePreview.previewRef, expectedVersion: 3, now: NOW + 3000,
    });
    expect(applied).toMatchObject({ ok: true, zeroWrite: false });
  });

  it('ec332-u08-01 stale-unchecked never defaults old generation bindings', () => {
    const rows = buildCandidateRows(candidates, role.bindings);
    const oldMenu = rows.find((row) => row.resourceId === 'oldMenu');
    expect(oldMenu).toMatchObject({ stale: true, defaultChecked: false, recommendedOperation: 'REAUTHORIZE' });
    expect(rows.every((row) => row.defaultChecked === false)).toBe(true);
    const docList = rows.find((row) => row.resourceId === 'docList');
    expect(docList).toMatchObject({ stale: false, recommendedOperation: 'NONE' });
    const staleAdd: GrantChange = { ...addReport, principalId: 'm4', policyId: 'oldMenu', operation: 'ADD' };
    expect(previewValid({ changes: [staleAdd] }).blocked).toHaveLength(1);
    const reauthorize: GrantChange = { ...staleAdd, operation: 'REAUTHORIZE' };
    const ok = previewValid({ changes: [reauthorize] });
    expect(ok.blocked).toEqual([]);
    expect(ok.added).toHaveLength(1);
    // 重新开放后依然无默认勾选
    const reopened = buildCandidateRows(candidates, role.bindings);
    expect(reopened.every((row) => row.defaultChecked === false)).toBe(true);
  });

  it('ec332-u08-02 candidate separates current catalog from history bindings', () => {
    const rows = buildCandidateRows(candidates, [
      ...role.bindings,
      { resourceId: 'legacyOnly', generation: 0, status: 'REVOKED' },
    ]);
    const legacy = rows.find((row) => row.resourceId === 'legacyOnly');
    expect(legacy).toMatchObject({ kind: 'HISTORY', bindingStatus: 'REVOKED', recommendedOperation: 'NONE' });
    const report = rows.find((row) => row.resourceId === 'reportList');
    expect(report).toMatchObject({ bindingStatus: 'NONE', recommendedOperation: 'ADD', candidateGeneration: 2 });
  });

  it('ec332-u08-02 history allows remove on closed or stale generation', () => {
    const closedCandidates = candidates.map((item) => (item.resourceId === 'reportList' ? { ...item, enabled: false } : item));
    const removeChange: GrantChange = { ...grants[1], operation: 'REMOVE' };
    const preview = previewValid({ candidates: closedCandidates, changes: [removeChange] });
    expect(preview.removed).toEqual(['g2']);
    expect(preview.blocked).toEqual([]);
    const rolePreview = previewRoleSave({
      role, expectedVersion: 3,
      bindingChanges: [{ operation: 'REMOVE', resourceId: 'oldMenu', expectedGeneration: 1 }],
      candidates: closedCandidates, grants, groups, actor: 'alice', now: NOW,
    });
    expect(rolePreview.ok).toBe(true);
    if (!rolePreview.ok) return;
    expect(rolePreview.preview.removed).toEqual(['oldMenu']);
  });

  it('ec332-u08-02 preview binds reference version actor and expiry with separate keys', () => {
    const preview = previewValid();
    expect(preview).toMatchObject({ mode: 'PREVIEW', roleId: 'r1', roleVersion: 3, actor: 'alice', tenantId: 'T1' });
    expect(preview.expiresAt).toBe(NOW + 300_000);
    const rolePreview = previewRoleSave({
      role, expectedVersion: 3,
      bindingChanges: [{ operation: 'REAUTHORIZE', resourceId: 'oldMenu', expectedGeneration: 2 }],
      candidates, grants, groups, actor: 'alice', now: NOW,
    });
    expect(rolePreview.ok).toBe(true);
    if (rolePreview.ok) {
      expect(rolePreview.preview.previewRef.startsWith('rpv_')).toBe(true);
      expect(rolePreview.preview.previewKey).not.toBe(rolePreview.preview.previewRef);
      expect(rolePreview.preview.reauthorized).toEqual(['oldMenu']);
    }
    const policyPreview = previewPolicies({
      roleId: 'r1', version: 1, expectedVersion: 1, rules, fields: fieldPolicies,
      reason: '调整范围', actor: 'alice', now: NOW,
    });
    expect(policyPreview.ok).toBe(true);
    if (policyPreview.ok) {
      expect(policyPreview.preview.previewRef.startsWith('polpv_')).toBe(true);
      expect(policyPreview.preview.previewKey).toContain('idem_polpv_');
    }
  });

  it('ec332-u08-02 apply requires identical intent and new idempotency key', () => {
    const preview = previewValid();
    const base = {
      roleId: 'r1', roleVersion: 3, actor: 'alice', tenantId: 'T1', reason: '调岗增撤',
      changes: [addReport, removeG1], previewRef: preview.previewRef, expectedVersion: 3, now: NOW + 1000,
    };
    expect(applyGrants(preview, { ...base, actor: 'bob' })).toMatchObject({ ok: false, status: 403, code: 'ACTOR_CHANGED' });
    expect(applyGrants(preview, { ...base, tenantId: 'T2' })).toMatchObject({ ok: false, status: 403, code: 'TENANT_CHANGED' });
    expect(applyGrants(preview, { ...base, reason: '改原因' })).toMatchObject({ ok: false, status: 409, code: 'REASON_CHANGED' });
    expect(applyGrants(preview, { ...base, changes: [addReport] })).toMatchObject({ ok: false, status: 409, code: 'INTENT_CHANGED' });
    expect(applyGrants(preview, { ...base, previewRef: 'pv_forged' })).toMatchObject({ ok: false, status: 409, code: 'PREVIEW_MISMATCH' });
    expect(applyGrants(preview, { ...base, now: preview.expiresAt })).toMatchObject({ ok: false, status: 409, code: 'PREVIEW_EXPIRED' });
    expect(applyGrants(preview, { ...base, idempotencyKey: preview.previewKey })).toMatchObject({ ok: false, status: 400, code: 'SAME_KEY' });
    const ok = applyGrants(preview, base);
    expect(ok.ok).toBe(true);
    if (ok.ok) expect(ok.applyKey).not.toBe(preview.previewKey);

    const rolePreview = previewRoleSave({
      role, expectedVersion: 3,
      bindingChanges: [{ operation: 'ADD', resourceId: 'reportList', expectedGeneration: 2 }],
      candidates, grants, groups, actor: 'alice', now: NOW,
    });
    expect(rolePreview.ok).toBe(true);
    if (!rolePreview.ok) return;
    const blockedRole = previewRoleSave({
      role, expectedVersion: 3,
      bindingChanges: [{ operation: 'ADD', resourceId: 'docList', expectedGeneration: 2 }],
      candidates, grants, groups, actor: 'alice', now: NOW,
    });
    expect(blockedRole.ok && blockedRole.preview.blocked).toEqual(['docList']);
    const roleApplied = applyRoleSave(rolePreview.preview, {
      role, expectedVersion: 3, bindingChanges: [{ operation: 'ADD', resourceId: 'reportList', expectedGeneration: 2 }],
      previewRef: rolePreview.preview.previewRef, actor: 'alice', now: NOW + 1000,
    });
    expect(roleApplied).toMatchObject({ ok: true, version: 4, roleId: 'r1' });
    if (roleApplied.ok) expect(roleApplied.applyKey).not.toBe(rolePreview.preview.previewKey);

    const policyPreview = previewPolicies({
      roleId: 'r1', version: 1, expectedVersion: 1, rules, fields: fieldPolicies,
      reason: '调整范围', actor: 'alice', now: NOW,
    });
    expect(policyPreview.ok).toBe(true);
    if (!policyPreview.ok) return;
    const policyApplied = applyPolicies(policyPreview.preview, {
      roleId: 'r1', version: 1, expectedVersion: 1, reason: '调整范围',
      previewRef: policyPreview.preview.previewRef, actor: 'alice', now: NOW + 1000,
    });
    expect(policyApplied).toMatchObject({ ok: true, version: 2 });
    if (policyApplied.ok) expect(policyApplied.applyKey).not.toBe(policyPreview.preview.previewKey);
    const stalePolicy = applyPolicies(policyPreview.preview, {
      roleId: 'r1', version: 2, expectedVersion: 2, reason: '调整范围',
      previewRef: policyPreview.preview.previewRef, actor: 'alice', now: NOW + 1000,
    });
    expect(stalePolicy).toMatchObject({ ok: false, status: 409, code: 'VERSION_CONFLICT' });
  });

  it('ec332-u08-02 lookup uses original key and forbids illegal result fields', () => {
    expect(resolveWriteOutcome('UNKNOWN')).toMatchObject({ action: 'LOOKUP_ORIGINAL_KEY', canRepeatWrite: false, canSubmit: false });
    expect(resolveWriteOutcome('PROCESSING')).toMatchObject({ action: 'WAIT_AND_READBACK', canRepeatWrite: false });
    expect(resolveWriteOutcome('APPLIED')).toMatchObject({ action: 'READBACK', canRepeatWrite: false });
    expect(resolveWriteOutcome('FAILED')).toMatchObject({ action: 'RETRY_SAFE', canRepeatWrite: true });
    expect(resolveWriteOutcome('EXPIRED')).toMatchObject({ action: 'REPREVIEW', stopAutoRetry: true, canRepeatWrite: false });

    expect(validateLookupPayload('APPLIED', { resultRef: 'op1' })).toEqual({ ok: true });
    expect(validateLookupPayload('APPLIED', {})).toMatchObject({ ok: false });
    expect(validateLookupPayload('APPLIED', { resultRef: 'op1', reasonCode: 'X' })).toMatchObject({ ok: false });
    expect(validateLookupPayload('FAILED', { reasonCode: 'DENIED' })).toEqual({ ok: true });
    expect(validateLookupPayload('FAILED', { resultRef: 'op1' })).toMatchObject({ ok: false });
    expect(validateLookupPayload('FAILED', { reasonCode: 'DENIED', resultRef: 'op1' })).toMatchObject({ ok: false });
    for (const status of ['PROCESSING', 'UNKNOWN', 'EXPIRED'] as const) {
      expect(validateLookupPayload(status, {})).toEqual({ ok: true });
      expect(validateLookupPayload(status, { resultRef: 'op1' })).toMatchObject({ ok: false });
      expect(validateLookupPayload(status, { reasonCode: 'X' })).toMatchObject({ ok: false });
    }
  });

  it('ec332 combined overflow blocked timezone policy merge permissions diagnostics and guard', () => {
    // 溢出、重复、空集合与原因必填
    const many = Array.from({ length: 101 }, (_, index) => ({
      ...addReport, principalId: `m${index + 10}`,
    }));
    expect(previewGrants({
      role, existingGrants: grants, changes: many, candidates, actor: 'alice',
      tenantId: 'T1', reason: '批量', expectedVersion: 3, now: NOW,
    })).toMatchObject({ ok: false, code: 'OVERFLOW' });
    expect(previewGrants({
      role, existingGrants: grants, changes: [], candidates, actor: 'alice',
      tenantId: 'T1', reason: '批量', expectedVersion: 3, now: NOW,
    })).toMatchObject({ ok: false, code: 'EMPTY' });
    expect(previewGrants({
      role, existingGrants: grants, changes: [addReport], candidates, actor: 'alice',
      tenantId: 'T1', reason: '  ', expectedVersion: 3, now: NOW,
    })).toMatchObject({ ok: false, code: 'REASON_REQUIRED' });
    expect(previewGrants({
      role, existingGrants: grants, changes: [addReport, addReport], candidates, actor: 'alice',
      tenantId: 'T1', reason: '重复', expectedVersion: 3, now: NOW,
    })).toMatchObject({ ok: false, code: 'DUPLICATE' });

    // Q-29 时间窗与半开区间
    expect(validateTimeWindow('2027-01-01T00:00:00Z', '2027-01-02T00:00:00Z').ok).toBe(true);
    expect(validateTimeWindow('2027-01-02T00:00:00Z', '2027-01-01T00:00:00Z').ok).toBe(false);
    expect(validateTimeWindow('2027-01-01 00:00:00').ok).toBe(false);
    const windowText = formatGrantWindow('2027-01-01T00:00:00Z', '2027-01-02T00:00:00Z');
    expect(windowText).toContain('UTC+08:00');
    expect(windowText).toContain('含开始不含结束');
    expect(formatTimeWithZone('2027-01-01T00:00:00Z')).toBe('2027-01-01 08:00:00 (UTC+08:00)');

    // 字段策略按命中行合并，DENY 优先，不拼接未命中字段
    expect(mergeFieldEffect(fieldPolicies, 'document.read', 'title', 'READ')).toBe('ALLOW');
    expect(mergeFieldEffect(fieldPolicies, 'document.read', 'phone', 'READ')).toBe('MASK');
    expect(mergeFieldEffect(fieldPolicies, 'document.read', 'privateNote', 'READ')).toBe('DENY');
    expect(mergeFieldEffect(fieldPolicies, 'document.read', 'ownerId', 'READ')).toBeNull();
    const merged = resolveVisibleFields(
      [...fieldPolicies, { policyId: 'docList', field: 'title', usage: 'READ', effect: 'DENY', actionId: 'document.read' }],
      'document.read', ['title', 'phone', 'privateNote', 'ownerId'], 'READ',
    );
    expect(merged).toEqual({ visible: [], masked: ['phone'], denied: ['title', 'privateNote'], unknown: ['ownerId'] });

    // 我的权限：不能指定其他成员，切租户刷新
    const permissions = { T1: { actions: ['document.read'], revision: 2 }, T2: { actions: ['document.read', 'document.write'], revision: 5 } };
    expect(resolveMyPermissions({ sessionMemberId: 'm1', requestedMemberId: 'm2', tenantId: 'T1', permissionsByTenant: permissions }))
      .toMatchObject({ ok: false, code: 'MEMBER_FORBIDDEN' });
    expect(resolveMyPermissions({ sessionMemberId: 'm1', tenantId: 'T2', permissionsByTenant: permissions }))
      .toMatchObject({ ok: true, actions: ['document.read', 'document.write'], revision: 5 });

    // 授权诊断：越域无详情，撤权后来源减少
    const hidden = diagnose({
      authorized: true, actorTenantId: 'T1', targetTenantId: 'T2', memberId: 'm1',
      action: 'document.read', objectRef: 'doc1', grants, groups, rules, now: NOW + 1,
    });
    expect(hidden).toMatchObject({ allowed: false, detailHidden: true, sources: [] });
    const allowed = diagnose({
      authorized: true, actorTenantId: 'T1', targetTenantId: 'T1', memberId: 'm1',
      action: 'document.read', objectRef: 'doc1', grants, groups, rules, revision: 3, now: NOW + 1,
    });
    expect(allowed).toMatchObject({ allowed: true, detailHidden: false, sources: ['g1'], revision: 3 });
    const revoked = diagnose({
      authorized: true, actorTenantId: 'T1', targetTenantId: 'T1', memberId: 'm1',
      action: 'document.read', objectRef: 'doc1', grants, groups, rules,
      revokedGrantIds: ['g1'], revision: 4, now: NOW + 1,
    });
    expect(revoked.sources.length).toBeLessThan(allowed.sources.length);
    // 结束时间不含：now 等于 endsAt 即失效
    const expired = diagnose({
      authorized: true, actorTenantId: 'T1', targetTenantId: 'T1', memberId: 'm1',
      action: 'document.read', objectRef: 'doc1', grants, groups, rules,
      now: Date.parse('2027-12-31T16:00:00Z'),
    });
    expect(expired.allowed).toBe(false);

    // 200 字错误裁剪与旧请求丢弃
    expect(normalizeErrorText('错'.repeat(300)).length).toBeLessThanOrEqual(201);
    const guard = createRequestGuard();
    const first = guard.begin();
    const second = guard.begin();
    expect(guard.accept(first)).toBe(false);
    expect(guard.accept(second)).toBe(true);
  });

  it('ac01 diagnostics page queries sources and hides body when unauthorized', () => {
    const { unmount } = render(
      <DiagnosticsPage
        phase="ready"
        authorized
        actorTenantId="T1"
        targetTenantId="T1"
        grants={grants}
        groups={groups}
        rules={rules}
        revision={3}
        now={NOW + 1}
      />,
    );
    expect(screen.getByText('授权诊断')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('成员'), { target: { value: 'm1' } });
    fireEvent.change(screen.getByLabelText('动作'), { target: { value: 'document.read' } });
    fireEvent.change(screen.getByLabelText('对象'), { target: { value: 'doc1' } });
    fireEvent.click(screen.getByRole('button', { name: '查询判定' }));
    expect(screen.getAllByText('命中有效授予').length).toBeGreaterThan(0);
    expect(screen.getByText('g1')).toBeTruthy();
    unmount();

    render(
      <DiagnosticsPage
        phase="ready"
        authorized
        actorTenantId="T1"
        targetTenantId="T2"
        grants={grants}
        groups={groups}
        rules={rules}
        now={NOW + 1}
      />,
    );
    fireEvent.change(screen.getByLabelText('成员'), { target: { value: 'm1' } });
    fireEvent.change(screen.getByLabelText('动作'), { target: { value: 'document.read' } });
    fireEvent.change(screen.getByLabelText('对象'), { target: { value: 'doc1' } });
    fireEvent.click(screen.getByRole('button', { name: '查询判定' }));
    expect(screen.getAllByText(/越域无详情/).length).toBeGreaterThan(0);
    expect(screen.queryByText('命中有效授予')).toBeNull();

    render(<DiagnosticsPage phase="unauthorized" memberId="secret-member" />);
    expect(screen.getByText('无权访问，已隐藏正文内容。')).toBeTruthy();
    expect(screen.queryByText('secret-member')).toBeNull();
  });
});
