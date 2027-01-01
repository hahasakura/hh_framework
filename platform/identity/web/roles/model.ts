/**
 * U08 角色与数据授权工作台的纯函数模型。
 * 只消费公开 DTO，不在浏览器复制授权聚合与策略引擎；
 * 写入必须先预览、核对版本与授权上限，再按原引用整批提交，未知结果只按原键查证。
 */

/** 同源 BFF 路径登记：页面与模型只引用公开契约编号，不直连内部路由。 */
export const API_PATHS = {
  session: '/v1/session', // API-006
  resources: '/v1/resources', // API-021
  results: '/v1/results', // API-086
  roles: '/v1/roles', // API-026
  roleSave: '/v1/roles/save', // API-027
  grants: '/v1/grants', // API-028
  policiesSave: '/v1/policies/save', // API-031
  permissionsMe: '/v1/permissions/me', // API-032
  diagnostics: '/v1/diagnostics', // API-033
  groups: '/v1/groups', // API-081
  policies: '/v1/policies', // API-084
} as const;

export type PrincipalKind = 'MEMBER' | 'GROUP';
export type GrantOperation = 'ADD' | 'REMOVE' | 'REAUTHORIZE';
export type Scope = 'SELF' | 'ORG' | 'ORG_SUBTREE' | 'ALL';
export type FieldUsage = 'READ' | 'WRITE' | 'SORT' | 'FILTER' | 'EXPORT';
export type FieldEffect = 'ALLOW' | 'MASK' | 'DENY';
export type BindingStatus = 'ACTIVE' | 'REVOKED' | 'STALE';
export type WriteOutcome = 'PROCESSING' | 'APPLIED' | 'FAILED' | 'UNKNOWN' | 'EXPIRED';

export interface RoleBinding {
  resourceId: string;
  generation: number;
  status: BindingStatus;
}

export interface Role {
  id: string;
  name: string;
  appId: string;
  ceiling: string[];
  conflicts: string[];
  version: number;
  enabled: boolean;
  bindings: RoleBinding[];
  bindingTotal: number;
}

export interface Grant {
  id: string;
  principalKind: PrincipalKind;
  principalId: string;
  orgId: string;
  startsAt: string;
  endsAt?: string | null;
  policyId: string;
  operation: GrantOperation;
  roleId: string;
}

export interface GrantChange {
  id?: string;
  principalKind: PrincipalKind;
  principalId: string;
  orgId: string;
  startsAt: string;
  endsAt?: string | null;
  policyId: string;
  operation: GrantOperation;
  roleId: string;
}

export interface MemberGroup {
  groupId: string;
  members: string[];
  version: number;
}

export interface GrantCandidate {
  resourceId: string;
  name: string;
  kind: string;
  enabled: boolean;
  generation: number;
  grantable: boolean;
}

export interface ScopeRule {
  policyId: string;
  actionId: string;
  scope: Scope;
  orgIds: string[];
}

export interface FieldPolicy {
  policyId: string;
  field: string;
  usage: FieldUsage;
  effect: FieldEffect;
  actionId: string;
}

export interface BindingChange {
  operation: GrantOperation;
  resourceId: string;
  expectedGeneration: number;
}

export interface GrantPreview {
  mode: 'PREVIEW';
  roleId: string;
  roleVersion: number;
  actor: string;
  tenantId: string;
  reason: string;
  added: string[];
  removed: string[];
  blocked: string[];
  unchanged: string[];
  affectedMemberCount: number;
  previewRef: string;
  previewKey: string;
  subjectDigest: string;
  createdAt: number;
  expiresAt: number;
}

export interface GrantApplyInput {
  roleId: string;
  roleVersion: number;
  actor: string;
  tenantId: string;
  reason: string;
  changes: readonly GrantChange[];
  previewRef: string;
  expectedVersion: number;
  /** 读回的最新角色版本，变化即视为并发冲突。 */
  currentRoleVersion?: number;
  now: number;
  idempotencyKey?: string;
}

export interface RoleSavePreview {
  mode: 'PREVIEW';
  roleId: string;
  roleVersion: number;
  actor: string;
  added: string[];
  reauthorized: string[];
  removed: string[];
  blocked: string[];
  affectedMemberCount: number;
  previewRef: string;
  previewKey: string;
  createdAt: number;
  expiresAt: number;
}

export interface PolicyPreview {
  mode: 'PREVIEW';
  roleId: string;
  version: number;
  actor: string;
  reason: string;
  blocked: string[];
  previewRef: string;
  previewKey: string;
  createdAt: number;
  expiresAt: number;
}

export interface DiagnosticResult {
  allowed: boolean;
  reason: string;
  sources: string[];
  revision: number;
  detailHidden: boolean;
}

const RFC3339 = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$/;
const DEFAULT_TTL_MS = 300_000;

/** 稳定序列化，用于生成预览引用与意图摘要。 */
function canonical(value: unknown): string {
  if (Array.isArray(value)) return '[' + value.map(canonical).join(',') + ']';
  if (value && typeof value === 'object') {
    const obj = value as Record<string, unknown>;
    return '{' + Object.keys(obj).sort().map((key) => JSON.stringify(key) + ':' + canonical(obj[key])).join(',') + '}';
  }
  return JSON.stringify(value ?? null);
}

