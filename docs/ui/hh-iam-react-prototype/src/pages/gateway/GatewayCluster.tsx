import { useState } from 'react'
import { Button, Descriptions, Drawer, Progress, Select, Space } from 'antd'
import { ReloadOutlined } from '@ant-design/icons'
import { GridList, Heading, StateTag, useHH } from '../../shell/context'
import { now, options } from '../../config/mockData'
import { StatCards, type Row } from '../consoleKit'

/* ------------------------------ 集群与容量 ------------------------------ */

const clusterInitial: Row[] = [
  {
    节点: 'gateway-node-1',
    实例: '5888d45a1642',
    运行状态: '可用',
    连接容量: '2 / 25,000',
    堆内存: '21.8',
    投递积压: '0',
    最后采样: '12-28 14:22:30',
    版本: 'v1.4.0',
  },
  {
    节点: 'gateway-node-2',
    实例: '9ea27c82f950',
    运行状态: '可用',
    连接容量: '2 / 25,000',
    堆内存: '26.3',
    投递积压: '0',
    最后采样: '12-28 14:22:29',
    版本: 'v1.4.0',
  },
]

export function GatewayCluster() {
  const { message, compact } = useHH()
  const [rows, write] = useState<Row[]>(clusterInitial)
  const [status, setStatus] = useState('全部状态')
  const [picked, pick] = useState<Row | null>(null)
  const visible = rows.filter((r) => status === '全部状态' || r.运行状态 === status)
  const refresh = () => {
    const time = now().slice(5, 19)
    write((list) => list.map((r) => ({ ...r, 最后采样: time })))
    message.success('已刷新节点采样')
  }
  return (
    <>
      <Heading
        desc="离线或采样过期的节点显示最后一次采样值，不计入可用容量"
        extra={
          <Button icon={<ReloadOutlined />} onClick={refresh}>
            刷新
          </Button>
        }
      />
      <StatCards
        entries={[
          ['可用节点', '2 / 2'],
          ['可用节点连接', '4'],
          ['可用连接容量', '50,000'],
          ['投递积压', '0'],
        ]}
      />
      <GridList
        rows={visible}
        placeholder="搜索节点名称或实例"
        rowKey={(r) => r.节点}
        tools={
          <Select
            aria-label="运行状态筛选"
            value={status}
            onChange={setStatus}
            options={options(['全部状态', '可用', '离线'])}
          />
        }
        columns={[
          {
            title: '节点 / 启动实例',
            render: (_, r: Row) => (
              <div>
                <b>{r.节点}</b>
                <small className="subline">{r.实例}</small>
              </div>
            ),
          },
          { title: '运行状态', render: (_, r: Row) => <StateTag value={r.运行状态} /> },
          { title: '连接容量', dataIndex: '连接容量' },
          {
            title: '堆内存',
            render: (_, r: Row) => (
              <Space>
                <Progress
                  percent={Number(r.堆内存)}
                  size="small"
                  showInfo={false}
                  style={{ width: 72, margin: 0 }}
                />
                <span>{r.堆内存}%</span>
              </Space>
            ),
          },
          { title: '投递积压', dataIndex: '投递积压' },
          { title: '最后采样', dataIndex: '最后采样' },
          {
            title: '操作',
            render: (_, r: Row) => (
              <Button type="link" onClick={() => pick(r)}>
                节点详情
              </Button>
            ),
          },
        ]}
      />
      <Drawer
        title={'节点详情 · ' + (picked?.节点 || '')}
        open={!!picked}
        size={compact ? '100%' : 520}
        onClose={() => pick(null)}
      >
        {picked && (
          <Descriptions
            column={1}
            items={[
              { label: '节点', children: picked.节点 },
              { label: '启动实例', children: picked.实例 },
              { label: '运行状态', children: <StateTag value={picked.运行状态} /> },
              { label: '连接容量', children: picked.连接容量 },
              { label: '堆内存', children: picked.堆内存 + '%' },
              { label: '投递积压', children: picked.投递积压 },
              { label: '最后采样', children: picked.最后采样 },
              { label: '节点版本', children: picked.版本 },
            ]}
          />
        )}
      </Drawer>
    </>
  )
}
