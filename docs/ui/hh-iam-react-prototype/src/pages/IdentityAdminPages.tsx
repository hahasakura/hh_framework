import { useState } from 'react'
import { Avatar, Button, Card, Descriptions, Drawer, Empty, Input, Space, Table, Tag } from 'antd'
import {
  CheckCircleOutlined,
  ExportOutlined,
  ReloadOutlined,
  SearchOutlined,
  UserOutlined,
} from '@ant-design/icons'
import { PageHeader } from '../components/PageHeader'
import { Heading, StateTag, useHH } from '../shell/context'

type UserRow = {
  id: string
  name: string
  account: string
  avatar: string
  contact: string
  status: '已启用' | '已停用' | '离职归档'
  client: string
  dept: string
  role: string
  lastLogin: string
  created: string
}

const userSeed: UserRow[] = [
  {
    id: 'admin',
    name: '本机管理员',
    account: 'admin',
    avatar: '本',
    contact: '未设置',
    status: '已启用',
    client: '本机管理员',
    dept: '总部',
    role: '超级管理员',
    lastLogin: '2026/12/24 21:37',
    created: '2026/12/18 12:00',
  },
]

const userTabs = ['全部在职', '已启用', '已停用', '离职归档'] as const

export function UserManagement() {
  const { compact, message: toast } = useHH()
  const [tab, pickTab] = useState<string>('全部在职')
  const [query, search] = useState('')
  const [applied, setApplied] = useState('')
  const [selected, pick] = useState<UserRow>()
  const [rows, setRows] = useState(userSeed)
  const count = (status: string) =>
    rows.filter((r) => status === '全部在职' || status === '离职归档' ? (status === '离职归档' ? r.status === '离职归档' : r.status !== '离职归档') : r.status === status).length
  const filtered = rows.filter((r) => {
    if (tab === '全部在职' && r.status === '离职归档') return false
    if (tab === '离职归档' && r.status !== '离职归档') return false
    if (tab !== '全部在职' && tab !== '离职归档' && r.status !== tab) return false
    if (applied && !(r.name + r.account + r.contact).toLowerCase().includes(applied.toLowerCase())) return false
    return true
  })
  return (
    <>
      <PageHeader
        title={
          <span className="iam-list-title">
            用户管理 <Tag color="blue">{rows.length} 人</Tag>
          </span>
        }
      />
      <Card variant="borderless" className="iam-user-card">
        <div className="iam-user-tabs">
          {userTabs.map((t) => (
            <button key={t} type="button" className={tab === t ? 'active' : ''} onClick={() => pickTab(t)}>
              {t}
              <span>{count(t)}</span>
            </button>
          ))}
        </div>
        <div className="iam-user-search">
          <Input
            allowClear
            prefix={<SearchOutlined />}
            value={query}
            onChange={(e) => search(e.target.value)}
            onPressEnter={() => setApplied(query.trim())}
            placeholder="搜索用户名称、账号或联系方式"
          />
          <Button type="primary" onClick={() => setApplied(query.trim())}>
            查询
          </Button>
          <Button
            onClick={() => {
              search('')
              setApplied('')
            }}
          >
            重置
          </Button>
        </div>
        {filtered.length ? (
          <Table<UserRow>
            className="iam-user-table"
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={filtered}
            scroll={{ x: 760 }}
            columns={[
              {
                title: '用户信息',
                width: 260,
                render: (_, r) => (
                  <div className="iam-user-cell">
                    <Avatar size={32} className="iam-user-avatar">{r.avatar}</Avatar>
                    <div>
                      <b>{r.name}</b>
                      <small>@{r.account}</small>
                    </div>
                  </div>
                ),
              },
              { title: '联系方式', dataIndex: 'contact', width: 150 },
              {
                title: '状态',
                width: 100,
                render: (_, r) => <StateTag value={r.status} />,
              },
              { title: '所属部门', dataIndex: 'dept', width: 120 },
              { title: '角色', dataIndex: 'role', width: 130 },
              { title: '最近登录', dataIndex: 'lastLogin', width: 150 },
              {
                title: '操作',
                width: 110,
                render: (_, r) => (
                  <Button type="link" className="open-link" onClick={() => pick(r)}>
                    查看
                  </Button>
                ),
              },
            ]}
          />
        ) : (
          <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无符合条件的用户" />
        )}
        <div className="iam-user-foot">共 {filtered.length} 条</div>
      </Card>
      <Drawer title="用户详情" size={compact ? '100%' : 460} open={!!selected} onClose={() => pick(undefined)}>
        {selected && (
          <div className="hh-stack">
            <div className="iam-user-cell">
              <Avatar size={42} className="iam-user-avatar">{selected.avatar}</Avatar>
              <div>
                <b>{selected.name}</b>
                <small>@{selected.account}</small>
              </div>
            </div>
            <Descriptions
              column={1}
              items={[
                { label: '登录账号', children: selected.account },
                { label: '联系方式', children: selected.contact },
                { label: '账号状态', children: <StateTag value={selected.status} /> },
                { label: '所属部门', children: selected.dept },
                { label: '角色', children: selected.role },
                { label: '最近登录', children: selected.lastLogin },
                { label: '创建时间', children: selected.created },
              ]}
            />
            <Space wrap>
              <Button
                onClick={() => {
                  const next = selected.status === '已启用' ? '已停用' : '已启用'
                  setRows((list) => list.map((r) => (r.id === selected.id ? { ...r, status: next } : r)))
                  pick({ ...selected, status: next })
                  toast.success('已' + (next === '已启用' ? '启用' : '停用') + '用户')
                }}
              >
                {selected.status === '已启用' ? '停用账号' : '启用账号'}
              </Button>
              <Button icon={<ExportOutlined />} onClick={() => toast.success('用户资料已导出')}>
                导出资料
              </Button>
            </Space>
          </div>
        )}
      </Drawer>
    </>
  )
}

