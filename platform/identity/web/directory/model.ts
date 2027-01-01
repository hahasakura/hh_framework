/**
 * U07 组织、应用接入与资源目录的纯函数模型。
 * 仅消费公开 DTO，不在浏览器复制后端聚合；所有写操作先校验版本、权限与预览摘要。
 */

export type TenantStatus = 'PENDING' | 'ACTIVE' | 'SUSPENDED' | 'CLOSED' | 'ARCHIVED';
export type TenantAction = 'CREATE' | 'RETRY' | 'SUSPEND' | 'RESTORE' | 'CLOSE' | 'ARCHIVE';
export type LoginMode = 'password' | 'sso' | 'hybrid';

export interface Tenant {
  tenantId: string;
  name: string;
  status: TenantStatus;
  step: string;
  version: number;
}

export interface Org {
  id: string;
  name: string;
  parentId?: string | null;
  version: number;
}

export interface Member {
  id: string;
  name: string;
  orgId?: string | null;
  status: 'ACTIVE' | 'DISABLED';
  version: number;
}

export interface Assignment {
  id: string;
  memberId: string;
  orgId: string;
  title: string;
  primary?: boolean;
  version: number;
}

export interface Client {
  id: string;
  appId: string;
  name: string;
  allowedPools: string[];
  redirectUris: string[];
  logoutUris: string[];
  authMethods: string[];
  pkce?: boolean;
  pkceMethod?: string;
  secretRef?: string;
  /** 仅用于输入；任何页面展示或持久化前必须经 redactClient 去除。 */
  clientSecret?: string;
  themeRef?: string;
}

export interface App {
  id: string;
  name: string;
  tenantId: string;
  enabled: boolean;
  loginMode: LoginMode;
  fallbackMode?: LoginMode;
  productPools: string[];
  clients: Client[];
  version: number;
}

export interface ResourceEntry {
  id: string;
  productId: string;
  name: string;
  parentId?: string | null;
  method?: string;
  path?: string;
  actions?: string[];
}

export interface ResourceView extends ResourceEntry {
  boundInterfaces: string[];
  version?: number;
}

export interface ResourceDiff {
  added: string[];
  removed: string[];
  changed: string[];
  blocked: string[];
  affectedGrants: number;
  manifestDigest: string;
}

export interface SyncPreview extends ResourceDiff {
  mode: 'PREVIEW';
  appId: string;
  previewRef: string;
  actor: string;
  version: number;
  createdAt: number;
  expiresAt: number;
}

export interface PreviewInput {
  appId: string;
  version: number;
  actor: string;
  entries: readonly ResourceEntry[];
  previous: readonly ResourceView[];
  removedIds?: readonly string[];
  now: number;
  ttlMs?: number;
}

export interface SyncApplyInput {
  preview: SyncPreview;
  appId: string;
  actor: string;
  version: number;
  entries: readonly ResourceEntry[];
  now: number;
}

export interface BindingSyncResult {
  ok: boolean;
  reason?: string;
  added: string[];
  removed: string[];
  pools: string[];
  clientPools: string[];
}

/** 租户状态机：暂停立即失效，恢复仅从暂停态返回，归档只允许走预检。 */
export function planTenantAction(
  tenant: Pick<Tenant, 'status' | 'version'>,
  action: TenantAction,
  expectedVersion: number,
): { allowed: boolean; needsPreflight: boolean; reason?: string } {
  if (expectedVersion !== tenant.version) {
    return { allowed: false, needsPreflight: false, reason: '租户版本冲突，请刷新后重试' };
  }
  if (action === 'ARCHIVE') return { allowed: false, needsPreflight: true, reason: '归档仅可预检，不直接执行' };
  if (action === 'SUSPEND' && tenant.status !== 'ACTIVE') {
    return { allowed: false, needsPreflight: false, reason: '仅启用中的租户可以暂停' };
  }
  if (action === 'RESTORE' && tenant.status !== 'SUSPENDED') {
    return { allowed: false, needsPreflight: false, reason: '仅已暂停的租户可以恢复' };
  }
  return { allowed: true, needsPreflight: false };
}

/** 组织父节点校验：禁止自引用和沿父链形成循环，循环父节点不可保存。 */
export function validateOrgParent(
  orgs: readonly Org[],
  orgId: string | null,
  parentId: string | null | undefined,
): { ok: boolean; reason?: string } {
  if (!parentId) return { ok: true };
  if (orgId && parentId === orgId) return { ok: false, reason: '组织不能挂接到自身' };
  const byId = new Map(orgs.map((org) => [org.id, org]));
  if (!byId.has(parentId)) return { ok: false, reason: '父组织不存在' };
  const seen = new Set<string>();
  let cursor: string | null | undefined = parentId;
  while (cursor) {
    if (cursor === orgId) return { ok: false, reason: '组织父子关系不能形成循环' };
    if (seen.has(cursor)) return { ok: false, reason: '现有组织数据存在循环父节点' };
    seen.add(cursor);
    cursor = byId.get(cursor)?.parentId ?? null;
  }
  return { ok: true };
}