/** 轻量确定性摘要：只用于前端预览引用与幂等键区分，不替代服务端摘要。 */
export function digest(value: unknown): string {
  const text = canonical(value);
  let h1 = 0x811c9dc5;
  let h2 = 0x01000193;
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    h1 = Math.imul(h1 ^ code, 0x01000193) >>> 0;
    h2 = Math.imul(h2 ^ code, 0x85ebca6b) >>> 0;
  }
  return (h1.toString(16).padStart(8, '0') + h2.toString(16).padStart(8, '0')).repeat(2);
}

/** 统一裁剪错误文案，最长 200 字，避免页面溢出。 */
export function normalizeErrorText(message: string | null | undefined): string {
  const text = String(message ?? '').replace(/\s+/g, ' ').trim() || '操作失败，请重试';
  return text.length > 200 ? text.slice(0, 200) + '…' : text;
}

export function isValidTime(value: string): boolean {
  return RFC3339.test(value) && !Number.isNaN(Date.parse(value));
}

/** Q-29：服务端判断含开始不含结束，界面显式标注时区。 */
export function validateTimeWindow(startsAt: string, endsAt?: string | null): { ok: boolean; reason?: string } {
  if (!isValidTime(startsAt)) return { ok: false, reason: '开始时间必须是带时区的 RFC3339 时间' };
  if (endsAt !== undefined && endsAt !== null && endsAt !== '') {
    if (!isValidTime(endsAt)) return { ok: false, reason: '结束时间必须是带时区的 RFC3339 时间' };
    if (Date.parse(endsAt) <= Date.parse(startsAt)) return { ok: false, reason: '结束时间必须晚于开始时间' };
  }
  return { ok: true };
}

/** 是否处于有效时间窗：含开始、不含结束。 */
export function isWithinWindow(startsAt: string, endsAt: string | null | undefined, now: number): boolean {
  const start = Date.parse(startsAt);
  if (Number.isNaN(start) || now < start) return false;
  if (endsAt) {
    const end = Date.parse(endsAt);
    if (Number.isNaN(end) || now >= end) return false;
  }
  return true;
}

/** 按指定偏移展示时间并附时区标签，避免依赖浏览器本地时区导致口径漂移。 */
export function formatTimeWithZone(iso: string, offsetLabel = 'UTC+08:00', offsetMinutes = 480): string {
  const ms = Date.parse(iso);
  if (Number.isNaN(ms)) return '无效时间';
  const shifted = new Date(ms + offsetMinutes * 60_000);
  const pad = (n: number) => String(n).padStart(2, '0');
  return (
    `${shifted.getUTCFullYear()}-${pad(shifted.getUTCMonth() + 1)}-${pad(shifted.getUTCDate())} ` +
    `${pad(shifted.getUTCHours())}:${pad(shifted.getUTCMinutes())}:${pad(shifted.getUTCSeconds())} (${offsetLabel})`
  );
}

/** 期限文案：明确标注时区与半开区间。 */
export function formatGrantWindow(
  startsAt: string,
  endsAt?: string | null,
  offsetLabel = 'UTC+08:00',
  offsetMinutes = 480,
): string {
  const start = formatTimeWithZone(startsAt, offsetLabel, offsetMinutes);
  const end = endsAt ? formatTimeWithZone(endsAt, offsetLabel, offsetMinutes) : '长期有效';
  return `${start} 至 ${end}（含开始不含结束）`;
}

/** 角色搜索：按标识与名称过滤，空关键字返回全部。 */
export function searchRoles<T extends { id: string; name: string }>(roles: readonly T[], keyword: string): T[] {
  const key = keyword.trim().toLowerCase();
  if (!key) return [...roles];
  return roles.filter((role) => role.id.toLowerCase().includes(key) || role.name.toLowerCase().includes(key));
}

/** 勾选与半选状态计算，供列表工具栏展示。 */
export function selectionState(
  selected: readonly string[],
  all: readonly string[],
): { checked: boolean; indeterminate: boolean; selectedCount: number } {
  const set = new Set(selected);
  const count = all.filter((id) => set.has(id)).length;
  return {
    checked: all.length > 0 && count === all.length,
    indeterminate: count > 0 && count < all.length,
    selectedCount: count,
  };
}

/** 主体去重键：同一成员、组织、策略与期限视为同一主体。 */
export function subjectKey(change: Pick<GrantChange, 'principalKind' | 'principalId' | 'orgId' | 'startsAt' | 'endsAt' | 'policyId'>): string {
  return [change.principalKind, change.principalId, change.orgId, change.startsAt, change.endsAt ?? '', change.policyId].join('|');
}

/** 影响人数按主体去重，成员组展开为成员后去重。 */
export function countAffectedMembers(
  changes: readonly Pick<GrantChange, 'principalKind' | 'principalId'>[],
  groups: readonly MemberGroup[] = [],
): number {
  const members = new Set<string>();
  for (const change of changes) {
    if (change.principalKind === 'MEMBER') {
      members.add(change.principalId);
    } else {
      const group = groups.find((item) => item.groupId === change.principalId);
      if (group) {
        for (const memberId of group.members) members.add(memberId);
      } else {
        members.add(`group:${change.principalId}`);
      }
    }
  }
  return members.size;
}

