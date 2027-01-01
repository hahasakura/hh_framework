import React from 'react';
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import DirectoryPage from '../DirectoryPage';
import {
  applyResourceSync,
  buildResourceTree,
  createRequestGuard,
  createSyncPreview,
  filterByProduct,
  interfaceSummary,
  planTenantAction,
  previewBindingSync,
  redactClient,
  resolveApplyOutcome,
  searchResources,
  validateAssignment,
  validateClientConfig,
  validateOrgParent,
  validateSyncPreview,
  type App,
  type Client,
  type Member,
  type Org,
  type ResourceEntry,
  type ResourceView,
  type Tenant,
} from '../model';
import ProductsPage from '../../products/ProductsPage';

const orgs: Org[] = [
  { id: 'O1', name: '总部一个非常非常长的部门名称用于验证长文本展示与换行不会破坏布局', parentId: null, version: 1 },
  { id: 'O2', name: '研发部', parentId: 'O1', version: 1 },
];
const members: Member[] = [
  { id: 'M1', name: '张三', status: 'ACTIVE', version: 1 },
  { id: 'M2', name: '李四', status: 'DISABLED', version: 1 },
];
const baseClient: Client = {
  id: 'C1',
  appId: 'A1',
  name: '门户客户端',
  allowedPools: ['P'],
  redirectUris: ['https://example.com/callback'],
  logoutUris: ['https://example.com/logout'],
  authMethods: ['authorization_code'],
  pkce: true,
  pkceMethod: 'S256',
  secretRef: 'secret://client/c1',
  clientSecret: 'should-never-appear',
};
const app: App = {
  id: 'A1',
  name: '客户门户',
  tenantId: 'T1',
  enabled: true,
  loginMode: 'hybrid',
  productPools: ['P', 'Q'],
  clients: [baseClient],
  version: 3,
};
const resources: ResourceEntry[] = [
  { id: 'R1', productId: 'A1', name: '成员管理', method: 'GET', path: '/v1/members' },
  { id: 'R2', productId: 'A1', name: '成员详情', parentId: 'R1', method: 'GET', path: '/v1/members/:id' },
  { id: 'R3', productId: 'A2', name: '角色管理', method: 'GET', path: '/v1/roles' },
];
const previous: ResourceView[] = [
  { ...resources[0], boundInterfaces: ['GET /v1/members'], version: 1 },
  { ...resources[2], boundInterfaces: ['GET /v1/roles'], version: 1 },
];

