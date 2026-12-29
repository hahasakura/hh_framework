import React from 'react'
import { DesignIcon } from '../components/DesignIcon'
import type { DesignIconName } from './designIcons'
import sites from './sites.json'
export { sites }
export type Site = keyof typeof sites
export const siteIds = Object.keys(sites) as Site[]

export type NavItem = { key: string; label: string; icon?: React.ReactNode; children?: NavItem[] }

// 一级菜单与应用入口使用 DesignIcon 线性图标，二级导航保留文字缩进。
// 统一身份认证平台的五个一级菜单与资产包 docs/ui/HH-Framework-IAM.html 的系统框架一致：
// 工作台 Home / 身份管理 Team / 访问控制 SafetyCertificate / 应用与安全 Api / 系统设置 Setting。
const menuIconByName: Record<string, DesignIconName> = {
  // 统一身份认证平台
  工作台: 'Home',
  身份管理: 'Team',
  访问控制: 'SafetyCertificate',
  应用与安全: 'Api',
  系统设置: 'Setting',
  // 审批平台
  我的审批: 'CheckCircle',
  审批管理: 'Snippets',
  平台接入: 'Api',
  // 实时网关
  运行监控: 'Dashboard',
  网关管理: 'Api',
  流量治理: 'Thunderbolt',
  配置治理: 'Control',
  监控分析: 'Eye',
  系统管理: 'Setting',
  诊断工具: 'Tool',
  // 消息中心
  我的消息: 'Mail',
  消息配置: 'Setting',
  接入与运维: 'Interaction',
  // 任务中心
  任务管理: 'Schedule',
  数据交换: 'Swap',
  通用服务: 'Appstore',
  // 统一能力开放平台（一级分组 + 二级菜单）
  运营: 'Appstore',
  总览: 'Appstore',
  审批中心: 'CheckCircle',
  企业: 'Bank',
  企业账号: 'Idcard',
  合作伙伴: 'Team',
  应用: 'Appstore',
  能力与监控: 'Api',
  能力提供方: 'Bank',
  能力目录: 'Book',
  流控与安全: 'SafetyCertificate',
  调用日志: 'FileText',
  推送监控: 'Dashboard',
  商业运营: 'Shop',
  开放产品: 'Appstore',
  商业套餐: 'Container',
  订购管理: 'Shopping',
  计量明细: 'PieChart',
  账单管理: 'AccountBook',
  结算管理: 'Swap',
  服务与生态: 'CustomerService',
  服务保障: 'CustomerService',
  服务公告: 'Notification',
  伙伴工单: 'Tool',
  生态运营: 'Product',
  商业治理: 'SafetyCertificate',
  版本发布: 'Rocket',
  商业对账: 'AccountBook',
  运营告警: 'Alert',
}
const fallbackIcons: DesignIconName[] = ['Appstore', 'FileText', 'Setting', 'Team', 'Api']
export function iconForMenu(label: string, seed = 0): React.ReactNode {
  let hash = seed
  for (const ch of label) hash = (hash * 31 + ch.charCodeAt(0)) >>> 0
  const name = menuIconByName[label] ?? fallbackIcons[hash % fallbackIcons.length]
  return <DesignIcon name={name} />
}

import { State, canUse, users, active } from './mockData'
export type Item = { path: string; label: string; group: string; access: string }
export const pages: Item[] = [
  ['/', '基础运行页', '', 'public'],
  ['/login', '品牌登录', '身份认证', 'public'],
  ['/switch', '应用与租户选择', '身份认证', 'all'],
  ['/activate', '首次激活', '身份认证', 'public'],
  ['/manage/tenants', '企业开通', '平台治理', 'platform'],
  ['/manage/directory', '组织与成员', '身份与组织', 'tenant'],
  ['/manage/apps', '应用接入', '平台治理', 'platform'],
  ['/manage/resources', '资源目录', '平台治理', 'platform'],
  ['/manage/roles', '角色与授权', '访问控制', 'tenant'],
  ['/me/permissions', '我的权限', '访问控制', 'all'],
  ['/manage/diagnostics', '授权诊断', '访问控制', 'tenant'],
  ['/audit', '审计中心', '安全治理', 'audit'],
  ['/data/dictionaries', '数据字典', '基础数据', 'tenant'],
  ['/data/settings', '参数与开关', '基础数据', 'tenant'],
  ['/files', '文件与引用', '通用服务', 'user'],
  ['/operations/jobs', '作业与调度', '通用服务', 'tenant'],
  ['/exchange/exports', '导出记录', '数据交换', 'tenant'],
  ['/exchange/imports', '批量导入', '数据交换', 'tenant'],
  ['/messages/templates', '站内模板', '消息通知', 'tenant'],
  ['/messages/inbox', '站内信', '消息通知', 'user'],
  ['/workflow/definitions', '审批定义', '流程协同', 'tenant'],
  ['/workflow/mine', '审批中心', '我的审批', 'user'],
  ['/versions', '接入清单', '版本中心', 'release'],
  ['/versions/detail', '版本详情', '版本中心', 'release'],
  ['/versions/upgrades', '升级跟踪', '版本中心', 'release'],
  ['/demo', '接入方 A 与 B', '接入验证', 'demo'],
  ['/studio/topology', 'Studio 拓扑', 'Studio 预览', 'studio'],
  ['/studio/certificates', '证书引用', 'Studio 预览', 'studio'],
  ['/studio/releases', '发布面板', 'Studio 预览', 'studio'],
].map(([path, label, group, access]) => ({ path, label, group, access }))

