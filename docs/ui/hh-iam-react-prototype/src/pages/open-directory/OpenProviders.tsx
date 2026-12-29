import { useRef, useState } from 'react'
import { Button, Card, Empty, Input, Radio, Select, Space, Table, Tabs, Tag } from 'antd'
import type { TableProps } from 'antd'
import { PauseOutlined, PlayCircleOutlined, SearchOutlined, SyncOutlined } from '@ant-design/icons'
import { Heading, useHH } from '../../shell/context'
import { now, options } from '../../config/mockData'
import { Capability, ContractDrawer } from './shared'

/* ------------------------------ 能力与监控 · 能力提供方 ------------------------------ */

type ProviderCapability = {
  id: string
  name: string
  code: string
  module: string
  method: string
  path: string
  delivery?: string
  source: string
  status: string
}

type ProviderApp = { id: string; app: string; enterprise: string; status: string }

type ProviderRecord = {
  id: string
  name: string
  service: string
  sourceService: string
  syncVersion: string
  syncTime: string
  serviceApi: number
  pending: number
  publishedApi: number
  publishedEvents: number
  status: string
  apis: ProviderCapability[]
  events: ProviderCapability[]
  apps: ProviderApp[]
}

const initialProviders: ProviderRecord[] = [
  {
    id: 'approval',
    name: '审批中心',
    service: '流程服务',
    sourceService: 'bb-approval-srv',
    syncVersion: 'v1',
    syncTime: '2026/12/20 21:37:05',
    serviceApi: 3,
    pending: 0,
    publishedApi: 3,
    publishedEvents: 0,
    status: '已启用',
    apis: [
      {
        id: 'approval.availability',
        name: '查询可用审批业务',
        code: 'approval.availability',
        module: '申请进度',
        method: 'GET',
        path: '/v1/approval/availability',
        source: '服务契约',
        status: '已发布',
      },
      {
        id: 'approval.progress',
        name: '查询申请审批进度',
        code: 'approval.progress',
        module: '申请进度',
        method: 'GET',
        path: '/v1/approval/requests/{reviewId}/status',
        source: '服务契约',
        status: '已发布',
      },
      {
        id: 'approval.timeline',
        name: '查询申请流转记录',
        code: 'approval.timeline',
        module: '申请进度',
        method: 'GET',
        path: '/v1/approval/requests/{reviewId}/timeline',
        source: '服务契约',
        status: '已发布',
      },
    ],
    events: [],
    apps: [],
  },
  {
    id: 'identity',
    name: '企业身份服务',
    service: '身份服务',
    sourceService: 'identity',
    syncVersion: 'v1',
    syncTime: '2026/12/20 21:37:05',
    serviceApi: 2,
    pending: 0,
    publishedApi: 2,
    publishedEvents: 0,
    status: '已启用',
    apis: [
      {
        id: 'identity.verification',
        name: '查询本人联系方式核验状态',
        code: 'identity.verification',
        module: '企业账号',
        method: 'POST',
        path: '/v1/identity/me/verification',
        source: '服务契约',
        status: '已发布',
      },
      {
        id: 'identity.status',
        name: '查询本人账号状态',
        code: 'identity.status',
        module: '企业账号',
        method: 'POST',
        path: '/v1/identity/me/status',
        source: '服务契约',
        status: '已发布',
      },
    ],
    events: [],
    apps: [],
  },
  {
    id: 'iot',
    name: '物联网平台',
    service: '设备服务',
    sourceService: 'bb-iot-device-srv',
    syncVersion: 'v1',
    syncTime: '2026/12/20 21:37:05',
    serviceApi: 7,
    pending: 7,
    publishedApi: 1,
    publishedEvents: 2,
    status: '已启用',
    apis: [
      {
        id: 'iot.device.status',
        name: '查询设备状态',
        code: 'iot.device.status',
        module: '设备接入',
        method: 'GET',
        path: '/v1/iot/devices/{id}',
        source: '服务契约',
        status: '已发布',
      },
    ],
    events: [
      {
        id: 'iot.vehicle.changed',
        name: '车辆状态变更',
        code: 'iot.vehicle.changed',
        module: '车辆事件',
        method: '',
        path: '',
        delivery: '实时推送',
        source: '服务契约',
        status: '已发布',
      },
      {
        id: 'iot.device.offline',
        name: '设备离线告警',
        code: 'iot.device.offline',
        module: '设备事件',
        method: '',
        path: '',
        delivery: '实时推送',
        source: '服务契约',
        status: '已发布',
      },
    ],
    apps: [{ id: 'iot-app-1', app: '亦庄云控工作台', enterprise: '亦庄车路协同云控平台', status: '启用' }],
  },
  {
    id: 'messages',
    name: '消息中心',
    service: '消息服务',
    sourceService: 'bb-message-center-srv',
    syncVersion: 'v1',
    syncTime: '2026/12/20 21:37:06',
    serviceApi: 3,
    pending: 0,
    publishedApi: 3,
    publishedEvents: 0,
    status: '已启用',
    apis: [
      {
        id: 'message.receipts',
        name: '查询本人告警回执',
        code: 'message.receipts',
        module: '告警通知',
        method: 'POST',
        path: '/v1/message/me/receipts',
        source: '服务契约',
        status: '已发布',
      },
      {
        id: 'message.unread',
        name: '查询本人未读告警数',
        code: 'message.unread',
        module: '告警通知',
        method: 'POST',
        path: '/v1/message/me/unread',
        source: '服务契约',
        status: '已发布',
      },
      {
        id: 'message.policy',
        name: '查询告警通知策略',
        code: 'message.policy',
        module: '告警通知',
        method: 'GET',
        path: '/v1/message/policy',
        source: '服务契约',
        status: '已发布',
      },
    ],
    events: [],
    apps: [],
  },
  {
    id: 'gateway',
    name: '实时网关',
    service: '网关服务',
    sourceService: 'bb-realtime-gateway',
    syncVersion: 'v1',
    syncTime: '2026/12/20 21:37:06',
    serviceApi: 1,
    pending: 0,
    publishedApi: 1,
    publishedEvents: 0,
    status: '已启用',
    apis: [
      {
        id: 'realtime.presence',
        name: '查询本人在线状态',
        code: 'realtime.presence',
        module: '连接状态',
        method: 'POST',
        path: '/v1/realtime/me/presence',
        source: '服务契约',
        status: '已发布',
      },
    ],
    events: [],
    apps: [],
  },
  {
    id: 'trade',
    name: '通用交易平台',
    service: '交易服务',
    sourceService: 'bb-trade-srv',
    syncVersion: 'v1',
    syncTime: '2026/12/20 21:37:06',
    serviceApi: 13,
    pending: 13,
    publishedApi: 0,
    publishedEvents: 0,
    status: '已启用',
    apis: [],
    events: [],
    apps: [],
  },
]

