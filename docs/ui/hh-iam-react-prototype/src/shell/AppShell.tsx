import React, { Suspense, useState, useEffect } from 'react'
import { Button, Dropdown, Drawer, Popover, Badge, Avatar, Input, Empty, Grid } from 'antd'
import { ProLayout, PageContainer } from '@ant-design/pro-components'
import { useThemeMode } from '../theme-mode'
import {
  allowed,
  iconForMenu,
  pages,
  NavItem,
  sites,
  siteIds,
  siteOf,
  menuLinks,
  entryId,
  descendants,
} from '../config/navigation'
import { personas, State, Persona } from '../config/mockData'
import { Context, useHH, useShell, home, useIdentities } from './context'
import { loadDemo } from './transfer'
import { AppSwitchLoading } from './AppSwitchLoading'
import { views, iamView, siteView } from './views'
import { Frame } from './Frame'
import { SiteMark } from '../components/SiteMark'
import { BrandLogo } from '../components/Brand'
import { DesignIcon } from '../components/DesignIcon'
import { EntryResult, type EntryArt } from '../components/EntryResult'
import { StatusDot, statusLabels, type ServiceStatus } from '../components/StatusDot'
import '../styles/roles.css'
import '../styles/shell-shared.css'
import '../styles/console.css'
import '../styles/security.css'
import '../styles/approval.css'
import '../styles/messages.css'
import '../styles/openplatform.css'
import '../styles/audit-pages.css'
import '../styles/iam-apps.css'
import '../styles/loading.css'
import '../styles/common-pages.css'
function Shell() {
  const { s, w, user, compact, path, go, switchApp, transition, visit, set } = useHH()
  const identify = useIdentities()
  const { dark, toggleDark, brandTone } = useThemeMode()
  const { lg } = Grid.useBreakpoint()
  const [panel, open] = useState('')
  const [query, search] = useState('')
  const page = pages.find((x) => x.path === path)
  const site = siteOf(path)
  const current = sites[site]
  const groups: NavItem[] = current.groups
  const [expanded, expand] = useState<string[]>([])
  const active = (menuLinks[path] || path).slice(1)
  const root = groups.find((g) => descendants([g]).some((n) => n.key === active))
  const sub = root?.children?.find((g) => g.children?.some((n) => n.key === active))
  const visible = (key: string) => {
    const item = pages.find((p) => p.path === '/' + key)
    if (!s.ready) return false
    return (
      !!item &&
      (allowed(s, item) || (site === 'iam' && s.logged && ['tenant', 'platform'].includes(s.persona)))
    )
  }
  const build = (items: NavItem[], depth = 0): NavItem[] =>
    items.flatMap((n): NavItem[] => {
      const children = n.children ? build(n.children, depth + 1) : undefined
      if (children ? !children.length : !visible(n.key)) return []
      return [
        {
          key: n.key,
          label: n.label,
          icon: depth === 0 || site === 'openplatform' ? iconForMenu(n.label) : undefined,
          children,
        },
      ]
    })
  const groupMenu = build(groups)
  const route = (dest: string) => {
    open('')
    go(dest)
  }
  useEffect(() => {
    open('')
    document.title = (page?.label || '入口不可用') + ' · ' + current.title
    expand((prev) => [
      ...new Set([
        ...prev,
        ...[
          root?.key,
          sub?.key,
          ...(site === 'approval' || site === 'openplatform' ? groups.map((g) => g.key) : []),
        ].filter((key): key is string => !!key),
      ]),
    ])
  }, [path, s.persona, s.tenant, page?.label, current.title, root?.key, sub?.key, site, groups])
  const tenantUser = s.logged && !['platform', 'release'].includes(s.persona)
  const myMessages =
    s.ready && tenantUser && pages.some((p) => p.path === '/messages/inbox' && allowed(s, p))
      ? w.inbox.filter((m) => m.to === user && (!s.offline || m.id <= s.cursor))
      : []
  const unread = myMessages.filter((m) => !m.read).length
  const context = !s.logged
    ? '未登录'
    : tenantUser
      ? s.tenant
      : s.persona === 'release'
        ? '发布治理'
        : '平台治理'
  const tiles = siteIds.filter((id) =>
    (id + sites[id].title).toLowerCase().includes(query.trim().toLowerCase()),
  )
  const appGrid = (
    <div className="app-grid-pop">
      <div className="app-grid-title">
        应用导航<small>{siteIds.length} 个站点</small>
      </div>
      <Input
        placeholder="搜索站点"
        prefix={<DesignIcon name="Search" />}
        allowClear
        value={query}
        onChange={(e) => search(e.target.value)}
      />
      <div className="app-grid-items">
        {tiles.map((id) => (
          <button
            key={id}
            type="button"
            className="app-tile"
            aria-label={sites[id].label}
            aria-current={site === id ? 'page' : undefined}
            onClick={() => {
              if (id === site) {
                route(sites[id].start)
                return
              }
              open('')
              search('')
              switchApp(sites[id].start)
            }}
          >
            <span className="app-tile-icon"><SiteMark site={id} tone={brandTone} /></span>
            <span className="app-tile-name">{sites[id].label}</span>
            {site === id && <DesignIcon name="CheckCircle" className="tile-check" />}
          </button>
        ))}
        {!tiles.length && <Empty description="没有匹配的站点" />}
      </div>
      <Button block onClick={() => route('/switch')}>
        切换应用与租户
      </Button>
    </div>
  )
  const Screen = views[path] || (site === 'iam' ? iamView : siteView)
  const permitted = page && allowed(s, page) && (s.ready || path === '/')
  const enter = () => route(s.logged ? '/switch' : '/login')
  const status: ServiceStatus = !s.ready ? 'unknown' : s.offline ? 'offline' : 'online'
  const statusLabel = statusLabels[status]
  // 入口异常判定顺序：先判断服务，其次判断页面是否存在，再判断访问类型
  const entryArt: EntryArt = !s.ready ? 'service' : !page ? 'link' : 'permission'
  const entryTitle =
    s.logged && s.ready && page && ['platform', 'tenant'].includes(page.access)
      ? page.label
      : '当前入口不可用'
  const entrySubtitle = !s.ready
    ? '服务未就绪，请返回基础运行页恢复。'
    : page
      ? page.access === 'platform'
        ? '此功能由平台管理员维护，切换演示身份后即可查看。'
        : page.access === 'tenant'
          ? '此功能由租户管理员维护，切换演示身份后即可查看。'
          : '当前身份没有此入口的访问权限，或企业尚未开通。'
      : '原链接已停用，请重新选择功能。'
  const demoRole =
    page?.access === 'platform'
      ? '平台管理员'
      : ['release', 'studio'].includes(page?.access || '')
        ? '版本核验人'
        : '租户管理员'
  if (transition) return <AppSwitchLoading stage={transition} />
  return (
    <ProLayout pure title={false} menuRender={false} headerRender={false}>
      <Frame
        title={current.title}
        logo={
          site === 'iam' ? (
            <BrandLogo kind={compact ? 'header-compact' : lg ? 'framework' : 'header'} decorative />
          ) : (
            <SiteMark site={site} tone={brandTone} size={compact ? 24 : 28} />
          )
        }
        siteMark={<SiteMark site={site} tone={brandTone} size={18} />}
        breadcrumbs={[
          ...(page?.group ? [page.group] : []),
          ...(sub ? [sub.label] : []),
          page?.label || '入口不可用',
        ]}
        navigation={{
          items: groupMenu,
          selectedKeys: [active],
          openKeys: expanded,
          onOpenChange: expand,
          onClick: ({ key }) => route('/' + key),
        }}
        footer={
          <div className="sider-bottom">
            <span
              className="sider-status"
              data-status={status}
              data-label={'服务状态：' + statusLabel}
              tabIndex={0}
              role="status"
              aria-label={'服务状态：' + statusLabel}
              title={'服务状态：' + statusLabel}
            >
              <StatusDot status={status} />
              <span className="sider-status-text">{statusLabel}</span>
            </span>
            <span className="sider-version">V3.1 · 本地交互原型</span>
          </div>
        }
        tools={
          <>
            {s.logged && (
              <Popover
                trigger="click"
                placement="bottomRight"
                open={panel === 'search'}
                onOpenChange={(v) => {
                  open(v ? 'search' : '')
                  search('')
                }}
                content={
                  <div className="hh-search">
                    <Input
                      placeholder="搜索本站菜单"
                      allowClear
                      value={query}
                      onChange={(e) => search(e.target.value)}
                      onPressEnter={() => {
                        const n = descendants(groupMenu).find((n) => n.label.includes(query.trim()))
                        if (n) route('/' + n.key)
                      }}
                    />
                    <div>
                      {descendants(groupMenu)
                        .filter((n) => n.label.includes(query.trim()))
                        .map((n) => (
                          <button key={n.key} className="hh-choice" onClick={() => route('/' + n.key)}>
                            {n.label}
                          </button>
                        ))}
                    </div>
                  </div>
                }
              >
                <Button aria-label="搜索菜单" type="text" icon={<DesignIcon name="Search" />} />
              </Popover>
            )}
            {s.logged && (
              <Button type="text" className="hh-context" icon={<DesignIcon name="Swap" />} onClick={enter}>
                {path === '/demo' ? s.product + ' · ' : ''}
                {context}
              </Button>
            )}
            <Button
              type="text"
              aria-label="切换明暗主题"
              icon={dark ? <DesignIcon name="Sun" /> : <DesignIcon name="Moon" />}
              onClick={toggleDark}
            />
            {s.logged && (
              <Popover
                placement="bottomRight"
                trigger="click"
                content={appGrid}
                open={panel === 'grid'}
                onOpenChange={(v) => {
                  open(v ? 'grid' : '')
                  search('')
                }}
              >
                <Button
                  type="text"
                  aria-label="应用导航"
                  title="应用导航"
                  icon={
                    <svg aria-hidden="true" focusable="false" width="16" height="16" viewBox="0 0 24 24" fill="none">
                      <g fill="currentColor">
                        {Array.from({ length: 9 }, (_, i) => (
                          <rect
                            key={i}
                            x={2 + 8 * (i % 3)}
                            y={2 + 8 * Math.floor(i / 3)}
                            width="4"
                            height="4"
                            rx="1.2"
                          />
                        ))}
                      </g>
                    </svg>
                  }
                />
              </Popover>
            )}
            {tenantUser && (
              <Badge count={unread} size="small">
                <Button
                  type="text"
                  aria-label="通知中心"
                  onClick={() => open('notice')}
                  icon={<DesignIcon name="Bell" />}
                />
              </Badge>
            )}
            {s.logged ? (
              <Dropdown
                trigger={['click']}
                menu={{
                  items: [
                    { key: 'profile', label: '个人中心' },
                    { key: '/system.security', label: '账号安全' },
                    { key: '/', label: '基础运行页' },
                    ...(s.persona === 'release'
                      ? [
                          { key: '/versions', label: '版本中心' },
                          ...(s.studio
                            ? [
                                { key: '/studio/topology', label: 'Studio 拓扑' },
                                { key: '/studio/certificates', label: '证书引用' },
                                { key: '/studio/releases', label: '发布面板' },
                              ]
                            : []),
                        ]
                      : []),
                    { key: '/me/permissions', label: '我的权限' },
                    { key: '/switch', label: '切换应用与租户' },
                    { type: 'divider' },
                    {
                      type: 'group',
                      label: '切换演示身份',
                      children: (Object.keys(personas) as Persona[]).map((id) => ({
                        key: id,
                        label: personas[id],
                        disabled: id === s.persona,
                      })),
                    },
                    { type: 'divider' },
                    { key: 'logout', label: '退出登录', danger: true },
                  ],
                  onClick: ({ key }) => {
                    if (key === 'profile') open('profile')
                    else if (key === 'logout')
                      go('/login', (d) => {
                        d.logged = false
                        d.offline = false
                      })
                    else if (key.startsWith('/')) route(key)
                    else {
                      const next = key as Persona
                      const local =
                        (site === 'approval' && ['tenant', 'reviewer', 'member', 'other'].includes(next)) ||
                        (site === 'messages' && ['tenant', 'reviewer', 'member', 'other'].includes(next)) ||
                        (site === 'tasks' && next === 'tenant') ||
                        (site === 'gateway' && next === 'tenant') ||
                        (site === 'openplatform' && next === 'tenant')
                      identify(next, local ? current.start : home(next))
                    }
                  },
                }}
              >
                <button className="profile" aria-label="账号与演示身份">
                  <Avatar size={28}>{user[0]}</Avatar>
                  <span className="profile-name">
                    {user} · {personas[s.persona]}
                  </span>
                  <DesignIcon name="Down" className="mini" />
                </button>
              </Dropdown>
            ) : (
              <Button onClick={enter}>登录</Button>
            )}
          </>
        }
      >
        <PageContainer title={false} pageHeaderRender={false} ghost>
          <div key={visit} className="hh-page">
            {permitted && Screen ? (
              <Suspense
                fallback={
                  <div className="hh-route-loading" role="status" aria-live="polite" aria-atomic="true">
                    正在加载页面…
                  </div>
                }
              >
                <Screen />
              </Suspense>
            ) : (
              <EntryResult
                art={entryArt}
                title={entryTitle}
                subtitle={entrySubtitle}
                actions={
                  <>
                    {s.ready && s.logged && page && (
                      <Button
                        type="primary"
                        onClick={() =>
                          identify(
                            page.access === 'platform'
                              ? 'platform'
                              : ['release', 'studio'].includes(page.access)
                                ? 'release'
                                : 'tenant',
                            path,
                          )
                        }
                      >
                        切换为{demoRole}预览
                      </Button>
                    )}
                    <Button onClick={() => route('/')}>返回运行概览</Button>
                  </>
                }
              />
            )}
          </div>
        </PageContainer>
      </Frame>
      <Drawer
        title="个人中心"
        open={panel === 'profile'}
        onClose={() => open('')}
        size={compact ? '100%' : 420}
      >
        <div className="hh-stack">
          <Avatar size={48}>{user[0]}</Avatar>
          <b>
            {user} · {personas[s.persona]}
          </b>
          <p>
            {context} · 用户池 {s.pool}
          </p>
          <p>认证与多因素验证由受信任的身份提供方托管，本地不采集凭据。</p>
          <Button onClick={() => route('/me/permissions')}>我的权限</Button>
          <Button onClick={() => route('/login')}>重新认证</Button>
          <Button
            danger
            onClick={() => {
              open('')
              go('/login', (d) => {
                d.logged = false
                d.offline = false
              })
            }}
          >
            本端退出
          </Button>
        </div>
      </Drawer>
      <Drawer
        title={'通知中心 · ' + unread + ' 条未读'}
        open={panel === 'notice'}
        onClose={() => open('')}
        extra={
          <Button
            type="link"
            disabled={!unread}
            onClick={() =>
              set((_, x) =>
                x.inbox
                  .filter((m) => myMessages.some((a) => a.id === m.id))
                  .forEach((m) => {
                    m.read = true
                  }),
              )
            }
          >
            全部已读
          </Button>
        }
      >
        {myMessages.slice(0, 6).map((m) => (
          <button
            key={m.id}
            className="hh-choice"
            onClick={() => {
              set((_, x) => {
                x.inbox.find((a) => a.id === m.id)!.read = true
              })
              route('/messages/inbox')
            }}
          >
            <Badge dot={!m.read} />
            {m.title}
            <small>{m.time}</small>
          </button>
        ))}
        {!myMessages.length && <Empty description="暂无通知" />}
        <Button block onClick={() => route('/messages/inbox')}>
          全部站内信
        </Button>
      </Drawer>
    </ProLayout>
  )
}
const demo = loadDemo(entryId)
export default function AppShell() {
  const [start, init] = useState<State>()
  useEffect(() => {
    demo.then(init)
  }, [])
  return start ? <Session start={start} /> : null
}
function Session({ start }: { start: State }) {
  const state = useShell(start)
  return (
    <Context.Provider value={state}>
      <Shell />
    </Context.Provider>
  )
}