export interface CandidateRow {
  resourceId: string;
  name: string;
  kind: string;
  enabled: boolean;
  grantable: boolean;
  candidateGeneration: number;
  bindingGeneration: number | null;
  bindingStatus: 'NONE' | BindingStatus;
  /** 旧代绑定：默认不勾选，必须显式 REAUTHORIZE。 */
  stale: boolean;
  defaultChecked: boolean;
  recommendedOperation: 'ADD' | 'REAUTHORIZE' | 'REMOVE' | 'NONE';
}

/** API-021 当前候选与 API-026 历史绑定分开呈现，旧代绑定不默认勾选。 */
export function buildCandidateRows(
  candidates: readonly GrantCandidate[],
  bindings: readonly RoleBinding[],
): CandidateRow[] {
  const byResource = new Map(candidates.map((item) => [item.resourceId, item]));
  const rows: CandidateRow[] = [];
  for (const candidate of candidates) {
    const binding = bindings.find((item) => item.resourceId === candidate.resourceId);
    const active = binding && binding.status === 'ACTIVE';
    const stale = Boolean(active && binding!.generation !== candidate.generation);
    rows.push({
      resourceId: candidate.resourceId,
      name: candidate.name,
      kind: candidate.kind,
      enabled: candidate.enabled,
      grantable: candidate.grantable,
      candidateGeneration: candidate.generation,
      bindingGeneration: binding ? binding.generation : null,
      bindingStatus: binding ? binding.status : 'NONE',
      stale,
      defaultChecked: false,
      recommendedOperation: active ? (stale ? 'REAUTHORIZE' : 'NONE') : binding ? 'REMOVE' : 'ADD',
    });
  }
  // 仅存在于历史绑定而当前候选已下线的资源仍要展示，供合法撤销。
  for (const binding of bindings) {
    if (byResource.has(binding.resourceId)) continue;
    rows.push({
      resourceId: binding.resourceId,
      name: binding.resourceId,
      kind: 'HISTORY',
      enabled: false,
      grantable: false,
      candidateGeneration: 0,
      bindingGeneration: binding.generation,
      bindingStatus: binding.status,
      stale: binding.status === 'ACTIVE',
      defaultChecked: false,
      recommendedOperation: binding.status === 'REVOKED' ? 'NONE' : 'REMOVE',
    });
  }
  return rows;
}

export type PreviewFailureCode =
  | 'EMPTY'
  | 'OVERFLOW'
  | 'DUPLICATE'
  | 'REASON_REQUIRED'
  | 'VERSION_CONFLICT'
  | 'CEILING'
  | 'INVALID_TIME';

export interface GrantPreviewInput {
  role: Role;
  existingGrants: readonly Grant[];
  changes: readonly GrantChange[];
  candidates: readonly GrantCandidate[];
  groups?: readonly MemberGroup[];
  actor: string;
  tenantId: string;
  reason: string;
  expectedVersion: number;
  now: number;
  ttlMs?: number;
  /** 操作者可授出上限，空表示不限；超出即禁止扩大授权范围。 */
  actorCeiling?: readonly string[];
}

export type PreviewOutcome<T> = { ok: true; preview: T } | { ok: false; code: PreviewFailureCode; message: string };