describe('U07 组织、应用接入与资源目录', () => {
  it('ac01 tenant pause restore and archive preflight', () => {
    const tenant: Tenant = { tenantId: 'T1', name: '研发组', status: 'ACTIVE', step: 'ACTIVATED', version: 2 };
    expect(planTenantAction(tenant, 'SUSPEND', 2).allowed).toBe(true);
    expect(planTenantAction(tenant, 'SUSPEND', 1)).toMatchObject({ allowed: false });
    expect(planTenantAction(tenant, 'RESTORE', 2)).toMatchObject({ allowed: false });
    const suspended = { ...tenant, status: 'SUSPENDED' as const };
    expect(planTenantAction(suspended, 'RESTORE', 2).allowed).toBe(true);
    expect(planTenantAction(tenant, 'ARCHIVE', 2)).toMatchObject({ allowed: false, needsPreflight: true });
  });

  it('ac01 org tree rejects cycles and accepts long department name', () => {
    expect(validateOrgParent(orgs, null, 'O1').ok).toBe(true);
    expect(validateOrgParent(orgs, 'O1', 'O2')).toMatchObject({ ok: false });
    expect(validateOrgParent(orgs, 'O1', 'O1')).toMatchObject({ ok: false });
    expect(validateOrgParent(orgs, null, 'missing')).toMatchObject({ ok: false });
    expect(orgs[0].name.length).toBeGreaterThan(20);
  });

  it('ac01 assignment allows part-time and rejects disabled account', () => {
    expect(validateAssignment(orgs, members, { memberId: 'M1', orgId: 'O2', title: '兼职评审' }).ok).toBe(true);
    expect(validateAssignment(orgs, members, { memberId: 'M2', orgId: 'O2', title: '临时岗' })).toMatchObject({ ok: false });
    expect(validateAssignment(orgs, members, { memberId: 'M1', orgId: 'missing', title: 'x' })).toMatchObject({ ok: false });
  });

  it('ac02 client pools must be subset of app pools', () => {
    expect(previewBindingSync(['P', 'Q'], ['P', 'Q'], ['P', 'Q'], ['P'])).toMatchObject({ ok: true, added: ['Q'], removed: [] });
    expect(previewBindingSync(['P', 'Q'], ['P'], ['P', 'Q'], ['P'])).toMatchObject({ ok: false });
    expect(previewBindingSync(['P', 'Q'], ['Q'], ['P'], ['P'])).toMatchObject({ ok: false });
    expect(previewBindingSync(['P'], ['P'], ['P', 'Q'], ['P'])).toMatchObject({ ok: false });
  });

  it('ac03 product filter and resource tree stay within product', () => {
    expect(filterByProduct(resources, 'A1').map((item) => item.id)).toEqual(['R1', 'R2']);
    expect(searchResources(resources, 'roles').map((item) => item.id)).toEqual(['R3']);
    const tree = buildResourceTree(resources);
    expect(tree).toHaveLength(2);
    expect(tree.find((node) => node.id === 'R1')?.children.map((node) => node.id)).toEqual(['R2']);
  });

  it('ac04 login policy rejects plain implicit password and duplicate callbacks', () => {
    expect(validateClientConfig(baseClient, app.productPools).ok).toBe(true);
    expect(validateClientConfig({ ...baseClient, pkce: false }, app.productPools).ok).toBe(false);
    expect(validateClientConfig({ ...baseClient, pkceMethod: 'plain' }, app.productPools).ok).toBe(false);
    expect(validateClientConfig({ ...baseClient, authMethods: ['authorization_code', 'implicit'] }, app.productPools).ok).toBe(false);
    expect(validateClientConfig({ ...baseClient, authMethods: ['authorization_code', 'password'] }, app.productPools).ok).toBe(false);
    expect(validateClientConfig({ ...baseClient, redirectUris: ['https://a/cb', 'https://a/cb'] }, app.productPools).ok).toBe(false);
    expect(redactClient(baseClient).secretRef).toBe('••••••');
    expect(JSON.stringify(redactClient(baseClient))).not.toContain('should-never-appear');
  });

  it('ac05 preview binds digest actor expiry and never auto grants roles', () => {
    const preview = createSyncPreview({
      appId: 'A1', version: 3, actor: 'alice', entries: resources, previous, now: 1000,
    });
    expect(preview.added).toEqual(['R2']);
    expect(applyResourceSync({ preview, appId: 'A1', actor: 'alice', version: 3, entries: resources, now: 1001 })).toMatchObject({
      ok: true,
      result: { grantedRoleCount: 0, version: 4 },
    });
    const changedEntries = resources.map((item) => (item.id === 'R1' ? { ...item, path: '/v1/members-v2' } : item));
    expect(validateSyncPreview(preview, { appId: 'A1', actor: 'alice', version: 3, entries: changedEntries, now: 1001 })).toMatchObject({
      ok: false, code: 'MANIFEST_CHANGED',
    });
    expect(validateSyncPreview(preview, { appId: 'A1', actor: 'bob', version: 3, entries: resources, now: 1001 })).toMatchObject({
      ok: false, code: 'ACTOR_CHANGED',
    });
    expect(validateSyncPreview(preview, { appId: 'A1', actor: 'alice', version: 3, entries: resources, now: preview.expiresAt + 1 })).toMatchObject({
      ok: false, code: 'PREVIEW_EXPIRED',
    });
    expect(validateSyncPreview(preview, { appId: 'A1', actor: 'alice', version: 4, entries: resources, now: 1001 })).toMatchObject({
      ok: false, code: 'VERSION_CONFLICT',
    });
    const guard = createRequestGuard();
    const first = guard.begin();
    const second = guard.begin();
    expect(guard.accept(first)).toBe(false);
    expect(guard.accept(second)).toBe(true);
  });

  it('ac01 unauthorized directory page hides body content', () => {
    render(<DirectoryPage phase="unauthorized" tenants={[{ tenantId: 'T1', name: '隐藏租户', status: 'ACTIVE', step: 'X', version: 1 }]} />);
    expect(screen.getByText('无权访问，已隐藏正文内容。')).toBeTruthy();
    expect(screen.queryByText('隐藏租户')).toBeNull();
  });

  it('ac04 directory page never echoes client secret and shows pool block', () => {
    const risky: App = {
      ...app,
      clients: [{ ...baseClient, allowedPools: ['Q'], secretRef: 'secret://x', clientSecret: 'top-secret-value' }],
      productPools: ['P'],
    };
    const { container } = render(<DirectoryPage phase="ready" apps={[risky]} />);
    fireEvent.click(screen.getByRole('button', { name: '应用接入' }));
    expect(screen.getByText(/••••••/)).toBeTruthy();
    expect(screen.getByRole('alert').textContent).toContain('客户端不能选择应用未开通的用户池');
    expect(container.textContent).not.toContain('top-secret-value');
  });

  it('ac03 products page clears resource selection when product changes', () => {
    const products = [{ id: 'A1', name: '客户门户' }, { id: 'A2', name: '审计中心' }];
    const boundViews: ResourceView[] = [
      { ...resources[0], boundInterfaces: ['GET /v1/members'], version: 1 },
      { ...resources[2], boundInterfaces: ['GET /v1/roles'], version: 1 },
    ];
    render(<ProductsPage phase="ready" products={products} resources={resources} boundViews={boundViews} />);
    fireEvent.click(screen.getByRole('button', { name: '成员管理' }));
    expect(screen.getByText('节点：成员管理')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('选择产品'), { target: { value: 'A2' } });
    expect(screen.queryByText('节点：成员管理')).toBeNull();
    expect(screen.getByText('请选择功能节点')).toBeTruthy();
    expect(screen.queryByText('角色管理', { selector: 'section *' })).toBeNull();
  });

  it('v3-g03 tampered preview actor change concurrent version zero write and single valid apply', () => {
    const preview = createSyncPreview({ appId: 'A1', version: 3, actor: 'alice', entries: resources, previous, now: 1000 });
    const pathChanged = resources.map((item) => (item.id === 'R1' ? { ...item, path: '/v1/members-v2' } : item));
    expect(applyResourceSync({ preview, appId: 'A1', actor: 'alice', version: 3, entries: pathChanged, now: 1001 })).toMatchObject({ ok: false, code: 'MANIFEST_CHANGED' });
    expect(applyResourceSync({ preview, appId: 'A1', actor: 'mallory', version: 3, entries: resources, now: 1001 })).toMatchObject({ ok: false, code: 'ACTOR_CHANGED' });
    expect(applyResourceSync({ preview, appId: 'A1', actor: 'alice', version: 4, entries: resources, now: 1001 })).toMatchObject({ ok: false, code: 'VERSION_CONFLICT' });
    const once = applyResourceSync({ preview, appId: 'A1', actor: 'alice', version: 3, entries: resources, now: 1001 });
    expect(once).toMatchObject({ ok: true, result: { version: 4, grantedRoleCount: 0 } });
    expect(interfaceSummary({ boundInterfaces: ['GET /v1/members', 'POST /v1/members'] })).toMatchObject({ count: 2, methods: ['GET', 'POST'] });
  });

  it('ec331 lost receipt original-key readback and never repeat unknown write', () => {
    const outcome = resolveApplyOutcome('unknown');
    expect(outcome).toMatchObject({ action: 'LOOKUP_ORIGINAL_KEY', canRepeatWrite: false, canSubmit: false });
    const guard = createRequestGuard();
    const older = guard.begin();
    const current = guard.begin();
    expect(guard.accept(older)).toBe(false);
    expect(guard.accept(current)).toBe(true);
  });

  it('ec332 original key lookup and overflow block', () => {
    expect(resolveApplyOutcome('processing')).toMatchObject({ action: 'WAIT_AND_READBACK', canRepeatWrite: false });
    expect(resolveApplyOutcome('overflow')).toMatchObject({ action: 'BLOCK', canSubmit: false });
  });

  it.each([
    ['expiry', 'REPREVIEW'],
    ['processing', 'WAIT_AND_READBACK'],
    ['unknown', 'LOOKUP_ORIGINAL_KEY'],
    ['applied', 'READBACK'],
    ['failed', 'RETRY_SAFE'],
    ['expired', 'REPREVIEW'],
    ['overflow', 'BLOCK'],
  ] as const)('ec332-u07-01 %s maps to %s without duplicate write', (outcome, action) => {
    const resolved = resolveApplyOutcome(outcome);
    expect(resolved.action).toBe(action);
    if (outcome !== 'failed') expect(resolved.canRepeatWrite).toBe(false);
  });
});
