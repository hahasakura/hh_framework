import { useState } from 'react'
import { Button, Card, Select, Space, Tag, Tabs, Descriptions, Row, Col, Result } from 'antd'
import {
  ArrowRightOutlined,
  RightOutlined,
  SafetyCertificateOutlined,
  AppstoreOutlined,
  AuditOutlined,
  TeamOutlined,
  SettingOutlined,
  KeyOutlined,
  CloudServerOutlined,
} from '@ant-design/icons'
import { Heading, GridList, useHH, StateTag } from '../shell/context'
import { useThemeMode } from '../theme-mode'
import { sites, descendants, pages, allowed, siteIds } from '../config/navigation'
import { personas } from '../config/mockData'
import { Workflow } from './GovernancePages'
import { AdminScopePage } from './AdminScopePage'
import { Catalog, type CatalogSpec } from './Catalog'
import { Security, PasswordRules, MfaPolicy, Keys } from './IamSecurity'
import { ApiList } from './ApiList'

function Start() {
  const { s, w, user, go } = useHH()
  const quick = [
    ['角色与权限', '配置角色、功能矩阵和成员授权', '/access.roles'],
    ['应用接入', '管理客户端、回调地址和用户池', '/appsec.apps'],
    ['安全审计', '按请求号追溯变更与操作结果', '/appsec.audit'],
  ]
  const icons = [<SafetyCertificateOutlined />, <AppstoreOutlined />, <AuditOutlined />]
  const categories = [<TeamOutlined />, <KeyOutlined />, <CloudServerOutlined />, <SettingOutlined />]
  const admin = ['platform', 'tenant'].includes(s.persona)
  const allowedLink = (key: string) => pages.some((p) => p.path === '/' + key && allowed(s, p))
  if (!s.logged)
    return (
      <Result
        title="欢迎使用统一身份认证平台"
        extra={
          <Button type="primary" onClick={() => go('/login')}>
            登录
          </Button>
        }
      />
    )
  return (
    <Row gutter={[0, 12]} className="iam-start">
      <Col xs={24} xl={16}>
        <div className="hh-stack">
          <Card variant="borderless" title="统一身份认证平台速览" extra={<Tag color="blue">HH IAM</Tag>}>
            <div className="welcome-title">
              <div className="iam-mark">
                <SafetyCertificateOutlined />
              </div>
              <div>
                <h1>欢迎使用统一身份认证平台</h1>
                <span>
                  {user} · {personas[s.persona]} ·{' '}
                  {s.persona === 'platform' ? '平台治理' : s.persona === 'release' ? '版本核验' : s.tenant}
                </span>
              </div>
            </div>
            <p>
              统一管理登录会话、组织身份、角色授权、应用接入和安全审计。通过右上角的应用导航切换独立站点。
            </p>
            <Space wrap>
              <Button
                type="primary"
                onClick={() =>
                  go(
                    s.persona === 'release'
                      ? '/versions'
                      : s.persona === 'platform'
                        ? '/appsec.apps'
                        : admin
                          ? '/access.roles'
                          : '/system.mine',
                  )
                }
              >
                进入工作台 <ArrowRightOutlined />
              </Button>
              <Button onClick={() => go('/switch')}>切换应用与租户</Button>
              <Button onClick={() => go('/')}>基础运行页</Button>
            </Space>
          </Card>
          <Card title="核心能力" variant="borderless" className="iam-index">
            {sites.iam.groups.slice(1).map((group, i) => {
              const children = descendants([group]).filter((n) => admin || allowedLink(n.key))
              if (!children.length) return null
              return (
                <section key={group.key}>
                  <div>
                    {categories[i]}
                    <b>{group.label}</b>
                  </div>
                  <div>
                    {children.slice(0, 6).map((n) => (
                      <Button type="link" key={n.key} onClick={() => go('/' + n.key)}>
                        {n.label}
                      </Button>
                    ))}
                  </div>
                </section>
              )
            })}
          </Card>
        </div>
      </Col>
      <Col xs={24} xl={8}>
        <div className="hh-stack">
          <Card title="常用入口" className="quick-links" variant="borderless">
            {(admin
              ? quick
              : [
                  ['我的权限', '按当前身份查看有效授权', '/system.mine'],
                  ['账号安全', '管理个人资料与多因素认证', '/system.security'],
                  ['品牌主题', '统一调整五站界面', '/system.branding'],
                ]
            ).map(([title, desc, url], i) => (
              <button key={url} className="hh-choice" onClick={() => go(url)}>
                <span className="quick-icon">{icons[i]}</span>
                <span>
                  <b>{title}</b>
                  <small>{desc}</small>
                </span>
                <RightOutlined />
              </button>
            ))}
          </Card>
          <Card title="平台概览" variant="borderless" extra={<Tag>本地演示</Tag>}>
            <div className="iam-numbers">
              {[
                ['独立站点', siteIds.length],
                ['接入应用', s.apps.length],
                ['角色', w.roles.length],
                ['权限项', s.resources.length],
              ].map(([k, v]) => (
                <div key={k}>
                  {k}
                  <strong>{v}</strong>
                </div>
              ))}
            </div>
          </Card>
        </div>
      </Col>
    </Row>
  )
}
const groups: CatalogSpec = {
  subject: '用户组',
  desc: '按组织或协作关系维护成员集合',
  fields: ['用户组', '标识', '成员', '状态'],
  rows: [
    ['产品与研发', 'product_dev', '张明、李娜', '启用'],
    ['复核组', 'review', '林晓、苏杭', '启用'],
  ],
}
function GroupDetail() {
  const { w, go } = useHH()
  const records =
    w.configRows['/identity.groups.list'] ||
    groups.rows.map((row) => Object.fromEntries(groups.fields.map((f, i) => [f, row[i]])))
  const [index, pick] = useState(0)
  const g = records[index]
  return (
    <>
      <Heading extra={<Button onClick={() => go('/identity.groups.list')}>用户组列表</Button>} />
      <Card
        title={g['用户组']}
        variant="borderless"
        extra={
          <Select
            value={index}
            options={records.map((r, value) => ({ label: r['用户组'], value }))}
            onChange={pick}
          />
        }
      >
        <Descriptions items={groups.fields.slice(1).map((label) => ({ label, children: g[label] }))} />
      </Card>
    </>
  )
}
function DirectoryConfig() {
  const { w, path, s, go } = useHH()
  const members = w.people.filter((m) => m.active)
  const catalog: Record<string, CatalogSpec> = {
    '/identity.positions': {
      subject: '岗位',
      desc: '岗位定义与任职关系',
      fields: ['岗位名称', '岗位编码', '所属组织', '状态'],
      rows: [
        ['专员', 'staff', '运营组', '启用'],
        ['部门主管', 'lead', '研发组', '启用'],
        ['财务复核', 'finance', '财务部', '启用'],
      ],
      choices: { 所属组织: w.orgs.map((x) => x.name) },
    },
    '/identity.groups.list': groups,
    '/identity.attributes.definitions': {
      subject: '属性定义',
      desc: '维护账号扩展字段的类型与取值规则',
      fields: ['属性名称', '属性编码', '类型', '状态'],
      rows: [
        ['工号', 'staff_no', '文本', '启用'],
        ['入职日期', 'joined_at', '日期', '启用'],
      ],
      choices: { 类型: ['文本', '日期', '数字', '布尔值'] },
    },
    '/identity.attributes.values': {
      subject: '属性值',
      desc: '维护当前企业成员的扩展资料',
      fields: ['成员', '属性名称', '属性值'],
      rows: [
        ['张明', '工号', 'HH-0001'],
        ['李娜', '入职日期', '2024-05-16'],
      ],
      choices: {
        成员: members.map((m) => m.name),
        属性名称: w.configRows['/identity.attributes.definitions']?.map((r) => r['属性名称']) || [
          '工号',
          '入职日期',
        ],
      },
    },
    '/identity.pools': {
      subject: '用户池',
      desc: '同手机号在不同用户池拥有独立身份，池与租户分开管理。',
      fields: ['用户池', '签发方', '接入方', '状态'],
      rows: ['P', 'Q'].map((pool) => [
        pool,
        'Keycloak / ' + pool,
        s.apps
          .filter((a) => a.effective.includes(pool))
          .map((a) => a.name)
          .slice(0, 2)
          .join('、') || '—',
        '启用',
      ]),
      readOnly: true,
    },
    '/identity.providers': {
      subject: '身份源',
      desc: '管理托管身份提供方与逻辑用户池映射',
      fields: ['身份源', '协议', '用户池', '状态'],
      rows: [
        ['主身份源', 'OIDC', 'P', '启用'],
        ['独立身份源', 'OIDC', 'Q', '启用'],
      ],
      choices: { 协议: ['OIDC'], 用户池: ['P', 'Q'] },
    },
    '/identity.sessions': {
      subject: '会话',
      desc: '查看合成会话与最近活动，撤销仅影响列表中的模拟会话',
      fields: ['会话编号', '成员', '用户池', '应用', '状态'],
      rows: members
        .slice(1)
        .map((m, i) => ['S-00' + (i + 1), m.name, m.pool, m.pool === 'Q' ? '接入方 B' : '接入方 A', '在线']),
      readOnly: true,
      action: '结束会话',
    },
    '/access.data': {
      subject: '数据范围策略',
      desc: '按角色、资源和动作配置可见记录范围',
      fields: ['角色', '资源', '动作', '数据范围', '组织起点', '状态'],
      rows: w.policies.map((r) => [
        r.role,
        r.resource,
        r.action,
        r.scope,
        r.org,
        r.enabled ? '启用' : '停用',
      ]),
      choices: {
        角色: w.roles.map((r) => r.name),
        数据范围: ['无权', '本人', '部门', '部门及下级', '指定组织', '租户全部'],
      },
    },
    '/access.fields': {
      subject: '字段权限策略',
      desc: '分别配置读取、筛选、导出和写入方式',
      fields: ['字段', '角色', '读取', '筛选', '导出', '写入'],
      rows: w.masks.map((r) => [r.field, r.role, r.read, r.filter, r.export, r.write]),
      choices: {
        角色: w.roles.map((r) => r.name),
        读取: ['明文', '脱敏', '禁止'],
        筛选: ['允许', '禁止'],
        导出: ['允许', '脱敏', '禁止'],
        写入: ['允许', '禁止'],
      },
    },
  }
  const spec = catalog[path === '/identity.online' ? '/identity.sessions' : path]
  if (path === '/identity.online') {
    const list =
      w.configRows['/identity.sessions'] ||
      spec.rows.map((row) => Object.fromEntries(spec.fields.map((n, i) => [n, row[i]])))
    return (
      <>
        <Heading extra={<Button onClick={() => go('/identity.sessions')}>会话管理</Button>} />
        <GridList
          rows={list.filter((r) => r['状态'] === '在线')}
          columns={['成员', '用户池', '应用', '会话编号', '状态'].map((dataIndex) => ({
            dataIndex,
            title: dataIndex,
          }))}
        />
      </>
    )
  }
  return (
    <Catalog
      spec={spec}
      extra={
        path === '/identity.groups.list' ? (
          <Button onClick={() => go('/identity.groups.detail')}>用户组详情</Button>
        ) : path.startsWith('/access.') ? (
          <Button onClick={() => go('/access.roles')}>角色与权限</Button>
        ) : null
      }
    />
  )
}
function Applications() {
  const { path, s, go } = useHH()
  const binding = path === '/appsec.bindings',
    theme = path === '/appsec.themes',
    client = path === '/appsec.clients'
  return (
    <>
      <Heading
        desc="与应用接入共用登记信息，修改前须预览配置差异"
        extra={
          <Button type="primary" onClick={() => go('/appsec.apps')}>
            应用接入
          </Button>
        }
      />
      <GridList
        rows={s.apps.filter((a) => client || !a.machine)}
        columns={[
          { title: '产品', dataIndex: 'name' },
          ...(binding
            ? [
                {
                  title: '产品允许池',
                  render: (_: unknown, a: (typeof s.apps)[number]) => a.pools.join('、'),
                },
                {
                  title: '客户端允许池',
                  render: (_: unknown, a: (typeof s.apps)[number]) => a.allowed.join('、'),
                },
                {
                  title: '已生效',
                  render: (_: unknown, a: (typeof s.apps)[number]) => a.effective.join('、') || '无',
                },
              ]
            : theme
              ? [
                  { title: '登录主题', dataIndex: 'theme' },
                  { title: '入口', dataIndex: 'entry' },
                ]
              : [
                  { title: 'Client ID', dataIndex: 'client' },
                  {
                    title: '入口',
                    render: (_: unknown, a: (typeof s.apps)[number]) => (a.machine ? '服务身份' : a.entry),
                  },
                  { title: '环境', dataIndex: 'env' },
                ]),
          { title: '状态', render: (_, r) => <StateTag value={r.enabled ? '启用' : '停用'} /> },
          {
            title: '操作',
            render: (_, r) => (
              <Button
                type="link"
                onClick={() =>
                  go('/appsec.apps', (d) => {
                    d.inspectClient = r.client
                  })
                }
              >
                查看配置
              </Button>
            ),
          },
        ]}
      />
    </>
  )
}
function Delegation() {
  const { w, path } = useHH()
  const [tab, select] = useState('rules')
  const admin = path === '/access.admins'
  return (
    <>
      <Heading desc={admin ? '限定管理组织、可授角色与转授权限' : '互斥职责对与冲突成员核对'} />
      {!admin && (
        <Tabs
          activeKey={tab}
          onChange={select}
          items={[
            { label: '互斥规则', key: 'rules' },
            { label: '冲突报告', key: 'conflicts' },
          ]}
        />
      )}
      {tab === 'rules' ? (
        <AdminScopePage section={admin ? 'admins' : 'sod'} />
      ) : (
        <GridList
          rows={w.rules.map((r) => {
            const a = w.roles.find((x) => x.id === r.a)!,
              b = w.roles.find((x) => x.id === r.b)!
            return {
              pair: a.name + ' × ' + b.name,
              members: a.members.filter((m) => b.members.includes(m)).join('、') || '无冲突',
            }
          })}
          columns={[
            { title: '互斥角色', dataIndex: 'pair' },
            { title: '冲突成员', dataIndex: 'members' },
          ]}
        />
      )}
    </>
  )
}
export function IamPage() {
  const { path, s, go } = useHH()
  const { openSettings } = useThemeMode()
  switch (path) {
    case '/welcome':
      return <Start />
    case '/system.platform':
      return (
        <>
          <Heading />
          <Card variant="borderless" title="平台治理">
            <Space wrap>
              <Button onClick={() => go('/')}>基础运行页</Button>
              <Button onClick={() => go('/activate')}>首次激活</Button>
              <Button onClick={() => go('/identity.tenants.list')}>租户管理</Button>
              <Button onClick={() => go('/appsec.products')}>产品管理</Button>
            </Space>
          </Card>
        </>
      )
    case '/system.security':
      return <Security />
    case '/system.branding':
      return (
        <>
          <Heading />
          <Card variant="borderless" title="全站外观">
            <p>字体、字号、文字颜色和主题色会同步至五个独立站点。</p>
            <Button type="primary" onClick={openSettings}>
              UI 设置
            </Button>
          </Card>
        </>
      )
    case '/identity.groups.detail':
      return <GroupDetail />
    case '/access.apis':
      return <ApiList />
    case '/access.history':
      return (
        <>
          <Heading />
          <GridList
            rows={s.audits.filter(
              (r) => r.tenant === s.tenant && /角色|授权|管理员|互斥|权限/.test(r.action),
            )}
            columns={[
              { title: '请求号', dataIndex: 'id' },
              { title: '操作人', dataIndex: 'actor' },
              { title: '时间', dataIndex: 'time' },
              { title: '动作', dataIndex: 'action' },
              { title: '摘要', dataIndex: 'detail' },
              { title: '结果', dataIndex: 'result' },
            ]}
          />
        </>
      )
    case '/access.admins':
    case '/access.sod':
      return <Delegation />
    case '/system.requests':
    case '/access.requests.review':
    case '/access.requests.mine':
    case '/access.requests.list':
      return <Workflow access />
    case '/appsec.password':
      return <PasswordRules />
    case '/appsec.mfa':
      return <MfaPolicy />
    case '/appsec.keys':
      return <Keys />
    case '/appsec.products':
    case '/appsec.entries':
    case '/appsec.clients':
    case '/appsec.bindings':
    case '/appsec.themes':
      return <Applications />
    default:
      return <DirectoryConfig />
  }
}