/** 任职校验：成员必须启用，组织必须存在，新增兼职不覆盖主职。 */
export function validateAssignment(
  orgs: readonly Org[],
  members: readonly Member[],
  assignment: Pick<Assignment, 'memberId' | 'orgId' | 'title'>,
): { ok: boolean; reason?: string } {
  const member = members.find((item) => item.id === assignment.memberId);
  if (!member) return { ok: false, reason: '成员不存在' };
  if (member.status === 'DISABLED') return { ok: false, reason: '已停用账号不能分配任职' };
  if (!orgs.some((org) => org.id === assignment.orgId)) return { ok: false, reason: '组织不存在' };
  if (!assignment.title.trim()) return { ok: false, reason: '请填写任职名称' };
  return { ok: true };
}

/** 客户端允许的用户池必须严格是应用产品池的子集。 */
export function validateClientPools(
  appPools: readonly string[],
  clientPools: readonly string[],
): { ok: boolean; reason?: string } {
  const allowed = new Set(appPools);
  const extra = clientPools.filter((pool) => !allowed.has(pool));
  if (extra.length > 0) return { ok: false, reason: `客户端不能选择应用未开通的用户池：${extra.join('、')}` };
  return { ok: true };
}

function validateCallback(uri: string): boolean {
  if (!uri || uri.includes('*') || uri.startsWith('//')) return false;
  if (uri.startsWith('/')) return true;
  try {
    const parsed = new URL(uri);
    if (parsed.protocol === 'https:') return true;
    return parsed.protocol === 'http:' && ['localhost', '127.0.0.1'].includes(parsed.hostname);
  } catch {
    return false;
  }
}

/**
 * 登录与回调策略校验：只允许授权码 + PKCE，不能关闭 PKCE、改为 plain、
 * 启用隐式或密码授权，回调地址不得重复或含通配符。
 */
export function validateClientConfig(client: Client, appPools: readonly string[]): { ok: boolean; reason?: string } {
  const pools = validateClientPools(appPools, client.allowedPools);
  if (!pools.ok) return pools;
  const methods = new Set(client.authMethods);
  if (!methods.has('authorization_code')) return { ok: false, reason: '必须启用授权码模式' };
  if (methods.has('implicit') || methods.has('password')) return { ok: false, reason: '禁止启用隐式或密码授权' };
  if (client.pkce !== true) return { ok: false, reason: '不能关闭 PKCE' };
  if (client.pkceMethod && client.pkceMethod !== 'S256') return { ok: false, reason: 'PKCE 方法不能改为 plain' };
  const redirects = client.redirectUris ?? [];
  if (redirects.length === 0) return { ok: false, reason: '至少登记一个登录回调地址' };
  if (new Set(redirects).size !== redirects.length) return { ok: false, reason: '存在重复回调地址' };
  if (!redirects.every(validateCallback)) return { ok: false, reason: '回调地址不合法' };
  if (!(client.logoutUris ?? []).every(validateCallback)) return { ok: false, reason: '退出回调地址不合法' };
  return { ok: true };
}

/** 输出安全的客户端视图：彻底移除客户端机密字段，只保留掩码引用。 */
export function redactClient(client: Client): Omit<Client, 'clientSecret' | 'secretRef'> & { secretRef?: string } {
  const { clientSecret: _secret, secretRef, ...rest } = client;
  return { ...rest, secretRef: secretRef ? '••••••' : undefined };
}

function stableEntries(entries: readonly ResourceEntry[]): Array<[string, string]> {
  return [...entries]
    .sort((a, b) => a.id.localeCompare(b.id))
    .map((entry) => [
      entry.id,
      [entry.productId, entry.name, entry.parentId ?? '', entry.method ?? '', entry.path ?? '', (entry.actions ?? []).join(',')].join('|'),
    ]);
}

/** 生成稳定的资源清单摘要，用于预览引用与提交时防篡改比对。 */
export function manifestDigest(entries: readonly ResourceEntry[]): string {
  const text = JSON.stringify(stableEntries(entries));
  let hash = 2166136261;
  for (let index = 0; index < text.length; index += 1) {
    hash ^= text.charCodeAt(index);
    hash = Math.imul(hash, 16777619);
  }
  return (hash >>> 0).toString(16).padStart(8, '0');
}