/** API-028 预览：先全量校验再计算增撤，任何一项受阻都整批阻断。 */
export function previewGrants(input: GrantPreviewInput): PreviewOutcome<GrantPreview> {
  const { role, existingGrants, changes, candidates, actor, tenantId, reason, expectedVersion, now } = input;
  if (!reason.trim()) return { ok: false, code: 'REASON_REQUIRED', message: '请填写变更原因' };
  if (role.version !== expectedVersion) {
    return { ok: false, code: 'VERSION_CONFLICT', message: '角色版本已变化，请刷新后重新预览' };
  }
  if (changes.length === 0) return { ok: false, code: 'EMPTY', message: '暂无变更内容' };
  if (changes.length > 100) return { ok: false, code: 'OVERFLOW', message: '单次变更不能超过 100 项' };
  const seen = new Set<string>();
  for (const change of changes) {
    if (change.roleId !== role.id) return { ok: false, code: 'DUPLICATE', message: '变更必须绑定同一角色' };
    const key = subjectKey(change);
    if (seen.has(key)) return { ok: false, code: 'DUPLICATE', message: '同一主体重复出现' };
    seen.add(key);
    const time = validateTimeWindow(change.startsAt, change.endsAt);
    if (!time.ok) return { ok: false, code: 'INVALID_TIME', message: time.reason ?? '时间窗无效' };
  }
  if (input.actorCeiling && input.actorCeiling.length > 0) {
    const ceiling = new Set(input.actorCeiling);
    for (const resourceId of role.ceiling) {
      if (!ceiling.has(resourceId)) {
        return { ok: false, code: 'CEILING', message: '禁止扩大授权范围：角色超出操作者上限' };
      }
    }
  }
  const candidateMap = new Map(candidates.map((item) => [item.resourceId, item]));
  const bindingMap = new Map(role.bindings.map((item) => [item.resourceId, item]));
  const added: string[] = [];
  const removed: string[] = [];
  const blocked: string[] = [];
  const unchanged: string[] = [];
  const affected: GrantChange[] = [];

  for (const change of changes) {
    const key = subjectKey(change);
    const resourceId = change.policyId;
    const candidate = candidateMap.get(resourceId);
    const binding = bindingMap.get(resourceId);
    const existing = existingGrants.find(
      (grant) => grant.roleId === role.id && subjectKey(grant) === key && grant.operation !== 'REMOVE',
    );
    if (change.operation === 'REMOVE') {
      // 撤销只比较绑定代次与角色版本，不因目录关闭或换代受阻。
      if (!existing && !binding) {
        blocked.push(key);
        continue;
      }
      removed.push(existing?.id ?? change.id ?? key);
      affected.push(change);
      continue;
    }
    const usable = Boolean(candidate && candidate.enabled && candidate.grantable);
    if (!usable) {
      blocked.push(key);
      continue;
    }
    const staleBinding = Boolean(binding && binding.status === 'ACTIVE' && binding.generation !== candidate!.generation);
    if (change.operation === 'ADD') {
      if (existing) {
        unchanged.push(existing.id);
        continue;
      }
      if (staleBinding) {
        // 旧代未撤销绑定禁止用 ADD 覆盖，必须显式 REAUTHORIZE。
        blocked.push(key);
        continue;
      }
      added.push(change.id ?? key);
      affected.push(change);
      continue;
    }
    // REAUTHORIZE 仅允许显式确认的旧代绑定。
    if (staleBinding) {
      added.push(existing?.id ?? change.id ?? key);
      affected.push(change);
    } else if (existing) {
      unchanged.push(existing.id);
    } else {
      blocked.push(key);
    }
  }

  // 集合互斥：blocked 优先，同一标识不得同时出现在多个集合。
  const blockedSet = new Set(blocked);
  const cleanAdded = added.filter((id) => !blockedSet.has(id));
  const cleanRemoved = removed.filter((id) => !blockedSet.has(id) && !cleanAdded.includes(id));
  const cleanUnchanged = unchanged.filter((id) => !blockedSet.has(id) && !cleanAdded.includes(id) && !cleanRemoved.includes(id));

  const subjectDigest = digest({
    roleId: role.id,
    roleVersion: role.version,
    actor,
    tenantId,
    reason: reason.trim(),
    changes: changes.map((change) => ({ ...change, id: undefined })),
  });
  const previewRef = 'pv_' + digest({ subjectDigest, now, actor, tenantId });
  const previewKey = 'idem_pv_' + digest({ subjectDigest, previewRef });
  return {
    ok: true,
    preview: {
      mode: 'PREVIEW',
      roleId: role.id,
      roleVersion: role.version,
      actor,
      tenantId,
      reason: reason.trim(),
      added: cleanAdded,
      removed: cleanRemoved,
      blocked: blockedSet.size ? blocked : [],
      unchanged: cleanUnchanged,
      affectedMemberCount: countAffectedMembers(affected, input.groups),
      previewRef,
      previewKey,
      subjectDigest,
      createdAt: now,
      expiresAt: now + (input.ttlMs ?? DEFAULT_TTL_MS),
    },
  };
}

export interface ApplyFailure {
  ok: false;
  status: 400 | 403 | 409;
  code: string;
  message: string;
  zeroWrite: true;
}

export type ApplyOutcome =
  | ApplyFailure
  | {
      ok: true;
      status: 200;
      zeroWrite: false;
      added: string[];
      removed: string[];
      version: number;
      requestId: string;
      applyKey: string;
      audit: { action: 'GRANTS_APPLY'; addedCount: number; removedCount: number; requestId: string };
    };

