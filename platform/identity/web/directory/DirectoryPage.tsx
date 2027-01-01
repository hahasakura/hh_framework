/**
 * U07 管理入口：企业开通、组织与成员、应用接入、资源目录四个受控页面。
 * 页面只消费公开 DTO 与同源回调，不直接写认证引擎，不显示客户端机密。
 */
import React, { useMemo, useState } from 'react';
import { Button } from 'antd';
import HHConfirmDiff from '../../../../foundation/web/components/HHConfirmDiff';
import HHForm from '../../../../foundation/web/components/HHForm';
import HHStatus from '../../../../foundation/web/components/HHStatus';
import type { DiffItem, FieldDef, Values } from '../../../../foundation/web/components/formModel';
import {
  applyResourceSync,
  buildResourceTree,
  createSyncPreview,
  planTenantAction,
  previewBindingSync,
  redactClient,
  searchResources,
  validateAssignment,
  validateClientConfig,
  validateOrgParent,
  type App,
  type Assignment,
  type Member,
  type Org,
  type ResourceEntry,
  type ResourceView,
  type SyncPreview,
  type Tenant,
  type TenantAction,
} from './model';

export type DirectoryView = 'tenants' | 'orgs' | 'apps' | 'resources';
export type DirectoryPhase = 'loading' | 'ready' | 'empty' | 'unauthorized' | 'error';

export interface DirectoryPageProps {
  phase?: DirectoryPhase;
  requestId?: string;
  errorText?: string;
  tenants?: readonly Tenant[];
  orgs?: readonly Org[];
  members?: readonly Member[];
  assignments?: readonly Assignment[];
  apps?: readonly App[];
  resources?: readonly ResourceEntry[];
  previousResources?: readonly ResourceView[];
  actor?: string;
  now?: number;
  onRetry?: () => void;
  onTenantAction?: (tenantId: string, action: TenantAction, expectedVersion: number) => void | Promise<void>;
  onSaveOrg?: (values: Values) => void | Promise<void>;
  onSaveAssignment?: (values: Values) => void | Promise<void>;
  onSaveApp?: (appId: string, values: Values) => void | Promise<void>;
  onSyncResources?: (appId: string, preview: SyncPreview) => void | Promise<void>;
}

const VIEW_LABELS: Record<DirectoryView, string> = {
  tenants: '企业开通',
  orgs: '组织与成员',
  apps: '应用接入',
  resources: '资源目录',
};

const orgFields: FieldDef[] = [
  { name: 'name', label: '部门名称', type: 'text', required: true, maxLength: 80 },
  { name: 'parentId', label: '上级部门标识', type: 'text', maxLength: 80, help: '留空表示根部门' },
];

const assignmentFields: FieldDef[] = [
  { name: 'memberId', label: '成员标识', type: 'text', required: true, maxLength: 80 },
  { name: 'orgId', label: '目标组织标识', type: 'text', required: true, maxLength: 80 },
  { name: 'title', label: '任职名称', type: 'text', required: true, maxLength: 40 },
];

const appFields: FieldDef[] = [
  { name: 'name', label: '应用名称', type: 'text', required: true, maxLength: 60 },
  { name: 'loginMode', label: '登录模式', type: 'select', required: true, options: [
    { label: '密码登录', value: 'password' },
    { label: '企业 SSO', value: 'sso' },
    { label: '混合登录', value: 'hybrid' },
  ] },
];

/**
 * 四个管理路径共用页面：切换视图不清空同一页面上下文中的其他数据；
 * 无权时 HHStatus 不渲染任何业务正文，失败可重试。
 */
