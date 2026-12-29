import { useEffect, useState, type ReactNode } from 'react'
import { Layout, Menu, Drawer, Breadcrumb, Button, Grid, type MenuProps } from 'antd'
import { useThemeMode } from '../theme-mode'
import { size } from '../design/theme'
import { BrandLogo } from '../components/Brand'
import { DesignIcon } from '../components/DesignIcon'

type FrameProps = {
  title: string
  logo?: ReactNode
  siteMark?: ReactNode
  breadcrumbs: string[]
  navigation: Pick<MenuProps, 'items' | 'selectedKeys' | 'openKeys' | 'onOpenChange' | 'onClick'>
  tools: ReactNode
  children: ReactNode
  footer?: ReactNode
}

export function Frame({ title, logo, siteMark, breadcrumbs, navigation, tools, children, footer }: FrameProps) {
  const { openSettings } = useThemeMode()
  const { md, lg } = Grid.useBreakpoint()
  const [folded, fold] = useState(false)
  const [drawer, show] = useState(false)
  const collapsed = md && (!lg || folded)
  useEffect(() => {
    show(false)
  }, [md, lg])
  function menu(inRail: boolean) {
    return (
      <Menu
        {...navigation}
        className="main-menu"
        mode="inline"
        inlineIndent={16}
        inlineCollapsed={inRail}
        openKeys={inRail ? undefined : navigation.openKeys}
        onOpenChange={inRail ? undefined : navigation.onOpenChange}
        onClick={(event) => {
          show(false)
          navigation.onClick?.(event)
        }}
      />
    )
  }
  return (
    <Layout className="hh-shell">
      <Layout.Header className="header">
        <div className="header-left">
          {!md && (
            <Button type="text" aria-label="打开菜单" icon={<DesignIcon name="Menu" />} onClick={() => show(true)} />
          )}
          <div className="brand" aria-label={title}>
            <span className="brand-logo">{logo || <BrandLogo kind="header" decorative />}</span>
            <b>{title}</b>
          </div>
          <Breadcrumb
            items={breadcrumbs.map((label, index) => ({
              title:
                index === 0 && siteMark ? (
                  <span className="site-crumb">
                    {siteMark}
                    {label}
                  </span>
                ) : (
                  label
                ),
            }))}
          />
        </div>
        <div className="header-actions">
          <Button
            type="text"
            title="UI 设置"
            aria-label="UI 设置"
            icon={<DesignIcon name="BgColors" />}
            onClick={openSettings}
          />
          {tools}
        </div>
      </Layout.Header>
      <Layout hasSider={!!md} className="hh-body">
        {md && (
          <Layout.Sider
            className="sider"
            width={size.sider}
            collapsedWidth={size.collapsed}
            collapsed={collapsed}
            theme="light"
            trigger={null}
          >
            <div className="menu-scroll">{menu(!!collapsed)}</div>
            {footer}
            <button
              type="button"
              className="sider-toggle"
              aria-label={collapsed ? '展开侧边栏' : '收起侧边栏'}
              onClick={() => (lg ? fold(!folded) : show(true))}
            >
              {collapsed ? <DesignIcon name="Right" /> : <DesignIcon name="Left" />}
            </button>
          </Layout.Sider>
        )}
        <Layout.Content className="content">{children}</Layout.Content>
      </Layout>
      <Drawer
        placement="left"
        title="工作台导航"
        size={size.sider}
        open={drawer}
        onClose={() => show(false)}
        className="hh-mobile-nav"
      >
        {menu(false)}
      </Drawer>
    </Layout>
  )
}