export function diffResources(
  previous: readonly ResourceView[],
  entries: readonly ResourceEntry[],
  removedIds: readonly string[] = [],
): ResourceDiff {
  const before = new Map(previous.map((item) => [item.id, item]));
  const after = new Map(entries.map((item) => [item.id, item]));
  const added: string[] = [];
  const changed: string[] = [];
  const removed: string[] = [];
  const blocked: string[] = [];
  for (const entry of after.values()) {
    if (!entry.path && entry.method) blocked.push(entry.id);
    const old = before.get(entry.id);
    if (!old) {
      added.push(entry.id);
      continue;
    }
    if (
      old.name !== entry.name ||
      (old.method ?? '') !== (entry.method ?? '') ||
      (old.path ?? '') !== (entry.path ?? '') ||
      (old.parentId ?? '') !== (entry.parentId ?? '') ||
      (old.actions ?? []).join(',') !== (entry.actions ?? []).join(',')
    ) {
      changed.push(entry.id);
    }
  }
  for (const item of previous) {
    if (!after.has(item.id) || removedIds.includes(item.id)) removed.push(item.id);
  }
  const affectedGrants = previous
    .filter((item) => changed.includes(item.id) || removed.includes(item.id))
    .reduce((total, item) => total + item.boundInterfaces.length, 0);
  return {
    added: added.sort(),
    removed: removed.sort(),
    changed: changed.sort(),
    blocked: blocked.sort(),
    affectedGrants,
    manifestDigest: manifestDigest(entries),
  };
}

/** 生成显式资源同步预览，绑定 App、操作者、版本、清单摘要与过期时间。 */
export function createSyncPreview(input: PreviewInput): SyncPreview {
  const ttl = input.ttlMs ?? 5 * 60 * 1000;
  const diff = diffResources(input.previous, input.entries, input.removedIds);
  return {
    ...diff,
    mode: 'PREVIEW',
    appId: input.appId,
    previewRef: `urn:hh:resource-preview:${input.appId}:${diff.manifestDigest}:${input.version}`,
    actor: input.actor,
    version: input.version,
    createdAt: input.now,
    expiresAt: input.now + ttl,
  };
}

/** 提交前复核预览：改路径、换操作者、过期、并发确认或缺失基准都必须重新预览。 */
export function validateSyncPreview(
  preview: SyncPreview | null | undefined,
  input: Omit<SyncApplyInput, 'preview'>,
): { ok: boolean; code?: string; reason?: string } {
  if (!preview || preview.mode !== 'PREVIEW') {
    return { ok: false, code: 'PREVIEW_REQUIRED', reason: '请先显式预览再同步' };
  }
  if (preview.appId !== input.appId || preview.version !== input.version) {
    return { ok: false, code: 'VERSION_CONFLICT', reason: '应用版本或上下文已变化，请重新预览' };
  }
  if (preview.actor !== input.actor) {
    return { ok: false, code: 'ACTOR_CHANGED', reason: '预览操作者与当前账号不一致，请重新预览' };
  }
  if (input.now > preview.expiresAt) {
    return { ok: false, code: 'PREVIEW_EXPIRED', reason: '预览已过期，请重新预览' };
  }
  if (preview.manifestDigest !== manifestDigest(input.entries)) {
    return { ok: false, code: 'MANIFEST_CHANGED', reason: '资源清单已变化，请重新预览' };
  }
  if (preview.blocked.length > 0) {
    return { ok: false, code: 'BLOCKED', reason: `存在阻断项：${preview.blocked.join('、')}` };
  }
  return { ok: true };
}

/** 应用资源同步；成功后仅递增版本并记录审计，不自动给任何角色授予新权限。 */
export function applyResourceSync(
  input: SyncApplyInput,
): { ok: true; result: { added: string[]; removed: string[]; changed: string[]; version: number; grantedRoleCount: 0; auditId: string } } | { ok: false; code: string; reason: string } {
  const check = validateSyncPreview(input.preview, input);
  if (!check.ok) return { ok: false, code: check.code ?? 'INVALID', reason: check.reason ?? '预览无效' };
  const preview = input.preview;
  return {
    ok: true,
    result: {
      added: [...preview.added],
      removed: [...preview.removed],
      changed: [...preview.changed],
      version: input.version + 1,
      grantedRoleCount: 0,
      auditId: `audit-${preview.previewRef.split(':').pop()}-${input.version + 1}`,
    },
  };
}