/** 校验 APPLY 与预览绑定：身份、租户、角色、版本、原因、主体与预览引用必须一致。 */
export function validateGrantApply(preview: GrantPreview, input: GrantApplyInput): ApplyFailure | { ok: true } {
  if (input.actor !== preview.actor) {
    return { ok: false, status: 403, code: 'ACTOR_CHANGED', message: '操作者已变化，请重新预览', zeroWrite: true };
  }
  if (input.tenantId !== preview.tenantId) {
    return { ok: false, status: 403, code: 'TENANT_CHANGED', message: '租户上下文已变化，请重新预览', zeroWrite: true };
  }
  if (input.roleId !== preview.roleId) {
    return { ok: false, status: 409, code: 'ROLE_CHANGED', message: '角色已切换，请重新预览', zeroWrite: true };
  }
  const currentVersion = input.currentRoleVersion ?? preview.roleVersion;
  if (
    input.expectedVersion !== preview.roleVersion ||
    input.roleVersion !== preview.roleVersion ||
    currentVersion !== preview.roleVersion
  ) {
    return { ok: false, status: 409, code: 'VERSION_CONFLICT', message: '数据版本冲突，请刷新后重新预览', zeroWrite: true };
  }
  if (input.reason.trim() !== preview.reason) {
    return { ok: false, status: 409, code: 'REASON_CHANGED', message: '变更原因已修改，请重新预览', zeroWrite: true };
  }
  const digestNow = digest({
    roleId: input.roleId,
    roleVersion: input.roleVersion,
    actor: input.actor,
    tenantId: input.tenantId,
    reason: input.reason.trim(),
    changes: input.changes.map((change) => ({ ...change, id: undefined })),
  });
  if (digestNow !== preview.subjectDigest) {
    return { ok: false, status: 409, code: 'INTENT_CHANGED', message: '变更内容已修改，请重新预览', zeroWrite: true };
  }
  if (input.previewRef !== preview.previewRef) {
    return { ok: false, status: 409, code: 'PREVIEW_MISMATCH', message: '预览引用不匹配，请重新预览', zeroWrite: true };
  }
  if (input.now >= preview.expiresAt) {
    return { ok: false, status: 409, code: 'PREVIEW_EXPIRED', message: '预览已过期，请重新预览', zeroWrite: true };
  }
  if (preview.blocked.length > 0) {
    return { ok: false, status: 409, code: 'BLOCKED', message: '存在受阻项，整批禁止提交', zeroWrite: true };
  }
  if (input.idempotencyKey && input.idempotencyKey === preview.previewKey) {
    return { ok: false, status: 400, code: 'SAME_KEY', message: '提交必须使用与预览不同的幂等键', zeroWrite: true };
  }
  return { ok: true };
}

/** API-028 提交：校验失败整批零写；成功返回新版本、审计计数与独立提交幂等键。 */
export function applyGrants(preview: GrantPreview, input: GrantApplyInput): ApplyOutcome {
  const check = validateGrantApply(preview, input);
  if (!check.ok) return check;
  const applyKey = input.idempotencyKey ?? 'idem_ap_' + digest({ previewRef: preview.previewRef, actor: input.actor, tenantId: input.tenantId });
  const requestId = 'req_' + digest({ applyKey, previewRef: preview.previewRef }).slice(0, 12);
  return {
    ok: true,
    status: 200,
    zeroWrite: false,
    added: [...preview.added],
    removed: [...preview.removed],
    version: preview.roleVersion + 1,
    requestId,
    applyKey,
    audit: { action: 'GRANTS_APPLY', addedCount: preview.added.length, removedCount: preview.removed.length, requestId },
  };
}

/** 成功后读回授权列表，确保页面数量与后端审计计数一致。 */
export function applyGrantsToState(
  grants: readonly Grant[],
  preview: GrantPreview,
  changes: readonly GrantChange[],
  outcome: ApplyOutcome,
): Grant[] {
  if (!outcome.ok) return [...grants];
  const next = grants.filter((grant) => !outcome.removed.includes(grant.id));
  for (const change of changes) {
    if (change.operation === 'REMOVE') continue;
    const key = subjectKey(change);
    if (!preview.added.includes(change.id ?? key) && !preview.added.includes(key)) continue;
    if (next.some((grant) => subjectKey(grant) === key && grant.operation !== 'REMOVE')) continue;
    next.push({ ...change, id: change.id ?? `grant_${digest(key).slice(0, 10)}` });
  }
  return next;
}

export interface WriteResolution {
  action: 'WAIT_AND_READBACK' | 'LOOKUP_ORIGINAL_KEY' | 'READBACK' | 'RETRY_SAFE' | 'REPREVIEW';
  canRepeatWrite: boolean;
  canSubmit: boolean;
  stopAutoRetry: boolean;
}

/** EC332：未知先查原键回执，不重复写入；各状态给出明确动作。 */
export function resolveWriteOutcome(outcome: WriteOutcome): WriteResolution {
  switch (outcome) {
    case 'PROCESSING':
      return { action: 'WAIT_AND_READBACK', canRepeatWrite: false, canSubmit: false, stopAutoRetry: false };
    case 'UNKNOWN':
      return { action: 'LOOKUP_ORIGINAL_KEY', canRepeatWrite: false, canSubmit: false, stopAutoRetry: false };
    case 'APPLIED':
      return { action: 'READBACK', canRepeatWrite: false, canSubmit: false, stopAutoRetry: false };
    case 'FAILED':
      return { action: 'RETRY_SAFE', canRepeatWrite: true, canSubmit: true, stopAutoRetry: false };
    case 'EXPIRED':
    default:
      return { action: 'REPREVIEW', canRepeatWrite: false, canSubmit: false, stopAutoRetry: true };
  }
}