type OnlineRow = {
  id: string
  name: string
  account: string
  avatar: string
  online: boolean
  ip: string
  loginAt: string
  expireAt: string
  clients: string[]
}

const onlineSeed: OnlineRow[] = [
  {
    id: 'admin',
    name: '本机管理员',
    account: 'admin',
    avatar: '本',
    online: true,
    ip: '172.22.0.1',
    loginAt: '2026/12/24 21:37',
    expireAt: '2026/12/24 22:07',
    clients: ['有限空间监管工作台', '统一身份认证平台', '审批平台', '能力开放管理台'],
  },
]

export function OnlineUsers() {
  const { compact, message: toast } = useHH()
  const [rows, setRows] = useState(onlineSeed)
  const [keyword, search] = useState('')
  const [applied, setApplied] = useState('')
  const [selected, pick] = useState<OnlineRow>()
  const [updated, setUpdated] = useState('2026/12/24 21:37')
  const [auto, setAuto] = useState(true)
  const filtered = rows.filter(
    (r) =>
      !applied ||
      (r.name + r.account + r.ip + r.clients.join('')).toLowerCase().includes(applied.toLowerCase()),
  )
  const onlineCount = rows.filter((r) => r.online).length
  return (
    <>
      <Heading extra={<small className="iam-online-updated">更新于 {updated}</small>} />
      <Card variant="borderless" className="iam-online-filter">
        <label>
          <span>关键词</span>
          <Input
            allowClear
            prefix={<SearchOutlined />}
            value={keyword}
            onChange={(e) => search(e.target.value)}
            onPressEnter={() => setApplied(keyword.trim())}
            placeholder="搜索姓名、账号、客户端或 IP"
          />
        </label>
        <div className="iam-online-actions">
          <Button type="primary" onClick={() => setApplied(keyword.trim())}>
            查询
          </Button>
          <Button
            onClick={() => {
              search('')
              setApplied('')
            }}
          >
            重置
          </Button>
        </div>
        <div className="iam-online-auto">
          <span>每 30 秒自动刷新</span>
          <Button
            type="text"
            size="small"
            icon={<ReloadOutlined />}
            aria-label="刷新在线用户"
            onClick={() => {
              setUpdated(new Date().toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' }).slice(0, 16))
              toast.success('在线用户已刷新')
            }}
          />
          <Button
            type="text"
            size="small"
            onClick={() => {
              setAuto((v) => !v)
              toast.info(auto ? '已暂停自动刷新' : '已开启每 30 秒自动刷新')
            }}
          >
            {auto ? '暂停自动刷新' : '开启自动刷新'}
          </Button>
        </div>
      </Card>
      <Card
        variant="borderless"
        className="iam-online-card"
        title={
          <span className="iam-list-title">
            在线用户列表 <Tag color="blue">{onlineCount}</Tag>
          </span>
        }
        extra={
          <Button
            type="text"
            icon={<ReloadOutlined />}
            aria-label="刷新列表"
            onClick={() => toast.success('已刷新在线列表')}
          />
        }
      >
        <Table<OnlineRow>
          className="iam-user-table"
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={filtered}
          scroll={{ x: 900 }}
          locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无在线用户" /> }}
          columns={[
            {
              title: '用户',
              width: 220,
              render: (_, r) => (
                <div className="iam-user-cell">
                  <Avatar size={30} className="iam-user-avatar">{r.avatar}</Avatar>
                  <div>
                    <b>{r.name}</b>
                    <small>@{r.account}</small>
                  </div>
                </div>
              ),
            },
            {
              title: '登录状态',
              width: 100,
              render: (_, r) => (
                <span className={'iam-online-status ' + (r.online ? 'on' : 'off')}>
                  <i />
                  {r.online ? '在线' : '已下线'}
                </span>
              ),
            },
            { title: '最近登录 IP', dataIndex: 'ip', width: 140 },
            { title: '最近登录时间', dataIndex: 'loginAt', width: 156 },
            { title: '最近到期', dataIndex: 'expireAt', width: 156 },
            {
              title: '客户端',
              width: 230,
              render: (_, r) => (
                <span className="iam-client-cell">
                  {r.clients[0]}
                  {r.clients.length > 1 && <small> +{r.clients.length - 1}</small>}
                </span>
              ),
            },
            {
              title: '操作',
              width: 150,
              fixed: 'right',
              render: (_, r) => (
                <Space size={12}>
                  <Button type="link" className="open-link" onClick={() => pick(r)}>
                    详情
                  </Button>
                  <Button
                    type="link"
                    className="open-link"
                    danger
                    disabled={!r.online}
                    onClick={() => {
                      setRows((list) => list.map((x) => (x.id === r.id ? { ...x, online: false } : x)))
                      toast.success('已强制下线 ' + r.name)
                    }}
                  >
                    强制下线
                  </Button>
                </Space>
              ),
            },
          ]}
        />
        <div className="iam-user-foot">共 {filtered.length} 条</div>
      </Card>
      <Drawer title="在线会话详情" size={compact ? '100%' : 460} open={!!selected} onClose={() => pick(undefined)}>
        {selected && (
          <div className="hh-stack">
            <Descriptions
              column={1}
              items={[
                { label: '用户', children: selected.name + ' @' + selected.account },
                { label: '登录状态', children: selected.online ? '在线' : '已下线' },
                { label: '最近登录 IP', children: selected.ip },
                { label: '最近登录时间', children: selected.loginAt },
                { label: '最近到期', children: selected.expireAt },
                {
                  label: '客户端',
                  children: (
                    <div className="iam-client-list">
                      {selected.clients.map((c) => (
                        <Tag key={c} icon={<CheckCircleOutlined />}>{c}</Tag>
                      ))}
                    </div>
                  ),
                },
              ]}
            />
            <Button
              danger
              disabled={!selected.online}
              icon={<UserOutlined />}
              onClick={() => {
                setRows((list) => list.map((x) => (x.id === selected.id ? { ...x, online: false } : x)))
                pick({ ...selected, online: false })
                toast.success('已强制下线 ' + selected.name)
              }}
            >
              强制下线
            </Button>
          </div>
        )}
      </Drawer>
    </>
  )
}