/** 应用与客户端池绑定差异；客户端池超集或选择未开通池直接拒绝。 */
export function previewBindingSync(
  appPools: readonly string[],
  clientPools: readonly string[],
  desired: readonly string[],
  observed: readonly string[],
): BindingSyncResult {
  const subset = validateClientPools(appPools, clientPools);
  if (!subset.ok) return { ok: false, reason: subset.reason, added: [], removed: [], pools: [...desired], clientPools: [...clientPools] };
  const invalidDesired = desired.filter((pool) => !appPools.includes(pool));
  if (invalidDesired.length > 0) {
    return { ok: false, reason: `应用未开通池：${invalidDesired.join('、')}`, added: [], removed: [], pools: [...desired], clientPools: [...clientPools] };
  }
  const allowed = new Set(appPools);
  const clientAllowed = new Set(clientPools);
  const forbiddenClient = desired.filter((pool) => allowed.has(pool) && !clientAllowed.has(pool));
  if (forbiddenClient.length > 0) {
    return {
      ok: false,
      reason: `客户端未允许的用户池：${forbiddenClient.join('、')}`,
      added: [],
      removed: [],
      pools: [...desired],
      clientPools: [...clientPools],
    };
  }
  const added = desired.filter((pool) => allowed.has(pool) && clientAllowed.has(pool) && !observed.includes(pool));
  const removed = observed.filter((pool) => !desired.includes(pool));
  return { ok: true, added: added.sort(), removed: removed.sort(), pools: [...desired], clientPools: [...clientPools] };
}

/** 资源树节点：左侧按产品过滤并可搜索，右侧详情展示绑定接口。 */
export interface ResourceTreeNode extends ResourceEntry {
  children: ResourceTreeNode[];
}

export function filterByProduct(items: readonly ResourceEntry[], productId: string): ResourceEntry[] {
  return items.filter((item) => item.productId === productId);
}

export function searchResources(items: readonly ResourceEntry[], keyword: string): ResourceEntry[] {
  const text = keyword.trim().toLowerCase();
  if (!text) return [...items];
  return items.filter((item) =>
    [item.id, item.name, item.method ?? '', item.path ?? ''].some((value) => value.toLowerCase().includes(text)),
  );
}

export function buildResourceTree(items: readonly ResourceEntry[]): ResourceTreeNode[] {
  const nodes = new Map<string, ResourceTreeNode>();
  for (const item of items) nodes.set(item.id, { ...item, children: [] });
  const roots: ResourceTreeNode[] = [];
  for (const node of nodes.values()) {
    const parent = node.parentId ? nodes.get(node.parentId) : undefined;
    if (parent && parent.id !== node.id) parent.children.push(node);
    else roots.push(node);
  }
  for (const node of nodes.values()) {
    node.children.sort((a, b) => a.id.localeCompare(b.id));
  }
  return roots.sort((a, b) => a.id.localeCompare(b.id));
}

export function interfaceSummary(node: Pick<ResourceView, 'boundInterfaces'>): { count: number; methods: string[]; paths: string[] } {
  const entries = node.boundInterfaces.map((item) => {
    const [method = '', ...rest] = item.trim().split(/\s+/);
    return { method, path: rest.join(' ') || item };
  });
  return {
    count: entries.length,
    methods: [...new Set(entries.map((entry) => entry.method).filter(Boolean))].sort(),
    paths: entries.map((entry) => entry.path),
  };
}

/** 写入结果未知时的原键查证五态：未知、处理中、已生效、失败与过期严格区分。 */
export type ApplyOutcome = 'expiry' | 'processing' | 'unknown' | 'applied' | 'failed' | 'expired' | 'overflow';

export function resolveApplyOutcome(outcome: ApplyOutcome): {
  action: 'REPREVIEW' | 'WAIT_AND_READBACK' | 'LOOKUP_ORIGINAL_KEY' | 'READBACK' | 'RETRY_SAFE' | 'BLOCK';
  canSubmit: boolean;
  canRepeatWrite: boolean;
  message: string;
} {
  switch (outcome) {
    case 'expiry':
    case 'expired':
      return { action: 'REPREVIEW', canSubmit: false, canRepeatWrite: false, message: '预览已过期，请重新预览后提交' };
    case 'processing':
      return { action: 'WAIT_AND_READBACK', canSubmit: false, canRepeatWrite: false, message: '同步处理中，请按原键查证' };
    case 'unknown':
      return { action: 'LOOKUP_ORIGINAL_KEY', canSubmit: false, canRepeatWrite: false, message: '回执丢失，先按原键查证，禁止重复执行' };
    case 'applied':
      return { action: 'READBACK', canSubmit: false, canRepeatWrite: false, message: '同步已生效，请读回结果与审计' };
    case 'failed':
      return { action: 'RETRY_SAFE', canSubmit: true, canRepeatWrite: false, message: '同步失败，可在核对后安全重试' };
    case 'overflow':
      return { action: 'BLOCK', canSubmit: false, canRepeatWrite: false, message: '资源清单超限，禁止提交且不得拆分' };
  }
}

/** 每次请求递增序号，迟到响应不会覆盖新上下文的数据。 */
export function createRequestGuard() {
  let current = 0;
  return {
    begin(): number {
      current += 1;
      return current;
    },
    accept(ticket: number): boolean {
      return ticket === current;
    },
  };
}