/** API-086 回执字段校验：仅 APPLIED 返 result_ref，仅 FAILED 返 reason_code。 */
export function validateLookupPayload(
  status: WriteOutcome,
  payload: { resultRef?: string | null; reasonCode?: string | null },
): { ok: boolean; reason?: string } {
  const hasRef = Boolean(payload.resultRef);
  const hasReason = Boolean(payload.reasonCode);
  if (status === 'APPLIED') {
    if (!hasRef) return { ok: false, reason: 'APPLIED 必须返回 result_ref' };
    if (hasReason) return { ok: false, reason: 'APPLIED 禁止返回 reason_code' };
    return { ok: true };
  }
  if (status === 'FAILED') {
    if (!hasReason) return { ok: false, reason: 'FAILED 必须返回 reason_code' };
    if (hasRef) return { ok: false, reason: 'FAILED 禁止返回 result_ref' };
    return { ok: true };
  }
  if (hasRef || hasReason) return { ok: false, reason: 'PROCESSING、UNKNOWN、EXPIRED 禁止返回 result_ref 与 reason_code' };
  return { ok: true };
}

/** API-027 角色保存预览：binding_changes 按资源唯一，先全量校验再给差量。 */
export function previewRoleSave(input: {
  role: Role;
  expectedVersion: number;
  bindingChanges: readonly BindingChange[];
  candidates: readonly GrantCandidate[];
  grants?: readonly Grant[];
  groups?: readonly MemberGroup[];
  actor: string;
  now: number;
  ttlMs?: number;
}): PreviewOutcome<RoleSavePreview> {
  const { role, expectedVersion, bindingChanges, candidates, actor, now } = input;
  if (role.version !== expectedVersion) {
    return { ok: false, code: 'VERSION_CONFLICT', message: '角色版本已变化，请刷新后重新预览' };
  }
  if (bindingChanges.length === 0) return { ok: false, code: 'EMPTY', message: '暂无绑定变更' };
  if (bindingChanges.length > 100) return { ok: false, code: 'OVERFLOW', message: '单次绑定变更不能超过 100 项' };
  const seen = new Set<string>();
  for (const change of bindingChanges) {
    if (seen.has(change.resourceId)) return { ok: false, code: 'DUPLICATE', message: '同一资源重复出现' };
    seen.add(change.resourceId);
  }
  const candidateMap = new Map(candidates.map((item) => [item.resourceId, item]));
  const bindingMap = new Map(role.bindings.map((item) => [item.resourceId, item]));
  const added: string[] = [];
  const reauthorized: string[] = [];
  const removed: string[] = [];
  const blocked: string[] = [];
  for (const change of bindingChanges) {
    const candidate = candidateMap.get(change.resourceId);
    const binding = bindingMap.get(change.resourceId);
    if (change.operation === 'REMOVE') {
      if (!binding || binding.status === 'REVOKED') blocked.push(change.resourceId);
      else removed.push(change.resourceId);
      continue;
    }
    if (change.operation === 'ADD') {
      if (!candidate || !candidate.enabled || !candidate.grantable) {
        blocked.push(change.resourceId);
        continue;
      }
      if (binding && binding.status === 'ACTIVE') {
        // 旧代绑定必须显式 REAUTHORIZE，禁止 ADD 自动迁移。
        blocked.push(change.resourceId);
        continue;
      }
      if (change.expectedGeneration !== candidate.generation) {
        blocked.push(change.resourceId);
        continue;
      }
      added.push(change.resourceId);
      continue;
    }
    if (binding && binding.status === 'ACTIVE' && candidate && candidate.enabled && candidate.grantable && change.expectedGeneration === candidate.generation) {
      reauthorized.push(change.resourceId);
    } else {
      blocked.push(change.resourceId);
    }
  }
  const affectedMemberCount = countAffectedMembers(
    (input.grants ?? []).filter((grant) => grant.roleId === role.id),
    input.groups ?? [],
  );
  const previewRef = 'rpv_' + digest({ roleId: role.id, version: role.version, bindingChanges, actor, now });
  return {
    ok: true,
    preview: {
      mode: 'PREVIEW',
      roleId: role.id,
      roleVersion: role.version,
      actor,
      added,
      reauthorized,
      removed,
      blocked,
      affectedMemberCount,
      previewRef,
      previewKey: 'idem_rpv_' + digest({ previewRef }),
      createdAt: now,
      expiresAt: now + (input.ttlMs ?? DEFAULT_TTL_MS),
    },
  };
}

/** API-027 提交：复用同一预览引用与正文，阻断或过期不得 APPLY。 */
export function applyRoleSave(
  preview: RoleSavePreview,
  input: {
    role: Role;
    expectedVersion: number;
    bindingChanges: readonly BindingChange[];
    previewRef: string;
    actor: string;
    now: number;
    idempotencyKey?: string;
  },
): { ok: true; version: number; roleId: string; applyKey: string } | ApplyFailure {
  if (input.actor !== preview.actor) {
    return { ok: false, status: 403, code: 'ACTOR_CHANGED', message: '操作者已变化，请重新预览', zeroWrite: true };
  }
  if (input.role.version !== preview.roleVersion || input.expectedVersion !== preview.roleVersion) {
    return { ok: false, status: 409, code: 'VERSION_CONFLICT', message: '数据版本冲突，请刷新后重新预览', zeroWrite: true };
  }
  if (input.previewRef !== preview.previewRef) {
    return { ok: false, status: 409, code: 'PREVIEW_MISMATCH', message: '预览引用不匹配，请重新预览', zeroWrite: true };
  }
  if (input.now >= preview.expiresAt) {
    return { ok: false, status: 409, code: 'PREVIEW_EXPIRED', message: '预览已过期，请重新预览', zeroWrite: true };
  }
  if (preview.blocked.length > 0) {
    return { ok: false, status: 409, code: 'BLOCKED', message: '存在阻断项，整批禁止提交', zeroWrite: true };
  }
  const applyKey = input.idempotencyKey ?? 'idem_rap_' + digest({ previewRef: preview.previewRef });
  if (applyKey === preview.previewKey) {
    return { ok: false, status: 400, code: 'SAME_KEY', message: '提交必须使用与预览不同的幂等键', zeroWrite: true };
  }
  return { ok: true, version: preview.roleVersion + 1, roleId: preview.roleId, applyKey };
}

