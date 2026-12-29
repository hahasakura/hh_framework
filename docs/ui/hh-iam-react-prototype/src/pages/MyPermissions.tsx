import { useMemo, useState } from 'react'
import { Button, Card, Empty, Input, Popover, Select, Table, Tabs, Tag, message } from 'antd'
import {
  AppstoreOutlined,
  DownOutlined,
  FileTextOutlined,
  FolderOutlined,
  ReloadOutlined,
  SearchOutlined,
  SwapOutlined,
} from '@ant-design/icons'
import { DesignIcon } from '../components/DesignIcon'
import { Heading } from '../shell/context'

type PermNode = {
  id: string
  name: string
  kind: '菜单' | '页面'
  children?: PermNode[]
}

type PlatformPerm = {
  name: string
  code: string
  menus: number
  functions: number
  apis: number
  unassigned: number
  tree: PermNode[]
}

const canteenTree: PermNode[] = [
  {
    id: 'canteen.menu.overview',
    name: '经营概览',
    kind: '菜单',
    children: [
      { id: 'canteen.page.home', name: '经营概览', kind: '页面' },
      { id: 'canteen.page.analysis', name: '经营分析', kind: '页面' },
    ],
  },
  {
    id: 'canteen.menu.operation',
    name: '运营管理',
    kind: '菜单',
    children: [
      { id: 'canteen.page.stores', name: '食堂与档口', kind: '页面' },
      { id: 'canteen.page.dishes', name: '菜品管理', kind: '页面' },
      { id: 'canteen.page.stock', name: '库存管理', kind: '页面' },
      { id: 'canteen.page.prices', name: '餐次与价格', kind: '页面' },
    ],
  },
  {
    id: 'canteen.menu.trade',
    name: '交易与会员',
    kind: '菜单',
    children: [
      { id: 'canteen.page.orders', name: '订单管理', kind: '页面' },
      { id: 'canteen.page.refund', name: '退款管理', kind: '页面' },
      { id: 'canteen.page.bill', name: '支付与对账', kind: '页面' },
      { id: 'canteen.page.members', name: '会员管理', kind: '页面' },
      { id: 'canteen.page.coupons', name: '优惠与餐补', kind: '页面' },
    ],
  },
]

const platforms: PlatformPerm[] = [
  { name: '未味智慧食堂', code: 'canteen', menus: 5, functions: 60, apis: 39, unassigned: 0, tree: canteenTree },
  {
    name: '统一能力开放管理台',
    code: 'iot_open_admin',
    menus: 14,
    functions: 76,
    apis: 91,
    unassigned: 4,
    tree: [
      { id: 'open.menu.operation', name: '运营', kind: '菜单' },
      { id: 'open.menu.catalog', name: '能力与监控', kind: '菜单' },
      { id: 'open.menu.commerce', name: '商业运营', kind: '菜单' },
      { id: 'open.menu.ecosystem', name: '服务与生态', kind: '菜单' },
    ],
  },
  {
    name: '统一身份认证平台',
    code: 'iam_platform',
    menus: 12,
    functions: 64,
    apis: 96,
    unassigned: 2,
    tree: [
      { id: 'iam.menu.workbench', name: '工作台', kind: '菜单' },
      { id: 'iam.menu.identity', name: '身份管理', kind: '菜单' },
      { id: 'iam.menu.access', name: '访问控制', kind: '菜单' },
      { id: 'iam.menu.appsec', name: '应用与安全', kind: '菜单' },
      { id: 'iam.menu.system', name: '系统设置', kind: '菜单' },
    ],
  },
  {
    name: '审批平台',
    code: 'approval_platform',
    menus: 8,
    functions: 32,
    apis: 34,
    unassigned: 1,
    tree: [
      { id: 'approval.menu.flow', name: '流程设计', kind: '菜单' },
      { id: 'approval.menu.center', name: '审批中心', kind: '菜单' },
      { id: 'approval.menu.instance', name: '实例管理', kind: '菜单' },
    ],
  },
]

const platformList = [
  ...platforms.map((p) => ({ name: p.name, code: p.code })),
  { name: '云枢视频监控平台', code: 'traffic_video' },
  { name: '物联网仿真平台', code: 'simulation_platform' },
  { name: '统一能力开放平台', code: 'iot_open_enterprise' },
  { name: '设备管理平台', code: 'iot_device_platform' },
  { name: 'Agent管理后台', code: 'agent_platform' },
  { name: '实时网关监控平台', code: 'gateway_platform' },
  { name: '消息中心', code: 'message_platform' },
  { name: '任务中心', code: 'task_platform' },
  { name: 'CRM 客户运营平台', code: 'crm_platform' },
  { name: '智慧人力平台', code: 'hr_platform' },
  { name: '业财一体化平台', code: 'finance_platform' },
  { name: 'IoT 接入网关', code: 'iot_gateway_platform' },
  { name: '通用交易平台', code: 'trade_platform' },
  { name: '开放平台门户', code: 'open_web' },
]

