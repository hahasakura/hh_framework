import { useState } from 'react'
import { Button, Card, Dropdown, Input, Select, Space, Table, Tabs } from 'antd'
import type { TableProps } from 'antd'
import { SearchOutlined } from '@ant-design/icons'
import { Heading, useHH } from '../../shell/context'
import { options } from '../../config/mockData'
import { Capability, apiRows, eventRows, providerList, statusList, stateClass, ContractDrawer } from './shared'

/* ------------------------------ 能力与监控 · 能力目录 ------------------------------ */

export function OpenCatalog() {
  const { go, message } = useHH()
  const [tab, pickTab] = useState('api')
  const [provider, pickProvider] = useState('全部提供方')
  const [group, pickGroup] = useState('全部分组')
  const [status, pickStatus] = useState('全部')
  const [query, search] = useState('')
  const [picked, pick] = useState<Capability | null>(null)

  const source = tab === 'api' ? apiRows : eventRows
  const groups = ['全部分组', ...new Set(source.map((r) => r.group))]
  const currentGroup = groups.includes(group) ? group : '全部分组'
  const keyword = query.trim().toLowerCase()
  const keywordMatch = (r: Capability) =>
    !keyword || [r.name, r.path, r.code, r.provider, r.group].some((v) => v.toLowerCase().includes(keyword))
  const base = source.filter(
    (r) =>
      (provider === '全部提供方' || r.provider === provider) &&
      (currentGroup === '全部分组' || r.group === currentGroup) &&
      keywordMatch(r),
  )
  const counts = Object.fromEntries(
    statusList.map((st) => [st, st === '全部' ? base.length : base.filter((r) => r.status === st).length]),
  )
  const visible = base.filter((r) => status === '全部' || r.status === status)

  const apiColumns: TableProps<Capability>['columns'] = [
    {
      title: 'API',
      width: 300,
      render: (_, r) => (
        <div className="open-api-cell">
          <div className="open-api-name">
            <b>{r.name}</b>
            <span className="open-version">{r.version}</span>
          </div>
          <small className="open-api-path">{r.method + ' ' + r.path}</small>
        </div>
      ),
    },
    { title: '提供方', dataIndex: 'provider', width: 130 },
    { title: '分组', dataIndex: 'group', width: 110 },
    {
      title: '后端接入',
      width: 100,
      render: (_, r) => (
        <span className="open-backend">
          <i className={r.backend === '已接入' ? 'on' : ''} />
          {r.backend}
        </span>
      ),
    },
    { title: '审批', dataIndex: 'approval', width: 92 },
    {
      title: '状态',
      width: 100,
      render: (_, r) => (
        <span className={'open-state ' + stateClass(r.status)}>
          <i />
          {r.status}
        </span>
      ),
    },
    { title: '开通应用', dataIndex: 'apps', width: 92 },
    { title: '更新', dataIndex: 'updated', width: 112 },
    {
      title: '操作',
      width: 138,
      render: (_, r) => (
        <Space size={10}>
          <Button type="link" className="open-link" onClick={() => pick(r)}>
            查看契约
          </Button>
          <Dropdown
            trigger={['click']}
            menu={{
              items: [
                { key: 'copy', label: '复制接口路径' },
                { key: 'calls', label: '查看调用日志' },
                { key: 'approval', label: '前往审批中心' },
              ],
              onClick: ({ key }) => {
                if (key === 'copy') {
                  message.success('已复制接口路径')
                } else if (key === 'calls') {
                  go('/open/calls')
                } else {
                  go('/open/approvals')
                }
              },
            }}
          >
            <Button type="link" className="open-link">
              更多
            </Button>
          </Dropdown>
        </Space>
      ),
    },
  ]
  const eventColumns: TableProps<Capability>['columns'] = [
    {
      title: '事件能力',
      width: 280,
      render: (_, r) => (
        <div className="open-api-cell">
          <div className="open-api-name">
            <b>{r.name}</b>
            <span className="open-version">{r.version}</span>
          </div>
          <small className="open-api-path">{r.code}</small>
        </div>
      ),
    },
    { title: '提供方', dataIndex: 'provider', width: 130 },
    { title: '分组', dataIndex: 'group', width: 110 },
    { title: '投递方式', dataIndex: 'delivery', width: 100 },
    {
      title: '后端接入',
      width: 100,
      render: (_, r) => (
        <span className="open-backend">
          <i className={r.backend === '已接入' ? 'on' : ''} />
          {r.backend}
        </span>
      ),
    },
    { title: '审批', dataIndex: 'approval', width: 92 },
    {
      title: '状态',
      width: 100,
      render: (_, r) => (
        <span className={'open-state ' + stateClass(r.status)}>
          <i />
          {r.status}
        </span>
      ),
    },
    { title: '开通应用', dataIndex: 'apps', width: 92 },
    { title: '更新', dataIndex: 'updated', width: 112 },
    {
      title: '操作',
      width: 110,
      render: (_, r) => (
        <Button type="link" className="open-link" onClick={() => pick(r)}>
          查看契约
        </Button>
      ),
    },
  ]

  return (
    <>
      <Heading
        extra={
          <Button onClick={() => go('/open/providers')}>
            查看来源服务
          </Button>
        }
      />
      <Card variant="borderless" className="open-pill-card">
        <div className="open-pill-row" aria-label="提供方筛选">
          {providerList.map((p) => (
            <button
              key={p}
              type="button"
              className={'open-pill' + (provider === p ? ' active' : '')}
              onClick={() => {
                pickProvider(p)
                pickGroup('全部分组')
              }}
            >
              {p}
            </button>
          ))}
        </div>
      </Card>
      <Tabs
        className="open-catalog-tabs"
        activeKey={tab}
        onChange={(key) => {
          pickTab(key)
          pickGroup('全部分组')
          pickStatus('全部')
          search('')
        }}
        items={[
          { key: 'api', label: 'API' },
          { key: 'event', label: '事件能力' },
        ]}
      />
      <Card variant="borderless" className="open-catalog-filter">
        <div className="open-filter-row">
          <div className="open-status-pills">
            {statusList.map((st) => (
              <button
                key={st}
                type="button"
                className={'open-status-pill' + (status === st ? ' active' : '')}
                onClick={() => pickStatus(st)}
              >
                {st === '全部' ? st : st + ' ' + counts[st]}
              </button>
            ))}
          </div>
          <Select
            aria-label="分组筛选"
            className="open-group-select"
            value={currentGroup}
            onChange={pickGroup}
            options={options(groups)}
          />
          <Input
            allowClear
            prefix={<SearchOutlined />}
            placeholder="名称或路径"
            value={query}
            onChange={(e) => search(e.target.value)}
            className="open-catalog-search"
          />
        </div>
      </Card>
      <Card variant="borderless" className="open-table-card">
        <Table
          rowKey="id"
          size="middle"
          pagination={false}
          dataSource={visible}
          columns={tab === 'api' ? apiColumns : eventColumns}
          scroll={{ x: 1120 }}
        />
      </Card>
      <ContractDrawer picked={picked} onClose={() => pick(null)} />
    </>
  )
}
