/**
 * U03 统一后台导航与切换模型：入口登记、路由白名单、授权叠加服务端决策、
 * 入口/租户切换时的菜单与缓存隔离。纯函数实现，便于组件与检查器复用。
 */

export type EntryKind = 'auth' | 'admin' | 'security';

/** 导航菜单资源：仅允许已登记路由与权限前缀。 */
export interface MenuResource {
  id: string;
  title: string;
  path: string;
  permission: string;
}

/** 入口定义：公共认证、七个管理入口与个人安全。 */
export interface Entry {
  id: string;
  appId: string;
  kind: EntryKind;
  title: string;
  path: string;
  menuPrefix: string;
  menus: readonly MenuResource[];
}

/** 运行配置最小视图：客户端只能提出请求，不能自行授权。 */
export interface ShellRuntimeConfig {
  appId: string;
  configVersion: string;
  featureFlags?: Record<string, boolean>;
  requestedEntries?: string[];
}

/** 资源清单登记项：入口必须绑定到本应用与已登记路由。 */
export interface EntryManifestItem {
  entryId: string;
  appId: string;
  routePath: string;
  menuIds: string[];
}

export interface EntryManifest {
  revision: string;
  entries: EntryManifestItem[];
}

/** 服务端授权决策：菜单可见性与入口放行以服务端为准。 */
export interface ServerDecision {
  tenantId: string;
  allowedEntryIds: string[];
  visibleMenuIds: Record<string, string[]>;
}

export interface ResolvedEntries {
  entries: Entry[];
  visibleMenus: Record<string, MenuResource[]>;
  rejectedClientEntries: string[];
  unpublishableEntries: string[];
  rejectedMenuIds: string[];
}

export interface NavigationState {
  tenantId: string;
  entries: Entry[];
  activeEntryId: string | null;
  menus: MenuResource[];
  cache: Record<string, MenuResource[]>;
  status: 'ready' | 'empty' | 'auth';
  rejectedClientEntries: string[];
  unpublishableEntries: string[];
}

export const EMPTY_ENTRIES_MESSAGE = '暂无可访问的应用入口';
export const EMPTY_LAUNCHER_MESSAGE = '暂无可切换的应用';

function adminEntry(
  id: string,
  appId: string,
  title: string,
  path: string,
  prefix: string,
  menus: ReadonlyArray<readonly [string, string]>,
): Entry {
  return {
    id,
    appId,
    kind: 'admin',
    title,
    path,
    menuPrefix: prefix,
    menus: menus.map(([menuId, menuTitle]) => ({
      id: `${prefix}.${menuId}`,
      title: menuTitle,
      path: `${path}/${menuId}`,
      permission: `${prefix}:${menuId}`,
    })),
  };
}

/** 七个管理入口独立登记应用、权限前缀与导航；公共认证与个人安全不继承管理权限。 */
export const ADMIN_ENTRIES: readonly Entry[] = [
  adminEntry('iam', 'iam', 'IAM 身份管理', '/admin', 'iam', [
    ['applications', '应用'],
    ['identities', '身份'],
    ['org-grants', '组织授权'],
  ]),
  adminEntry('basic', 'basic', '基础配置', '/basic', 'basic', [
    ['dictionaries', '字典'],
    ['parameters', '参数'],
    ['numbering', '编号'],
  ]),
  adminEntry('common', 'common', '公共能力', '/common', 'common', [
    ['files', '文件'],
    ['exchange', '交换'],
    ['messages', '消息'],
  ]),
  adminEntry('workflow', 'workflow', '流程中心', '/workflow', 'workflow', [
    ['definitions', '流程'],
    ['todos', '待办'],
  ]),
  adminEntry('open', 'open', '开放平台', '/open', 'open', [
    ['capabilities', '开放能力'],
    ['client-grants', '调用授权'],
  ]),
  adminEntry('ops', 'ops', '运维治理', '/ops', 'ops', [
    ['audit', '审计'],
    ['jobs', '作业'],
    ['events', '事件'],
  ]),
  adminEntry('release', 'release', '发布治理', '/release', 'release', [
    ['versions', '版本和升级'],
  ]),
];