export function OpenProviders() {
  const { go, message } = useHH()
  const [records, setRecords] = useState(initialProviders)
  const [selectedId, setSelectedId] = useState('approval')
  const [query, search] = useState('')
  const [detailTab, pickDetailTab] = useState('api')
  const [moduleFilter, pickModule] = useState('全部模块')
  const [picked, pickContract] = useState<Capability | null>(null)
  const detailRef = useRef<HTMLDivElement>(null)

  const selectProvider = (id: string) => {
    setSelectedId(id)
    pickDetailTab('api')
    pickModule('全部模块')
  }
  const syncProvider = (id?: string) => {
    const stamp = now().replace(/-/g, '/')
    setRecords((prev) =>
      prev.map((r) => (!id || r.id === id ? { ...r, syncTime: stamp, syncVersion: r.syncVersion || 'v1' } : r)),
    )
    const target = id ? records.find((r) => r.id === id) : null
    message.success(target ? target.name + ' 服务契约已同步' : '已同步全部提供方服务契约')
  }
  const selected = records.find((r) => r.id === selectedId) || records[0]
  const toggleOpen = () => {
    setRecords((prev) =>
      prev.map((r) =>
        r.id === selected.id ? { ...r, status: r.status === '已启用' ? '已停用' : '已启用' } : r,
      ),
    )
    message.success(selected.status === '已启用' ? selected.name + ' 已暂停开放' : selected.name + ' 已恢复开放')
  }
  const keyword = query.trim().toLowerCase()
  const filteredRecords = records.filter((r) =>
    !keyword
      ? true
      : [r.name, r.service, r.sourceService].some((v) => v.toLowerCase().includes(keyword)),
  )
  const providerColumns: TableProps<ProviderRecord>['columns'] = [
    {
      title: '',
      width: 44,
      render: (_, r) => (
        <Radio
          checked={selected.id === r.id}
          aria-label={'选择' + r.name}
          onClick={(e) => e.stopPropagation()}
          onChange={() => selectProvider(r.id)}
        />
      ),
    },
    {
      title: '提供方 / 来源服务',
      width: 220,
      render: (_, r) => (
        <div className="open-provider-cell">
          <b>{r.name}</b>
          <span>{r.sourceService}</span>
        </div>
      ),
    },
    {
      title: '契约同步',
      width: 190,
      render: (_, r) => (
        <div className="open-sync-cell">
          <div>
            <span className="open-sync-tag">已同步</span>
            <span className="open-sync-version">{r.syncVersion}</span>
          </div>
          <small>{r.syncTime}</small>
        </div>
      ),
    },
    { title: '服务 API', dataIndex: 'serviceApi', width: 88, align: 'center' },
    {
      title: '待发布',
      width: 80,
      align: 'center',
      render: (_, r) => <span className={r.pending > 0 ? 'open-pending' : ''}>{r.pending}</span>,
    },
    { title: '已发布 API', dataIndex: 'publishedApi', width: 98, align: 'center' },
    { title: '已发布事件', dataIndex: 'publishedEvents', width: 98, align: 'center' },
    {
      title: '开放状态',
      width: 100,
      render: (_, r) => (
        <Tag className={r.status === '已启用' ? 'open-live-tag' : 'open-paused-tag'}>{r.status}</Tag>
      ),
    },
    {
      title: '操作',
      width: 150,
      render: (_, r) => (
        <Space size={16}>
          <Button
            type="link"
            className="open-link"
            onClick={(e) => {
              e.stopPropagation()
              selectProvider(r.id)
              window.requestAnimationFrame(() => {
                detailRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' })
              })
            }}
          >
            查看能力
          </Button>
          <Button
            type="link"
            className="open-link"
            onClick={(e) => {
              e.stopPropagation()
              syncProvider(r.id)
            }}
          >
            同步
          </Button>
        </Space>
      ),
    },
  ]

  const openCapContract = (cap: ProviderCapability) =>
    pickContract({
      id: cap.id,
      code: cap.code,
      name: cap.name,
      version: 'v1',
      method: cap.method,
      path: cap.path,
      delivery: cap.delivery,
      provider: selected.name,
      group: cap.module,
      backend: '已接入',
      approval: '需审批',
      status: cap.status,
      apps: '0',
      updated: '2026-12-19',
      desc: selected.name + '提供的' + cap.name + '能力，调用方申请开通后可按契约接入。',
    })

  const detailModules = ['全部模块', ...new Set(selected.apis.map((a) => a.module))]
  const currentModule = detailModules.includes(moduleFilter) ? moduleFilter : '全部模块'
  const visibleCaps =
    detailTab === 'api'
      ? selected.apis.filter((a) => currentModule === '全部模块' || a.module === currentModule)
      : selected.events.filter((a) => currentModule === '全部模块' || a.module === currentModule)

  const capColumns: TableProps<ProviderCapability>['columns'] = [
    {
      title: '能力名称',
      render: (_, c) => (
        <div className="open-cap-cell">
          <b>{c.name}</b>
          <span>{c.code}</span>
        </div>
      ),
    },
    { title: '所属模块', dataIndex: 'module', width: 140 },
    {
      title: '公开路由',
      render: (_, c) => (
        <span className="open-route">
          <Tag className={'open-method ' + (c.method === 'GET' ? 'get' : 'post')}>{c.method}</Tag>
          <code>{c.path}</code>
        </span>
      ),
    },
    { title: '能力来源', dataIndex: 'source', width: 120 },
    {
      title: '发布状态',
      width: 120,
      render: () => (
        <span className="open-state ok">
          <i />
          已发布
        </span>
      ),
    },
    {
      title: '操作',
      width: 110,
      render: (_, c) => (
        <Button type="link" className="open-link" onClick={() => openCapContract(c)}>
          查看契约
        </Button>
      ),
    },
  ]
  const eventColumns: TableProps<ProviderCapability>['columns'] = [
    {
      title: '事件名称',
      render: (_, c) => (
        <div className="open-cap-cell">
          <b>{c.name}</b>
          <span>{c.code}</span>
        </div>
      ),
    },
    { title: '所属模块', dataIndex: 'module', width: 140 },
    { title: '投递方式', dataIndex: 'delivery', width: 130 },
    { title: '能力来源', dataIndex: 'source', width: 120 },
    {
      title: '发布状态',
      width: 120,
      render: () => (
        <span className="open-state ok">
          <i />
          已发布
        </span>
      ),
    },
    {
      title: '操作',
      width: 110,
      render: (_, c) => (
        <Button type="link" className="open-link" onClick={() => openCapContract(c)}>
          查看契约
        </Button>
      ),
    },
  ]
  const appColumns: TableProps<ProviderApp>['columns'] = [
    { title: '应用名称', dataIndex: 'app' },
    { title: '所属企业', dataIndex: 'enterprise' },
    {
      title: '授权状态',
      width: 120,
      render: (_, a) => <Tag color="success">{a.status}</Tag>,
    },
  ]

  return (
    <>
      <Heading
        extra={
          <div className="open-provider-tools">
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder="搜索服务、提供方或..."
              value={query}
              onChange={(e) => search(e.target.value)}
              className="open-provider-search"
            />
            <Button type="primary" icon={<SyncOutlined />} onClick={() => syncProvider()}>
              同步服务契约
            </Button>
          </div>
        }
      />
      <Card variant="borderless" className="open-provider-card">
        <Table
          rowKey="id"
          size="middle"
          pagination={false}
          dataSource={filteredRecords}
          columns={providerColumns}
          scroll={{ x: 960 }}
          rowClassName={(r) => 'open-provider-row' + (selected.id === r.id ? ' selected' : '')}
          onRow={(r) => ({ onClick: () => selectProvider(r.id) })}
        />
      </Card>
      <div ref={detailRef} className="open-detail-anchor">
        <Card variant="borderless" className="open-provider-detail">
          <div className="open-detail-head">
            <h2>
              <b>{selected.name}</b>
              <span>{selected.service}</span>
            </h2>
            <Space>
              <Button
                icon={selected.status === '已启用' ? <PauseOutlined /> : <PlayCircleOutlined />}
                onClick={toggleOpen}
              >
                {selected.status === '已启用' ? '暂停开放' : '恢复开放'}
              </Button>
              <Button type="link" className="open-link" onClick={() => go('/open/catalog')}>
                能力目录
              </Button>
            </Space>
          </div>
          <Tabs
            activeKey={detailTab}
            onChange={(key) => {
              pickDetailTab(key)
              pickModule('全部模块')
            }}
            items={[
              { key: 'api', label: 'API · ' + selected.apis.length },
              { key: 'event', label: '事件 · ' + selected.events.length },
              { key: 'app', label: '授权应用 · ' + selected.apps.length },
            ]}
          />
          {detailTab === 'app' ? (
            selected.apps.length ? (
              <Table rowKey="id" size="middle" pagination={false} dataSource={selected.apps} columns={appColumns} />
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无授权应用" />
            )
          ) : (
            <>
              <div className="open-detail-filter">
                <Select
                  aria-label="模块筛选"
                  value={currentModule}
                  onChange={pickModule}
                  options={options(detailModules)}
                  style={{ width: 160 }}
                />
              </div>
              {visibleCaps.length ? (
                <Table
                  rowKey="id"
                  size="middle"
                  pagination={false}
                  dataSource={visibleCaps}
                  columns={detailTab === 'api' ? capColumns : eventColumns}
                  scroll={{ x: 860 }}
                />
              ) : (
                <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无已发布能力" />
              )}
            </>
          )}
        </Card>
      </div>
      <ContractDrawer picked={picked} onClose={() => pickContract(null)} />
    </>
  )
}