export const aliases: Record<string, string> = {
  '@消息中心/message.1.1': '/messages/inbox',
  '@消息中心/message.2.2': '/messages/channels',
  '@版本中心/version.1.1': '/versions',
  '@版本中心/version.1.4': '/versions/upgrades',
}
export const entryId = siteIds.find((id) => location.pathname.endsWith('/' + id + '.html')) || 'iam'
export const menuLinks: Record<string, string> = {
  '/manage/tenants': '/identity.tenants.list',
  '/manage/apps': '/appsec.apps',
  '/manage/resources': '/access.resources',
  '/manage/roles': '/access.roles',
  '/audit': '/appsec.audit',
  '/manage/directory': '/identity.org.tree',
  '/manage/diagnostics': '/access.diagnostics',
  '/me/permissions': '/system.mine',
}
export function siteOf(path: string): Site {
  if (path.startsWith('/workflow/')) return 'approval'
  if (path.startsWith('/messages/')) return 'messages'
  if (path.startsWith('/gateway/')) return 'gateway'
  if (path.startsWith('/open/')) return 'openplatform'
  if (/^\/(operations|exchange|data)\//.test(path) || path === '/files') return 'tasks'
  return 'iam'
}
export function entryPath() {
  return sites[entryId].start
}
export function descendants(nav: NavItem[]): NavItem[] {
  return nav.flatMap((n) => (n.children ? descendants(n.children) : [n]))
}
function accessFor(path: string) {
  if (path === '/welcome') return 'public'
  if (['/system.security', '/system.mine', '/system.branding'].includes(path)) return 'all'
  if (
    [
      '/access.requests.mine',
      '/system.requests',
      '/messages/preferences',
      '/workflow/mine',
      '/workflow/todo',
      '/workflow/applied',
      '/workflow/cc',
    ].includes(path)
  )
    return 'user'
  if (path === '/appsec.audit') return 'audit'
  if (
    [
      '/identity.tenants.list',
      '/identity.tenants.detail',
      '/identity.providers',
      '/identity.pools',
      '/system.platform',
      '/system.serviceAccounts',
      '/access.resources',
      '/access.apis',
    ].includes(path) ||
    path.startsWith('/appsec.')
  )
    return 'platform'
  return 'tenant'
}
for (const id of siteIds) {
  for (const section of sites[id].groups) {
    const items = descendants([section])
    items.forEach(({ key, label }, j) => {
      const path = '/' + key
      if (!pages.some((x) => x.path === path))
        pages.push({ path, label, group: section === items[0] ? '' : section.label, access: accessFor(path) })
      if (id === 'gateway')
        aliases[
          '@实时网关控制台/gateway.' +
            (sites.gateway.groups.findIndex((g) => g.key === section.key) + 1) +
            '.' +
            (j + 1)
        ] = path
    })
  }
}
export function allowed(s: State, p: Item) {
  if (p.access === 'public') return true
  if (!s.logged) return false
  if (p.access === 'studio') return s.studio && s.persona === 'release'
  if (p.access === 'all' && p.path === '/switch') return true
  if (s.persona === 'release' || s.persona === 'platform')
    return ['all', s.persona, ...(s.persona === 'platform' ? ['audit'] : [])].includes(p.access)
  const who = s.spaces[s.tenant].people.find((m) => m.name === users[s.persona])
  if (!who?.active || !active(who) || !s.tenants.some((t) => t.name === s.tenant && t.status === '已激活'))
    return false
  if (p.access === 'demo') return canUse(s, s.product)
  return ['user', 'all', ...(s.persona === 'tenant' ? ['audit', 'tenant'] : [])].includes(p.access)
}