/** API-031/084 策略预览：范围与字段单独版本确认，禁止与角色保存伪装成一次提交。 */
export function previewPolicies(input: {
  roleId: string;
  version: number;
  expectedVersion: number;
  rules: readonly ScopeRule[];
  fields: readonly FieldPolicy[];
  reason: string;
  actor: string;
  now: number;
  ttlMs?: number;
}): PreviewOutcome<PolicyPreview> {
  const { roleId, version, expectedVersion, rules, fields, reason, actor, now } = input;
  if (!reason.trim()) return { ok: false, code: 'REASON_REQUIRED', message: '请填写变更原因' };
  if (version !== expectedVersion) {
    return { ok: false, code: 'VERSION_CONFLICT', message: '策略版本已变化，请重新读取' };
  }
  const blocked: string[] = [];
  const ruleKeys = new Set<string>();
  for (const rule of rules) {
    const key = `${rule.policyId}:${rule.actionId}`;
    if (ruleKeys.has(key)) blocked.push(rule.policyId);
    ruleKeys.add(key);
    if (!rule.orgIds.every((id) => id.trim().length > 0)) blocked.push(rule.policyId);
  }
  const fieldKeys = new Set<string>();
  for (const field of fields) {
    const key = `${field.policyId}:${field.actionId}:${field.field}:${field.usage}`;
    if (fieldKeys.has(key)) blocked.push(field.policyId);
    fieldKeys.add(key);
    if (!field.actionId.trim() || !field.field.trim()) blocked.push(field.policyId);
  }
  const previewRef = 'polpv_' + digest({ roleId, version, rules, fields, reason: reason.trim(), actor, now });
  return {
    ok: true,
    preview: {
      mode: 'PREVIEW',
      roleId,
      version,
      actor,
      reason: reason.trim(),
      blocked: [...new Set(blocked)],
      previewRef,
      previewKey: 'idem_polpv_' + digest({ previewRef }),
      createdAt: now,
      expiresAt: now + (input.ttlMs ?? DEFAULT_TTL_MS),
    },
  };
}

/** API-031 提交：策略独立幂等键，版本冲突或阻断整批零写。 */
export function applyPolicies(
  preview: PolicyPreview,
  input: {
    roleId: string;
    version: number;
    expectedVersion: number;
    reason: string;
    previewRef: string;
    actor: string;
    now: number;
    idempotencyKey?: string;
  },
): { ok: true; version: number; roleId: string; applyKey: string } | ApplyFailure {
  if (input.actor !== preview.actor) {
    return { ok: false, status: 403, code: 'ACTOR_CHANGED', message: '操作者已变化，请重新预览', zeroWrite: true };
  }
  if (input.roleId !== preview.roleId || input.version !== preview.version || input.expectedVersion !== preview.version) {
    return { ok: false, status: 409, code: 'VERSION_CONFLICT', message: '策略版本冲突，请重新读取', zeroWrite: true };
  }
  if (input.reason.trim() !== preview.reason) {
    return { ok: false, status: 409, code: 'REASON_CHANGED', message: '变更原因已修改，请重新预览', zeroWrite: true };
  }
  if (input.previewRef !== preview.previewRef) {
    return { ok: false, status: 409, code: 'PREVIEW_MISMATCH', message: '预览引用不匹配，请重新预览', zeroWrite: true };
  }
  if (input.now >= preview.expiresAt) {
    return { ok: false, status: 409, code: 'PREVIEW_EXPIRED', message: '预览已过期，请重新预览', zeroWrite: true };
  }
  if (preview.blocked.length > 0) {
    return { ok: false, status: 409, code: 'BLOCKED', message: '存在阻断项，整批禁止提交', zeroWrite: true };
  }
  const applyKey = input.idempotencyKey ?? 'idem_polap_' + digest({ previewRef: preview.previewRef });
  if (applyKey === preview.previewKey) {
    return { ok: false, status: 400, code: 'SAME_KEY', message: '提交必须使用与预览不同的幂等键', zeroWrite: true };
  }
  return { ok: true, version: preview.version + 1, roleId: preview.roleId, applyKey };
}