export const AUTH_ENTRY: Entry = {
  id: 'auth',
  appId: 'iam',
  kind: 'auth',
  title: '公共认证',
  path: '/login',
  menuPrefix: 'auth',
  menus: [],
};

export const SECURITY_ENTRY: Entry = {
  id: 'account',
  appId: 'iam',
  kind: 'security',
  title: '个人安全',
  path: '/account',
  menuPrefix: 'account',
  menus: [
    { id: 'account.profile', title: '资料与安全', path: '/account/profile', permission: 'account:profile' },
    { id: 'account.devices', title: '登录设备', path: '/account/devices', permission: 'account:devices' },
  ],
};

export const ENTRY_REGISTRY: readonly Entry[] = [...ADMIN_ENTRIES, AUTH_ENTRY, SECURITY_ENTRY];

/** 登记路由白名单：由入口登记表推导，禁止任意跳转地址。 */
export function registeredPaths(registry: readonly Entry[] = ENTRY_REGISTRY): ReadonlySet<string> {
  const paths = new Set<string>();
  for (const entry of registry) {
    paths.add(entry.path);
    for (const menu of entry.menus) paths.add(menu.path);
  }
  return paths;
}

/** 只接受已登记的相对站内路径，拒绝协议、协议相对地址、目录回溯与查询片段。 */
export function isRegisteredPath(path: string, registry: readonly Entry[] = ENTRY_REGISTRY): boolean {
  if (typeof path !== 'string' || !path.startsWith('/') || path.startsWith('//')) return false;
  if (/[\u0000-\u001f\s\\?#]/.test(path) || path.includes('..') || path.includes('://')) return false;
  return registeredPaths(registry).has(path);
}

/** 合约期资源清单：与 P04 登记的入口、应用和路由保持一致。 */
export const CONTRACT_ENTRY_MANIFEST: EntryManifest = {
  revision: 'contract-1',
  entries: ENTRY_REGISTRY.map((entry) => ({
    entryId: entry.id,
    appId: entry.appId,
    routePath: entry.path,
    menuIds: entry.menus.map((menu) => menu.id),
  })),
};

/** 菜单项必须绑定本入口前缀下的已登记路径与权限，否则不可发布。 */
export function isBoundMenu(
  entry: Entry,
  menu: MenuResource,
  registry: readonly Entry[] = ENTRY_REGISTRY,
): boolean {
  if (!menu || !menu.id || !menu.title) return false;
  if (!menu.permission || !menu.permission.startsWith(`${entry.menuPrefix}:`)) return false;
  if (!isRegisteredPath(menu.path, registry)) return false;
  return menu.path.startsWith(`${entry.path}/`);
}

/** 入口需有合法登记路径，且其菜单/按钮全部完成绑定，才允许发布到导航。 */
export function canPublishEntry(entry: Entry, registry: readonly Entry[] = ENTRY_REGISTRY): boolean {
  if (!isRegisteredPath(entry.path, registry)) return false;
  return entry.menus.every((menu) => isBoundMenu(entry, menu, registry));
}

/**
 * 将资源清单、运行配置与服务端决策合成为可见入口与菜单。
 * 客户端 featureFlags/requestedEntries 只能被拒绝或忽略，不能提升授权。
 */
export function resolveAuthorizedEntries(
  config: ShellRuntimeConfig,
  manifest: EntryManifest,
  decision: ServerDecision,
  registry: readonly Entry[] = ENTRY_REGISTRY,
): ResolvedEntries {
  const allowed = new Set(decision.allowedEntryIds ?? []);
  const registryById = new Map(registry.map((entry) => [entry.id, entry]));
  const clientRequested = new Set<string>([
    ...(config.requestedEntries ?? []),
    ...Object.entries(config.featureFlags ?? {})
      .filter(([key, value]) => value === true && key.startsWith('entry:'))
      .map(([key]) => key.slice('entry:'.length)),
  ]);

  const rejectedClientEntries = [...clientRequested].filter((id) => !allowed.has(id));
  const entries: Entry[] = [];
  const visibleMenus: Record<string, MenuResource[]> = {};
  const unpublishableEntries: string[] = [];
  const rejectedMenuIds: string[] = [];

  for (const item of manifest.entries ?? []) {
    const entry = registryById.get(item.entryId);
    if (!entry || !allowed.has(entry.id)) continue;
    // 应用与路由必须与登记一致，跨应用或任意路径不进入壳。
    if (item.appId !== entry.appId || item.routePath !== entry.path) continue;
    if (!canPublishEntry(entry, registry)) {
      unpublishableEntries.push(entry.id);
      continue;
    }
    const declaredMenus = new Set(item.menuIds ?? []);
    const serverVisible = new Set(decision.visibleMenuIds?.[entry.id] ?? []);
    const serverIds = decision.visibleMenuIds?.[entry.id] ?? [];
    for (const menuId of serverIds) {
      if (!entry.menus.some((menu) => menu.id === menuId)) rejectedMenuIds.push(menuId);
    }
    const menus = entry.menus.filter(
      (menu) => declaredMenus.has(menu.id) && serverVisible.has(menu.id) && isBoundMenu(entry, menu, registry),
    );
    entries.push(entry);
    visibleMenus[entry.id] = menus;
  }

  return { entries, visibleMenus, rejectedClientEntries, unpublishableEntries, rejectedMenuIds };
}

function cacheKey(tenantId: string, entryId: string): string {
  return `${tenantId}:${entryId}`;
}

/** 创建导航初始态：入口为空时返回可理解空态，不提供任意跳转。 */
export function createNavigationState(
  config: ShellRuntimeConfig,
  manifest: EntryManifest,
  decision: ServerDecision,
  registry: readonly Entry[] = ENTRY_REGISTRY,
): NavigationState {
  const resolved = resolveAuthorizedEntries(config, manifest, decision, registry);
  const cache: Record<string, MenuResource[]> = {};
  for (const entry of resolved.entries) {
    cache[cacheKey(decision.tenantId, entry.id)] = [...(resolved.visibleMenus[entry.id] ?? [])];
  }
  const active =
    resolved.entries.find((entry) => entry.kind === 'admin' && (resolved.visibleMenus[entry.id] ?? []).length > 0) ??
    resolved.entries.find((entry) => entry.kind === 'security') ??
    resolved.entries[0];
  if (!active) {
    return {
      tenantId: decision.tenantId,
      entries: [],
      activeEntryId: null,
      menus: [],
      cache: {},
      status: 'empty',
      rejectedClientEntries: resolved.rejectedClientEntries,
      unpublishableEntries: resolved.unpublishableEntries,
    };
  }
  const status = active.kind === 'auth' ? 'auth' : 'ready';
  return {
    tenantId: decision.tenantId,
    entries: resolved.entries,
    activeEntryId: active.id,
    menus: status === 'auth' ? [] : [...(cache[cacheKey(decision.tenantId, active.id)] ?? [])],
    cache,
    status,
    rejectedClientEntries: resolved.rejectedClientEntries,
    unpublishableEntries: resolved.unpublishableEntries,
  };
}

/** 切换入口：仅允许已授权入口；新菜单只取新入口缓存，绝不复用旧入口菜单与选中态。 */
export function switchEntry(state: NavigationState, nextEntryId: string): NavigationState {
  if (!state.entries.some((entry) => entry.id === nextEntryId)) return state;
  if (state.activeEntryId === nextEntryId) return state;
  const target = state.entries.find((entry) => entry.id === nextEntryId) as Entry;
  const menus = target.kind === 'auth' ? [] : [...(state.cache[cacheKey(state.tenantId, nextEntryId)] ?? [])];
  return {
    ...state,
    activeEntryId: nextEntryId,
    menus,
    status: target.kind === 'auth' ? 'auth' : 'ready',
  };
}

/** 换租户：按新租户的服务端决策重建入口与菜单；旧租户菜单与缓存一律丢弃。 */
export function switchTenant(
  state: NavigationState,
  nextTenantId: string,
  config: ShellRuntimeConfig,
  manifest: EntryManifest,
  nextDecision: ServerDecision,
  registry: readonly Entry[] = ENTRY_REGISTRY,
): NavigationState {
  if (state.tenantId === nextTenantId) return state;
  return createNavigationState(config, manifest, { ...nextDecision, tenantId: nextTenantId }, registry);
}