const apiSeeds = [
  { key: '1', name: '查询档口列表', method: 'GET', path: '/api/canteen/stores' },
  { key: '2', name: '查询菜品列表', method: 'GET', path: '/api/canteen/dishes' },
  { key: '3', name: '新增菜品', method: 'POST', path: '/api/canteen/dishes' },
  { key: '4', name: '更新菜品', method: 'PUT', path: '/api/canteen/dishes/{id}' },
  { key: '5', name: '查询库存', method: 'GET', path: '/api/canteen/stock' },
  { key: '6', name: '查询订单', method: 'GET', path: '/api/canteen/orders' },
  { key: '7', name: '订单退款', method: 'POST', path: '/api/canteen/refunds' },
  { key: '8', name: '查询会员', method: 'GET', path: '/api/canteen/members' },
]

export function MyPermissions() {
  const [current, setCurrent] = useState<PlatformPerm>(platforms[0])
  const [tab, pickTab] = useState('resources')
  const [platformOpen, showPlatforms] = useState(false)
  const [platformQuery, searchPlatform] = useState('')
  const [keyword, search] = useState('')
  const [applied, setApplied] = useState('')
  const [scope, pickScope] = useState('全部资源')
  const [expanded, setExpanded] = useState<string[]>(canteenTree.map((n) => n.id))
  const filteredPlatforms = platformList.filter(
    (p) => !platformQuery || (p.name + p.code).toLowerCase().includes(platformQuery.trim().toLowerCase()),
  )
  const tree = useMemo(() => {
    const q = applied.trim().toLowerCase()
    const match = (n: PermNode) =>
      !q || n.name.toLowerCase().includes(q) || n.id.toLowerCase().includes(q) || (n.children || []).some(match)
    const visit = (nodes: PermNode[]): PermNode[] =>
      nodes
        .filter(match)
        .map((n) => ({ ...n, children: n.children ? visit(n.children) : undefined }))
    return visit(current.tree)
  }, [current, applied])

  const pickPlatform = (p: { name: string; code: string }) => {
    const found = platforms.find((x) => x.code === p.code)
    const next: PlatformPerm =
      found ||
      {
        name: p.name,
        code: p.code,
        menus: 4,
        functions: 18,
        apis: 12,
        unassigned: 0,
        tree: [
          { id: p.code + '.menu.overview', name: '总览', kind: '菜单' },
          { id: p.code + '.menu.manage', name: '日常管理', kind: '菜单' },
          { id: p.code + '.menu.settings', name: '系统设置', kind: '菜单' },
        ],
      }
    setCurrent(next)
    setExpanded(next.tree.map((n) => n.id))
    setApplied('')
    search('')
    showPlatforms(false)
    message.success('已切换到 ' + next.name)
  }

  const platformPanel = (
    <div className="iam-perm-platform-pop">
      <Input
        allowClear
        prefix={<SearchOutlined />}
        value={platformQuery}
        onChange={(e) => searchPlatform(e.target.value)}
        placeholder="搜索平台名称或编码"
      />
      <div className="iam-perm-platform-list">
        {filteredPlatforms.map((p) => (
          <button
            key={p.code}
            type="button"
            className={current.code === p.code ? 'selected' : ''}
            onClick={() => pickPlatform(p)}
          >
            <span className="iam-perm-platform-badge">
              {p.name.slice(0, 1)}
            </span>
            <span>
              <b>{p.name}</b>
              <small>{p.code}</small>
            </span>
            {current.code === p.code && <DesignIcon name="CheckCircle" />}
          </button>
        ))}
        {!filteredPlatforms.length && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的平台" />}
      </div>
      <div className="iam-perm-platform-foot">共纳管 {platformList.length} 个平台，选择后查看对应资源授权</div>
    </div>
  )

  const toggleGroup = (id: string) =>
    setExpanded((list) => (list.includes(id) ? list.filter((x) => x !== id) : [...list, id]))

  return (
    <div className="iam-permissions">
      <Heading />
      <Card variant="borderless" className="iam-perm-summary">
        <div className="iam-perm-current">
          <span className="iam-perm-current-badge">
            <AppstoreOutlined />
          </span>
          <div>
            <small>当前平台 · 共 {platformList.length} 个纳管平台</small>
            <b>{current.name}</b>
            <span>{current.code}</span>
          </div>
        </div>
        <div className="iam-perm-counts">
          <div><span>已分配菜单</span><b>{current.menus}</b></div>
          <div><span>已分配功能</span><b>{current.functions}</b></div>
          <div><span>已授权接口</span><b>{current.apis}</b></div>
          <div><span>未分配资源</span><b>{current.unassigned}</b></div>
        </div>
        <Popover
          trigger="click"
          placement="bottomRight"
          open={platformOpen}
          onOpenChange={showPlatforms}
          content={platformPanel}
        >
          <Button icon={<SwapOutlined />}>
            切换平台 <DownOutlined />
          </Button>
        </Popover>
      </Card>

      <Card variant="borderless" className="iam-perm-card">
        <Tabs
          activeKey={tab}
          onChange={pickTab}
          items={[
            {
              key: 'resources',
              label: (
                <span>资源授权 <Tag>{current.menus + current.functions - current.unassigned}</Tag></span>
              ),
            },
            {
              key: 'apis',
              label: (
                <span>已授权接口 <Tag>{current.apis}</Tag></span>
              ),
            },
          ]}
        />
        {tab === 'resources' ? (
          <>
            <div className="iam-perm-toolbar">
              <Input
                allowClear
                prefix={<SearchOutlined />}
                value={keyword}
                onChange={(e) => search(e.target.value)}
                onPressEnter={() => setApplied(keyword.trim())}
                placeholder="搜索资源名称、标识或页面路径"
              />
              <Select
                value={scope}
                onChange={pickScope}
                options={['全部资源', '仅菜单', '仅页面'].map((v) => ({ label: v, value: v }))}
              />
              <Button onClick={() => setExpanded(expanded.length ? [] : current.tree.map((n) => n.id))}>
                {expanded.length ? '收起全部' : '展开全部'}
              </Button>
              <Button
                onClick={() => {
                  search('')
                  setApplied('')
                  pickScope('全部资源')
                  setExpanded(current.tree.map((n) => n.id))
                }}
              >
                重置
              </Button>
            </div>
            <div className="iam-perm-tree">
              {tree.length === 0 && <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="没有匹配的资源" />}
              {tree.map((node) => {
                const children = node.children || []
                const open = expanded.includes(node.id) || !!applied
                return (
                  <div className="iam-perm-group" key={node.id}>
                    <button
                      type="button"
                      className={'iam-perm-row root ' + (node.kind === '菜单' ? '' : 'leaf')}
                      onClick={() => node.children && toggleGroup(node.id)}
                    >
                      <span className="iam-perm-row-left">
                        {node.children ? (
                          <span className={'iam-perm-caret ' + (open ? 'open' : '')}>▸</span>
                        ) : (
                          <span className="iam-perm-caret-space" />
                        )}
                        <DesignIcon name="CheckCircle" className="iam-perm-check" />
                        {node.kind === '菜单' ? <FolderOutlined /> : <FileTextOutlined />}
                        <b>{node.name}</b>
                        <code>{node.id}</code>
                      </span>
                      <span className="iam-perm-row-right">
                        <Tag>{node.kind === '菜单' ? '菜单' : '页面'}</Tag>
                        <Tag color="green">已授权</Tag>
                      </span>
                    </button>
                    {node.children && open && scope !== '仅菜单' && (
                      <div className="iam-perm-children">
                        {children.map((c) => (
                          <div className="iam-perm-row leaf" key={c.id}>
                            <span className="iam-perm-row-left">
                              <span className="iam-perm-caret-space" />
                              <DesignIcon name="CheckCircle" className="iam-perm-check" />
                              <FileTextOutlined />
                              <span>{c.name}</span>
                              <code>{c.id}</code>
                            </span>
                            <span className="iam-perm-row-right">
                              <Tag>{c.kind}</Tag>
                              <Tag color="green">已授权</Tag>
                            </span>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )
              })}
            </div>
          </>
        ) : (
          <>
            <div className="iam-perm-toolbar">
              <Input
                allowClear
                prefix={<SearchOutlined />}
                value={keyword}
                onChange={(e) => search(e.target.value)}
                onPressEnter={() => setApplied(keyword.trim())}
                placeholder="搜索接口名称或路径"
              />
              <Button icon={<ReloadOutlined />} onClick={() => setApplied('')}>
                重置
              </Button>
            </div>
            <Table
              className="iam-user-table"
              size="small"
              rowKey="key"
              pagination={false}
              dataSource={apiSeeds.filter(
                (a) => !applied || (a.name + a.path + a.method).toLowerCase().includes(applied.toLowerCase()),
              )}
              columns={[
                { title: '接口名称', dataIndex: 'name' },
                { title: '请求方法', dataIndex: 'method', width: 110, render: (v) => <Tag color={v === 'GET' ? 'blue' : 'green'}>{v}</Tag> },
                { title: '接口路径', dataIndex: 'path', render: (v) => <code>{v}</code> },
                { title: '授权状态', width: 110, render: () => <Tag color="green">已授权</Tag> },
              ]}
            />
          </>
        )}
      </Card>
    </div>
  )
}