/** 字段策略按命中行合并：DENY 优先于 MASK，MASK 优先于 ALLOW；不拼接未命中字段。 */
export function mergeFieldEffect(
  fields: readonly FieldPolicy[],
  actionId: string,
  fieldName: string,
  usage: FieldUsage,
): FieldEffect | null {
  const hits = fields.filter(
    (item) => item.actionId === actionId && item.field === fieldName && item.usage === usage,
  );
  if (hits.length === 0) return null;
  if (hits.some((item) => item.effect === 'DENY')) return 'DENY';
  if (hits.some((item) => item.effect === 'MASK')) return 'MASK';
  return 'ALLOW';
}

/** 页面字段授权视图：只对命中行给结论，未知字段保持 null，不拼接额外字段。 */
export function resolveVisibleFields(
  fields: readonly FieldPolicy[],
  actionId: string,
  candidates: readonly string[],
  usage: FieldUsage = 'READ',
): { visible: string[]; masked: string[]; denied: string[]; unknown: string[] } {
  const visible: string[] = [];
  const masked: string[] = [];
  const denied: string[] = [];
  const unknown: string[] = [];
  for (const fieldName of candidates) {
    const effect = mergeFieldEffect(fields, actionId, fieldName, usage);
    if (effect === 'ALLOW') visible.push(fieldName);
    else if (effect === 'MASK') masked.push(fieldName);
    else if (effect === 'DENY') denied.push(fieldName);
    else unknown.push(fieldName);
  }
  return { visible, masked, denied, unknown };
}

/** PAGE-010 我的权限：切租户刷新，且不能指定其他成员。 */
export function resolveMyPermissions(input: {
  sessionMemberId: string;
  requestedMemberId?: string;
  tenantId: string;
  permissionsByTenant: Record<string, { actions: string[]; revision: number }>;
}): { ok: boolean; code?: string; actions: string[]; revision: number } {
  if (input.requestedMemberId && input.requestedMemberId !== input.sessionMemberId) {
    return { ok: false, code: 'MEMBER_FORBIDDEN', actions: [], revision: 0 };
  }
  const current = input.permissionsByTenant[input.tenantId];
  if (!current) return { ok: true, actions: [], revision: 0 };
  return { ok: true, actions: [...current.actions], revision: current.revision };
}

/** PAGE-011 授权诊断：仅受权且同域返回来源，越域无详情，撤权后来源减少。 */
export function diagnose(input: {
  authorized: boolean;
  actorTenantId: string;
  targetTenantId: string;
  memberId: string;
  action: string;
  objectRef: string;
  grants: readonly Grant[];
  groups?: readonly MemberGroup[];
  rules?: readonly ScopeRule[];
  revokedGrantIds?: readonly string[];
  revision?: number;
  now: number;
  objectOwnerId?: string;
}): DiagnosticResult {
  const hidden: DiagnosticResult = { allowed: false, reason: '越域无详情', sources: [], revision: 0, detailHidden: true };
  if (!input.authorized || input.actorTenantId !== input.targetTenantId) return hidden;
  const revoked = new Set(input.revokedGrantIds ?? []);
  const groups = input.groups ?? [];
  const memberGroups = groups.filter((group) => group.members.includes(input.memberId)).map((group) => group.groupId);
  const sources: string[] = [];
  for (const grant of input.grants) {
    if (revoked.has(grant.id)) continue;
    if (grant.operation === 'REMOVE') continue;
    if (!isWithinWindow(grant.startsAt, grant.endsAt, input.now)) continue;
    const isMember =
      (grant.principalKind === 'MEMBER' && grant.principalId === input.memberId) ||
      (grant.principalKind === 'GROUP' && memberGroups.includes(grant.principalId));
    if (!isMember) continue;
    const rule = (input.rules ?? []).find(
      (item) => item.policyId === grant.policyId && item.actionId === input.action,
    );
    if (input.rules && input.rules.length > 0) {
      if (!rule) continue;
      if (rule.scope === 'SELF' && input.objectOwnerId && input.objectOwnerId !== input.memberId) continue;
      if ((rule.scope === 'ORG' || rule.scope === 'ORG_SUBTREE') && !rule.orgIds.includes(grant.orgId)) continue;
    } else if (grant.policyId !== input.action) {
      continue;
    }
    sources.push(grant.id);
  }
  const sorted = [...new Set(sources)].sort();
  return {
    allowed: sorted.length > 0,
    reason: sorted.length > 0 ? '命中有效授予' : '未命中有效授予',
    sources: sorted,
    revision: input.revision ?? 0,
    detailHidden: false,
  };
}

/** 切换角色前检查未保存修改，返回是否需要确认。 */
export function requestRoleSwitch(
  currentRoleId: string,
  nextRoleId: string,
  dirty: boolean,
): { action: 'switch' | 'confirm'; targetRoleId: string } {
  if (currentRoleId === nextRoleId) return { action: 'switch', targetRoleId: nextRoleId };
  return { action: dirty ? 'confirm' : 'switch', targetRoleId: nextRoleId };
}

/** 旧请求序号守卫：只接受最新请求，迟到响应直接丢弃。 */
export function createRequestGuard(): {
  begin: () => number;
  accept: (ticket: number) => boolean;
} {
  let current = 0;
  return {
    begin: () => {
      current += 1;
      return current;
    },
    accept: (ticket: number) => ticket === current,
  };
}
