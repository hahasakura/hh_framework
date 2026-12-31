import React, { useEffect, useMemo, useState } from 'react';
import { ProLayout } from '@ant-design/pro-components';
import HHLauncher from './HHLauncher';
import {
  EMPTY_ENTRIES_MESSAGE,
  ENTRY_REGISTRY,
  isRegisteredPath,
  type Entry,
  type MenuResource,
} from './shellModel';
import './shell.css';

export interface HHShellProps {
  /** 当前入口 id；公共认证入口不加载管理壳。 */
  entry: string;
  /** 当前入口已授权的菜单资源（已叠加服务端决策）。 */
  menus: MenuResource[];
  /** 紧凑模式：默认折叠侧栏。 */
  compact?: boolean;
  /** 菜单路由事件，由页面负责刷新与权限恢复。 */
  onRoute: (id: string) => void;
  /** 已授权入口列表；提供后头部展示应用九宫格。 */
  entries?: Entry[];
  /** 切换入口回调；未提供时回退到 onRoute。 */
  onChooseEntry?: (id: string) => void;
  onAccount?: () => void;
  onLogout?: () => void;
  onBack?: () => void;
  account?: { name: string; tenantName: string };
  breadcrumb?: string[];
  children?: React.ReactNode;
}

/**
 * 统一后台导航壳（CMP-001）：ProLayout 呈现侧栏、面包屑、账号区域、
 * 应用九宫格入口与当前入口标识；仅消费已授权、已登记路由，不内置演示菜单。
 */
export default function HHShell(props: HHShellProps) {
  const {
    entry,
    menus,
    compact = false,
    onRoute,
    entries,
    onChooseEntry,
    onAccount,
    onLogout,
    onBack,
    account,
    breadcrumb,
    children,
  } = props;
  const [collapsed, setCollapsed] = useState(compact);
  const [focusedMenuId, setFocusedMenuId] = useState<string | null>(null);

  useEffect(() => {
    setCollapsed(compact);
  }, [compact]);

  // 入口或租户变化时清空焦点态，避免残留上一入口的选中状态
  const tenantName = account?.tenantName ?? '';
  useEffect(() => {
    setFocusedMenuId(null);
  }, [entry, tenantName]);

  const registry = useMemo(() => {
    const map = new Map(ENTRY_REGISTRY.map((item) => [item.id, item]));
    for (const item of entries ?? []) map.set(item.id, item);
    return map;
  }, [entries]);

  const active = registry.get(entry);

  // 公共认证入口：不加载 ProLayout、侧栏和账号区
  if (active?.kind === 'auth') {
    return (
      <div className="hh-plain-auth" data-shell="plain-auth" data-entry={active.id}>
        {children}
      </div>
    );
  }

  // 无授权入口：给出可理解状态，不渲染任意跳转
  if (!active || (entries !== undefined && entries.length === 0)) {
    return (
      <main className="hh-shell-empty" role="status" data-shell="empty">
        <h1>{EMPTY_ENTRIES_MESSAGE}</h1>
        <p>当前账号暂无已授权应用，请联系管理员或返回授权入口。</p>
        {onBack ? (
          <button type="button" className="hh-shell-back" onClick={onBack}>
            返回
          </button>
        ) : null}
      </main>
    );
  }

  // 仅渲染已登记且属于当前入口前缀的菜单，防止任意地址进入导航
  const safeMenus = (Array.isArray(menus) ? menus : []).filter(
    (menu) =>
      Boolean(menu?.id) &&
      Boolean(menu.title) &&
      isRegisteredPath(menu.path) &&
      menu.path.startsWith(`${active.path}/`),
  );
  const menuIdByPath = new Map(safeMenus.map((menu) => [menu.path, menu.id]));
  const launcherEntries = (entries ?? []).filter(
    (item) => item && item.kind !== 'auth' && isRegisteredPath(item.path),
  );
  const breadcrumbItems = breadcrumb && breadcrumb.length > 0 ? breadcrumb : [active.title, '工作区'];

  return (
    <ProLayout
      key={`${active.id}:${tenantName}`}
      className="hh-shell"
      title="HH Framework"
      logo={
        <span className="hh-shell-mark" aria-hidden="true">
          HH
        </span>
      }
      layout="side"
      siderWidth={218}
      headerHeight={50}
      fixedHeader
      collapsed={collapsed}
      onCollapse={(value) => setCollapsed(Boolean(value))}
      contentStyle={{ padding: 0 }}
      menuDataRender={() => safeMenus.map((menu) => ({ path: menu.path, name: menu.title }))}
      menuItemRender={(item, dom) => {
        const menuId = menuIdByPath.get(item.path ?? '');
        if (!menuId) return <span className="hh-menu-unbound">{dom}</span>;
        return (
          <a
            href={item.path}
            className="hh-menu-link"
            data-menu-id={menuId}
            data-focused={focusedMenuId === menuId ? 'true' : 'false'}
            onClick={(event) => {
              event.preventDefault();
              setFocusedMenuId(menuId);
              onRoute(menuId);
            }}
          >
            {dom}
          </a>
        );
      }}
      actionsRender={() => (
        <div className="hh-shell-actions">
          <span className="hh-entry-badge" data-testid="current-entry">
            当前入口：{active.title}
          </span>
          {entries !== undefined ? (
            <HHLauncher
              items={launcherEntries}
              active={active.id}
              onChoose={(id) => (onChooseEntry ? onChooseEntry(id) : onRoute(id))}
              onClose={() => undefined}
            />
          ) : null}
          <div className="hh-account-area" data-testid="account-area" aria-label="账号区域">
            <span className="hh-account-name">{account?.name ?? '当前账号'}</span>
            {account?.tenantName ? <span className="hh-account-tenant">{account.tenantName}</span> : null}
            <button type="button" className="hh-account-button" onClick={() => onAccount?.()}>
              账号
            </button>
            {onLogout ? (
              <button type="button" className="hh-account-button" onClick={onLogout}>
                退出
              </button>
            ) : null}
          </div>
        </div>
      )}
    >
      <div className="hh-shell-content" data-entry={active.id}>
        <nav className="hh-breadcrumb" aria-label="面包屑">
          <ol>
            {breadcrumbItems.map((label, index) => (
              <li key={`${label}-${index}`}>
                {index === breadcrumbItems.length - 1 ? (
                  <span aria-current="page">{label}</span>
                ) : (
                  <span>{label}</span>
                )}
              </li>
            ))}
          </ol>
        </nav>
        <div className="hh-shell-body">{children}</div>
      </div>
    </ProLayout>
  );
}
