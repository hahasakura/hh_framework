import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import HHLauncher from '../HHLauncher';
import HHShell from '../HHShell';
import {
  ADMIN_ENTRIES,
  CONTRACT_ENTRY_MANIFEST,
  EMPTY_LAUNCHER_MESSAGE,
  ENTRY_REGISTRY,
  SECURITY_ENTRY,
  canPublishEntry,
  createNavigationState,
  isRegisteredPath,
  resolveAuthorizedEntries,
  switchEntry,
  switchTenant,
  type Entry,
  type ServerDecision,
  type ShellRuntimeConfig,
} from '../shellModel';

const config: ShellRuntimeConfig = { appId: 'iam', configVersion: '2026.12.31-1' };

function makeDecision(
  tenantId: string,
  allowedEntryIds: string[],
  visibleMenuIds: Record<string, string[]>,
): ServerDecision {
  return { tenantId, allowedEntryIds, visibleMenuIds };
}

const defaultDecision = makeDecision(
  'tenant-a',
  ['iam', 'basic', 'workflow'],
  {
    iam: ['iam.applications', 'iam.identities'],
    basic: ['basic.dictionaries'],
    workflow: ['workflow.todos'],
  },
);

describe('U03 统一后台导航与应用切换', () => {
  it('ac01 sevenAdminEntriesRegisteredAndServerDecisionFiltersEntries', () => {
    expect(ADMIN_ENTRIES.map((entry) => entry.id)).toEqual([
      'iam',
      'basic',
      'common',
      'workflow',
      'open',
      'ops',
      'release',
    ]);
    expect(ADMIN_ENTRIES.map((entry) => entry.path)).toEqual([
      '/admin',
      '/basic',
      '/common',
      '/workflow',
      '/open',
      '/ops',
      '/release',
    ]);
    expect(new Set(ADMIN_ENTRIES.map((entry) => entry.appId)).size).toBe(7);
    expect(ADMIN_ENTRIES.every((entry) => entry.kind === 'admin' && canPublishEntry(entry))).toBe(true);
    expect(SECURITY_ENTRY.kind).toBe('security');

    const decision = makeDecision('tenant-a', ['iam', 'basic'], {
      iam: ['iam.applications'],
      basic: ['basic.dictionaries'],
      ops: ['ops.audit'],
    });
    const resolved = resolveAuthorizedEntries(config, CONTRACT_ENTRY_MANIFEST, decision);
    expect(resolved.entries.map((entry) => entry.id)).toEqual(['iam', 'basic']);
    expect(resolved.visibleMenus.iam.map((menu) => menu.title)).toEqual(['应用']);
    expect(resolved.visibleMenus.basic.map((menu) => menu.title)).toEqual(['字典']);
    expect(resolved.entries.some((entry) => entry.id === 'ops')).toBe(false);

    render(
      <HHLauncher
        items={resolved.entries}
        active="iam"
        onChoose={() => undefined}
        onClose={() => undefined}
      />,
    );
    fireEvent.click(screen.getByTestId('launcher-trigger'));
    expect(screen.getByRole('menuitem', { name: /IAM 身份管理/ })).toBeTruthy();
    expect(screen.getByRole('menuitem', { name: /基础配置/ })).toBeTruthy();
    expect(screen.queryByText('运维治理')).toBeNull();
    expect(screen.queryByText('发布治理')).toBeNull();
  });

  it('ac01 launcher supports keyboard choose close and focus return', () => {
    const onChoose = vi.fn();
    const onClose = vi.fn();
    const items = ADMIN_ENTRIES.filter((entry) => ['iam', 'basic', 'common'].includes(entry.id));
    render(<HHLauncher items={items} active="iam" onChoose={onChoose} onClose={onClose} />);
    const trigger = screen.getByTestId('launcher-trigger');
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByRole('dialog', { name: '应用九宫格' });
    const iamItem = screen.getByRole('menuitem', { name: /IAM 身份管理/ });
    const basicItem = screen.getByRole('menuitem', { name: /基础配置/ });
    expect(document.activeElement).toBe(iamItem);
    expect(iamItem.getAttribute('aria-current')).toBe('page');

    fireEvent.keyDown(dialog, { key: 'ArrowRight' });
    expect(document.activeElement).toBe(basicItem);
    fireEvent.keyDown(document.activeElement as HTMLElement, { key: 'Enter' });
    expect(onChoose).toHaveBeenCalledWith('basic');
    expect(onChoose).toHaveBeenCalledTimes(1);
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(trigger);

    fireEvent.click(trigger);
    const reopened = screen.getByRole('dialog', { name: '应用九宫格' });
    fireEvent.keyDown(reopened, { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(document.activeElement).toBe(trigger);

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole('button', { name: '关闭应用切换' }));
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it('ac01 entrySwitchIsolatesMenusCacheAndShellContent', async () => {
    let state = createNavigationState(config, CONTRACT_ENTRY_MANIFEST, defaultDecision);
    expect(state.status).toBe('ready');
    expect(state.activeEntryId).toBe('iam');
    expect(state.menus.map((menu) => menu.title)).toEqual(['应用', '身份']);
    expect(Object.keys(state.cache).sort()).toEqual(['tenant-a:basic', 'tenant-a:iam', 'tenant-a:workflow']);

    const basicState = switchEntry(state, 'basic');
    expect(basicState.activeEntryId).toBe('basic');
    expect(basicState.menus.map((menu) => menu.title)).toEqual(['字典']);
    expect(basicState.menus.some((menu) => menu.id.startsWith('iam.'))).toBe(false);

    const denied = switchEntry(state, 'release');
    expect(denied).toBe(state);

    state = switchEntry(basicState, 'iam');
    expect(state.menus.map((menu) => menu.title)).toEqual(['应用', '身份']);

    const iamMenus = state.cache['tenant-a:iam'];
    const basicMenus = state.cache['tenant-a:basic'];
    const onRoute = vi.fn();
    const entries = [ADMIN_ENTRIES[0], ADMIN_ENTRIES[1]];
    const view = render(
      <HHShell
        entry="iam"
        menus={iamMenus}
        entries={entries}
        account={{ name: '管理员', tenantName: '租户甲' }}
        onRoute={onRoute}
      >
        <p>内容区域</p>
      </HHShell>,
    );
    expect(screen.getByTestId('current-entry').textContent).toContain('IAM 身份管理');
    expect(screen.getByTestId('account-area').textContent).toContain('管理员');
    expect(screen.getByLabelText('面包屑')).toBeTruthy();
    const menuLink = view.container.querySelector('[data-menu-id="iam.applications"]') as HTMLAnchorElement;
    expect(menuLink).toBeTruthy();
    fireEvent.click(menuLink);
    expect(onRoute).toHaveBeenCalledWith('iam.applications');

    view.rerender(
      <HHShell
        entry="basic"
        menus={basicMenus}
        entries={entries}
        account={{ name: '管理员', tenantName: '租户甲' }}
        onRoute={onRoute}
      >
        <p>内容区域</p>
      </HHShell>,
    );
    await waitFor(() => expect(screen.getByTestId('current-entry').textContent).toContain('基础配置'));
    await waitFor(() => expect(screen.queryByText('身份')).toBeNull());
    expect(view.container.querySelector('[data-menu-id="basic.dictionaries"]')).toBeTruthy();
    expect(view.container.querySelector('[data-menu-id="iam.applications"]')).toBeNull();
  });

  it('ac01 publicAuthEntryDoesNotLoadAdminShell', () => {
    const auth = ENTRY_REGISTRY.find((entry) => entry.kind === 'auth');
    expect(auth?.path).toBe('/login');
    const view = render(
      <HHShell entry="auth" menus={[]} entries={[auth as Entry]} onRoute={() => undefined}>
        <p>公共认证表单</p>
      </HHShell>,
    );
    expect(view.container.querySelector('[data-shell="plain-auth"]')).toBeTruthy();
    expect(screen.getByText('公共认证表单')).toBeTruthy();
    expect(screen.queryByTestId('current-entry')).toBeNull();
    expect(screen.queryByLabelText('面包屑')).toBeNull();
    expect(view.container.querySelector('.ant-pro-layout')).toBeNull();
  });

  it('ac02 emptyEntriesShowUnderstandableStateWithoutArbitraryJump', () => {
    const clientConfig: ShellRuntimeConfig = {
      ...config,
      requestedEntries: ['ops'],
      featureFlags: { 'entry:release': true },
    };
    const decision = makeDecision('tenant-empty', [], {});
    const resolved = resolveAuthorizedEntries(clientConfig, CONTRACT_ENTRY_MANIFEST, decision);
    expect(resolved.entries).toEqual([]);
    expect(resolved.rejectedClientEntries.sort()).toEqual(['ops', 'release']);

    const state = createNavigationState(clientConfig, CONTRACT_ENTRY_MANIFEST, decision);
    expect(state.status).toBe('empty');
    expect(state.activeEntryId).toBeNull();
    expect(state.menus).toEqual([]);

    const onBack = vi.fn();
    const view = render(<HHShell entry="" menus={[]} entries={[]} onRoute={() => undefined} onBack={onBack} />);
    expect(view.container.querySelector('[data-shell="empty"]')).toBeTruthy();
    expect(screen.getByText('暂无可访问的应用入口')).toBeTruthy();
    expect(view.container.querySelectorAll('a[href]').length).toBe(0);
    fireEvent.click(screen.getByRole('button', { name: '返回' }));
    expect(onBack).toHaveBeenCalledTimes(1);
  });

  it('ac02 launcherEmptyStateAndTenantSwitchDropsPreviousMenus', () => {
    render(<HHLauncher items={[]} active="iam" onChoose={() => undefined} onClose={() => undefined} />);
    const trigger = screen.getByTestId('launcher-trigger');
    fireEvent.click(trigger);
    expect(screen.getByText(EMPTY_LAUNCHER_MESSAGE)).toBeTruthy();
    expect(screen.queryByRole('menuitem')).toBeNull();
    fireEvent.keyDown(screen.getByRole('dialog'), { key: 'Escape' });
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(document.activeElement).toBe(trigger);

    const tenantA = createNavigationState(config, CONTRACT_ENTRY_MANIFEST, defaultDecision);
    expect(tenantA.menus.map((menu) => menu.title)).toEqual(['应用', '身份']);

    const tenantBDecision = makeDecision('tenant-b', ['iam'], { iam: [] });
    const tenantB = switchTenant(tenantA, 'tenant-b', config, CONTRACT_ENTRY_MANIFEST, tenantBDecision);
    expect(tenantB.tenantId).toBe('tenant-b');
    expect(tenantB.menus).toEqual([]);
    expect(Object.keys(tenantB.cache)).toEqual(['tenant-b:iam']);
    expect(tenantB.menus.some((menu) => menu.title === '应用' || menu.title === '身份')).toBe(false);

    const tenantC = switchTenant(
      tenantA,
      'tenant-c',
      config,
      CONTRACT_ENTRY_MANIFEST,
      makeDecision('tenant-c', ['basic'], { basic: ['basic.dictionaries'] }),
    );
    expect(tenantC.entries.map((entry) => entry.id)).toEqual(['basic']);
    expect(tenantC.menus.map((menu) => menu.title)).toEqual(['字典']);
    expect(JSON.stringify(tenantC.cache)).not.toContain('iam.');
  });

  it('ac02 rejectsArbitraryJumpAddressesAndUnregisteredMenus', () => {
    expect(isRegisteredPath('/admin')).toBe(true);
    expect(isRegisteredPath('/admin/applications')).toBe(true);
    expect(isRegisteredPath('/account/profile')).toBe(true);
    for (const unsafe of [
      'https://evil.example/x',
      'http://evil.example',
      '//evil.example/path',
      'javascript:alert(1)',
      '/admin/../ops',
      '/admin?next=https://evil',
      '/admin#frag',
      '/unknown',
      'admin',
      '',
    ]) {
      expect(isRegisteredPath(unsafe)).toBe(false);
    }

    const view = render(
      <HHShell
        entry="iam"
        menus={[
          { id: 'iam.applications', title: '应用', path: '/admin/applications', permission: 'iam:applications' },
          { id: 'iam.evil', title: '恶意外链', path: 'https://evil.example/x', permission: 'iam:evil' },
          { id: 'iam.arbitrary', title: '任意地址', path: '/arbitrary', permission: 'iam:arbitrary' },
        ]}
        entries={[ADMIN_ENTRIES[0]]}
        onRoute={() => undefined}
      />,
    );
    expect(view.container.querySelector('[data-menu-id="iam.applications"]')).toBeTruthy();
    expect(view.container.querySelector('[data-menu-id="iam.evil"]')).toBeNull();
    expect(view.container.querySelector('[data-menu-id="iam.arbitrary"]')).toBeNull();
    expect(screen.queryByText('恶意外链')).toBeNull();
    expect(screen.queryByText('任意地址')).toBeNull();
    expect(view.container.querySelector('a[href^="https://evil"]')).toBeNull();
  });

  it('ac03 appSwitchNeverReusesPreviousMenusOrCache', () => {
    const decision = makeDecision('tenant-a', ['iam', 'basic', 'workflow', 'ops'], {
      iam: ['iam.applications', 'iam.identities'],
      basic: ['basic.dictionaries'],
      workflow: ['workflow.todos'],
      ops: [],
    });
    const state = createNavigationState(config, CONTRACT_ENTRY_MANIFEST, decision);
    const toBasic = switchEntry(state, 'basic');
    expect(toBasic.menus.map((menu) => menu.title)).toEqual(['字典']);
    expect(toBasic.menus.every((menu) => menu.path.startsWith('/basic/'))).toBe(true);
    expect(toBasic.menus.some((menu) => menu.id.startsWith('iam.'))).toBe(false);

    const toWorkflow = switchEntry(toBasic, 'workflow');
    expect(toWorkflow.menus.map((menu) => menu.title)).toEqual(['待办']);
    expect(toWorkflow.menus.every((menu) => menu.path.startsWith('/workflow/'))).toBe(true);
    expect(toWorkflow.menus.some((menu) => menu.id.startsWith('basic.'))).toBe(false);

    const toOps = switchEntry(toWorkflow, 'ops');
    expect(toOps.activeEntryId).toBe('ops');
    expect(toOps.menus).toEqual([]);
    expect(toOps.cache['tenant-a:ops']).toEqual([]);
    expect(toOps.cache['tenant-a:workflow'].map((menu) => menu.title)).toEqual(['待办']);
  });

  it('ac03 unboundButtonCannotPublishAndLauncherDropsInvalidEntries', () => {
    const unbound: Entry = {
      id: 'ghost',
      appId: 'ghost',
      kind: 'admin',
      title: '幽灵应用',
      path: '/ghost',
      menuPrefix: 'ghost',
      menus: [{ id: 'ghost.publish', title: '发布', path: '', permission: '' }],
    };
    const traversal: Entry = {
      id: 'ghost2',
      appId: 'ghost2',
      kind: 'admin',
      title: '越界应用',
      path: '/ghost2',
      menuPrefix: 'ghost2',
      menus: [{ id: 'ghost2.run', title: '运行', path: '/ghost2/../ops/audit', permission: 'ghost2:run' }],
    };
    expect(canPublishEntry(unbound, [...ENTRY_REGISTRY, unbound, traversal])).toBe(false);
    expect(canPublishEntry(traversal, [...ENTRY_REGISTRY, unbound, traversal])).toBe(false);

    const registry = [...ENTRY_REGISTRY, unbound, traversal];
    const manifest = {
      revision: 'fixture',
      entries: [
        ...CONTRACT_ENTRY_MANIFEST.entries,
        { entryId: 'ghost', appId: 'ghost', routePath: '/ghost', menuIds: ['ghost.publish'] },
        { entryId: 'ghost2', appId: 'ghost2', routePath: '/ghost2', menuIds: ['ghost2.run'] },
      ],
    };
    const decision = makeDecision('tenant-a', ['iam', 'ghost', 'ghost2'], {
      iam: ['iam.applications'],
      ghost: ['ghost.publish'],
      ghost2: ['ghost2.run'],
    });
    const resolved = resolveAuthorizedEntries({ ...config, appId: 'ghost' }, manifest, decision, registry);
    expect(resolved.unpublishableEntries.sort()).toEqual(['ghost', 'ghost2']);
    expect(resolved.entries.map((entry) => entry.id)).toEqual(['iam']);

    const onChoose = vi.fn();
    const external = { ...unbound, id: 'external', title: '外部链接', path: 'https://evil.example/app' };
    render(
      <HHLauncher
        items={[ADMIN_ENTRIES[0], unbound, traversal, external]}
        active="iam"
        onChoose={onChoose}
        onClose={() => undefined}
      />,
    );
    fireEvent.click(screen.getByTestId('launcher-trigger'));
    expect(screen.getAllByRole('menuitem').length).toBe(1);
    expect(screen.getByRole('menuitem', { name: /IAM 身份管理/ })).toBeTruthy();
    expect(screen.queryByText('幽灵应用')).toBeNull();
    expect(screen.queryByText('越界应用')).toBeNull();
    expect(screen.queryByText('外部链接')).toBeNull();
    expect(onChoose).not.toHaveBeenCalled();
  });

  it('ac03 clientFlagsCannotEscalateServerAuthorization', () => {
    const clientConfig: ShellRuntimeConfig = {
      ...config,
      requestedEntries: ['release', 'ops'],
      featureFlags: { 'entry:release': true, 'menu:iam.identities': true, allowAll: true },
    };
    const decision = makeDecision('tenant-a', ['iam'], {
      iam: ['iam.applications', 'iam.unregistered', 'basic.dictionaries'],
      release: ['release.versions'],
    });
    const resolved = resolveAuthorizedEntries(clientConfig, CONTRACT_ENTRY_MANIFEST, decision);
    expect(resolved.entries.map((entry) => entry.id)).toEqual(['iam']);
    expect(resolved.visibleMenus.iam.map((menu) => menu.id)).toEqual(['iam.applications']);
    expect(resolved.rejectedClientEntries.sort()).toEqual(['ops', 'release']);
    expect(resolved.rejectedMenuIds.sort()).toEqual(['basic.dictionaries', 'iam.unregistered']);

    const state = createNavigationState(clientConfig, CONTRACT_ENTRY_MANIFEST, decision);
    expect(state.menus.map((menu) => menu.title)).toEqual(['应用']);
    expect(state.menus.some((menu) => menu.title === '身份')).toBe(false);
    expect(switchEntry(state, 'release')).toBe(state);
  });
});