export default function DirectoryPage(props: DirectoryPageProps) {
  const {
    phase = 'ready',
    requestId,
    errorText,
    tenants = [],
    orgs = [],
    members = [],
    assignments = [],
    apps = [],
    resources = [],
    previousResources = [],
    actor = 'current-user',
    now = Date.now(),
    onRetry,
    onTenantAction,
    onSaveOrg,
    onSaveAssignment,
    onSaveApp,
    onSyncResources,
  } = props;
  const [view, setView] = useState<DirectoryView>('tenants');
  const [selectedOrgId, setSelectedOrgId] = useState<string>('');
  const [selectedAppId, setSelectedAppId] = useState<string>(apps[0]?.id ?? '');
  const [keyword, setKeyword] = useState('');
  const [preview, setPreview] = useState<SyncPreview | null>(null);
  const [message, setMessage] = useState('');

  const selectedApp = apps.find((app) => app.id === selectedAppId) ?? apps[0];
  const visibleResources = useMemo(() => {
    const byProduct = selectedApp ? resources.filter((item) => item.productId === selectedApp.id) : resources;
    return searchResources(byProduct, keyword);
  }, [resources, selectedApp, keyword]);
  const tree = useMemo(() => buildResourceTree(visibleResources), [visibleResources]);
  const selectedOrg = orgs.find((org) => org.id === selectedOrgId);

  if (phase !== 'ready' || !actor) {
    return (
      <main className="hh-directory" aria-label="HH IAM 管理入口">
        <HHStatus
          phase={phase === 'ready' ? 'unauthorized' : phase}
          requestId={requestId}
          errorText={errorText}
          onRetry={onRetry}
        />
      </main>
    );
  }

  const handleOrgSubmit = async (values: Values) => {
    const name = String(values.name ?? '').trim();
    if (!name) throw new Error('请填写部门名称');
    const parentId = String(values.parentId ?? '').trim() || null;
    const check = validateOrgParent(orgs, null, parentId);
    if (!check.ok) throw new Error(check.reason ?? '组织层级不合法');
    await onSaveOrg?.(values);
    setMessage(`已保存部门：${name}`);
  };

  const handleAssignmentSubmit = async (values: Values) => {
    const check = validateAssignment(orgs, members, {
      memberId: String(values.memberId ?? ''),
      orgId: String(values.orgId ?? ''),
      title: String(values.title ?? ''),
    });
    if (!check.ok) throw new Error(check.reason ?? '任职信息不合法');
    await onSaveAssignment?.(values);
    setMessage('已保存任职并返回读回结果');
  };

  const handleAppSubmit = async (values: Values) => {
    if (!selectedApp) throw new Error('请先选择应用');
    const loginMode = String(values.loginMode ?? selectedApp.loginMode) as App['loginMode'];
    for (const client of selectedApp.clients) {
      const check = validateClientConfig(client, selectedApp.productPools);
      if (!check.ok) throw new Error(check.reason ?? '客户端配置不合法');
    }
    await onSaveApp?.(selectedApp.id, { ...values, loginMode });
    setMessage('应用配置已保存，刷新后以接口读回为准');
  };

  const handleTenant = async (tenant: Tenant, action: TenantAction) => {
    const check = planTenantAction(tenant, action, tenant.version);
    if (!check.allowed) {
      setMessage(check.reason ?? '当前操作不可执行');
      return;
    }
    await onTenantAction?.(tenant.tenantId, action, tenant.version);
    setMessage('租户操作已提交，状态以接口读回为准');
  };

  const handlePreview = () => {
    if (!selectedApp) return;
    const next = createSyncPreview({
      appId: selectedApp.id,
      version: selectedApp.version,
      actor,
      entries: resources,
      previous: previousResources,
      now,
    });
    setPreview(next);
    setMessage(next.blocked.length > 0 ? '预览存在阻断项，不能提交' : '已生成资源同步预览，请核对差异');
  };

  const handleApply = async () => {
    if (!selectedApp || !preview) throw new Error('请先显式预览');
    const result = applyResourceSync({
      preview,
      appId: selectedApp.id,
      actor,
      version: selectedApp.version,
      entries: resources,
      now: now + 1,
    });
    if (!result.ok) throw new Error(result.reason);
    await onSyncResources?.(selectedApp.id, preview);
    setMessage(`同步完成：状态版本 ${result.result.version}，未自动授予任何角色权限`);
    setPreview(null);
  };

  const previewChanges: DiffItem[] = preview
    ? [
        ...preview.added.map((id) => ({ id: `add-${id}`, label: `新增资源 ${id}`, before: '—', after: '新增' })),
        ...preview.removed.map((id) => ({ id: `del-${id}`, label: `移除资源 ${id}`, before: '已绑定', after: '移除' })),
        ...preview.changed.map((id) => ({ id: `chg-${id}`, label: `资源变化 ${id}`, before: '旧清单', after: '新清单' })),
        ...preview.blocked.map((id) => ({ id: `blk-${id}`, label: `阻断项 ${id}`, before: '清单不完整', after: '不可提交', conflict: true })),
      ]
    : [];

  const bindingPreview = selectedApp
    ? previewBindingSync(
        selectedApp.productPools,
        selectedApp.clients.flatMap((client) => client.allowedPools),
        selectedApp.productPools,
        selectedApp.productPools.slice(0, 1),
      )
    : null;

  return (
    <main className="hh-directory" aria-label="HH IAM 管理入口">
      <header>
        <h1>HH IAM 管理入口</h1>
        <nav aria-label="管理路径">
          {(Object.keys(VIEW_LABELS) as DirectoryView[]).map((item) => (
            <button
              key={item}
              type="button"
              aria-pressed={view === item}
              onClick={() => {
                setView(item);
                if (item === 'resources') setPreview(null);
              }}
            >
              {VIEW_LABELS[item]}
            </button>
          ))}
        </nav>
      </header>
      {message ? <p role="status">{message}</p> : null}

      {view === 'tenants' ? (
        <section aria-label="企业开通">
          <h2>企业开通</h2>
          {tenants.length === 0 ? <HHStatus phase="empty" emptyText="暂无租户" /> : null}
          <ul>
            {tenants.map((tenant) => (
              <li key={tenant.tenantId}>
                <span>{tenant.name}</span>
                <span>{tenant.status}</span>
                <span>版本 {tenant.version}</span>
                <Button onClick={() => handleTenant(tenant, 'SUSPEND')}>暂停</Button>
                <Button onClick={() => handleTenant(tenant, 'RESTORE')}>恢复</Button>
                <Button onClick={() => handleTenant(tenant, 'ARCHIVE')}>归档预检</Button>
              </li>
            ))}
          </ul>
        </section>
      ) : null}

      {view === 'orgs' ? (
        <section aria-label="组织与成员">
          <h2>组织与成员</h2>
          <div>
            <h3>组织树</h3>
            <ul>
              {orgs.map((org) => (
                <li key={org.id}>
                  <button type="button" aria-pressed={selectedOrgId === org.id} onClick={() => setSelectedOrgId(org.id)}>
                    {org.name}
                  </button>
                </li>
              ))}
            </ul>
            {selectedOrg ? <p>当前组织：{selectedOrg.name}，版本 {selectedOrg.version}</p> : null}
          </div>
          <HHForm fields={orgFields} onSubmit={handleOrgSubmit} onCancel={() => setMessage('已取消新建部门')} submitText="保存部门" />
          <HHForm
            fields={assignmentFields}
            onSubmit={handleAssignmentSubmit}
            onCancel={() => setMessage('已取消任职')}
            submitText="保存任职"
          />
          <p>当前任职记录：{assignments.length} 条，成员：{members.length} 人</p>
        </section>
      ) : null}

      {view === 'apps' ? (
        <section aria-label="应用接入">
          <h2>应用接入</h2>
          <label>
            当前应用
            <select
              aria-label="选择应用"
              value={selectedApp?.id ?? ''}
              onChange={(event) => {
                setSelectedAppId(event.target.value);
                setPreview(null);
              }}
            >
              {apps.map((app) => (
                <option key={app.id} value={app.id}>{app.name}</option>
              ))}
            </select>
          </label>
          {selectedApp ? (
            <div>
              <p>应用允许的用户池：{selectedApp.productPools.join('、') || '无'}</p>
              <ul>
                {selectedApp.clients.map((client) => {
                  const safe = redactClient(client);
                  const config = validateClientConfig(client, selectedApp.productPools);
                  return (
                    <li key={client.id}>
                      <span>{safe.name}</span>
                      <span>允许池：{safe.allowedPools.join('、') || '无'}</span>
                      <span>PKCE：{safe.pkce ? 'S256' : '未启用'}</span>
                      <span>机密：{safe.secretRef ?? '未配置'}</span>
                      {!config.ok ? <span role="alert">阻断：{config.reason}</span> : null}
                    </li>
                  );
                })}
              </ul>
              {bindingPreview ? (
                <p>池绑定预览：新增 {bindingPreview.added.join('、') || '无'}；移除 {bindingPreview.removed.join('、') || '无'}</p>
              ) : null}
              <HHForm
                fields={appFields}
                initial={{ name: selectedApp.name, loginMode: selectedApp.loginMode }}
                onSubmit={handleAppSubmit}
                onCancel={() => setMessage('已取消应用修改')}
                submitText="保存应用"
              />
            </div>
          ) : <HHStatus phase="empty" emptyText="暂无应用" />}
        </section>
      ) : null}

      {view === 'resources' ? (
        <section aria-label="资源目录">
          <h2>资源目录</h2>
          <label>
            搜索资源
            <input aria-label="搜索资源" value={keyword} onChange={(event) => setKeyword(event.target.value)} />
          </label>
          <div className="hh-resource-layout">
            <nav aria-label="资源树">
              {tree.length === 0 ? <HHStatus phase="empty" emptyText="暂无资源" /> : null}
              <ul>
                {tree.map((node) => (
                  <li key={node.id}>
                    {node.name}（{node.method ?? '节点'} {node.path ?? ''}）
                    {node.children.length > 0 ? (
                      <ul>
                        {node.children.map((child) => (
                          <li key={child.id}>{child.name}（{child.method ?? '节点'} {child.path ?? ''}）</li>
                        ))}
                      </ul>
                    ) : null}
                  </li>
                ))}
              </ul>
            </nav>
            <div aria-label="已绑定接口">
              <h3>已绑定接口</h3>
              <p>
                数量：
                {previousResources.reduce((total, item) => total + item.boundInterfaces.length, 0)}
              </p>
              <ul>
                {previousResources.flatMap((item) =>
                  item.boundInterfaces.map((bound) => <li key={`${item.id}-${bound}`}>{bound}</li>),
                )}
              </ul>
            </div>
          </div>
          <Button onClick={handlePreview}>生成同步预览</Button>
          {preview ? (
            <>
              <p>预览引用：{preview.previewRef}</p>
              <p>清单摘要：{preview.manifestDigest}；受影响授权：{preview.affectedGrants}</p>
              <HHConfirmDiff
                changes={previewChanges}
                blocked={preview.blocked.length > 0}
                onConfirm={handleApply}
                onCancel={() => setPreview(null)}
              />
            </>
          ) : null}
        </section>
      ) : null}
    </main>
  );
}
