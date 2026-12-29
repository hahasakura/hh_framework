import { useState } from 'react'
import { Button, Card, Descriptions, Space, Tag } from 'antd'
import { ReloadOutlined } from '@ant-design/icons'
import { Heading, useHH } from '../../shell/context'
import { now } from '../../config/mockData'
import { StatCards, type Row } from '../consoleKit'
/* ------------------------------ 运行总览 ------------------------------ */

const overviewAlerts: Row[] = [
  { 编号: 'AL-301', 级别: '严重', 内容: '节点 edge-02 心跳超时', 时间: '14:05' },
  { 编号: 'AL-300', 级别: '警告', 内容: '消息服务投递延迟超过 500 ms', 时间: '13:42' },
  { 编号: 'AL-299', 级别: '提示', 内容: 'gateway-node-1 堆内存超过 20%', 时间: '12:18' },
]

export function GatewayOverview() {
  const { go, message } = useHH()
  const [sampled, refresh] = useState('12-28 14:22:30')
  return (
    <>
      <Heading
        desc="实时网关运行态势与关键指标"
        extra={
          <Button
            icon={<ReloadOutlined />}
            onClick={() => {
              refresh(now().slice(5, 19))
              message.success('已刷新运行数据')
            }}
          >
            刷新
          </Button>
        }
      />
      <StatCards
        entries={[
          ['可用节点', '2 / 2'],
          ['在线连接', '4'],
          ['消息速率', '327 条/秒'],
          ['今日异常投递', '2'],
        ]}
      />
      <div className="console-two">
        <Card
          variant="borderless"
          title="运行状态"
          extra={
            <Button type="link" onClick={() => go('/gateway/cluster')}>
              集群与容量
            </Button>
          }
          style={{ marginBottom: 'var(--gap)' }}
        >
          <Descriptions
            column={1}
            items={[
              { label: '集群节点', children: 'gateway-node-1、gateway-node-2（均可用）' },
              { label: '启用路由', children: '3 条' },
              { label: '生效策略', children: '限流 2 条 · 熔断 2 条' },
              { label: '可用连接容量', children: '50,000' },
              { label: '最后采样', children: sampled },
            ]}
          />
        </Card>
        <Card
          variant="borderless"
          title="近期告警"
          extra={
            <Button type="link" onClick={() => go('/gateway/alerts')}>
              全部告警
            </Button>
          }
          style={{ marginBottom: 'var(--gap)' }}
        >
          <div className="hh-stack">
            {overviewAlerts.map((a) => (
              <div key={a.编号} className="console-line">
                <Space wrap>
                  <Tag color={a.级别 === '严重' ? 'error' : a.级别 === '警告' ? 'warning' : 'default'}>
                    {a.级别}
                  </Tag>
                  <span>{a.内容}</span>
                </Space>
                <span className="subline">{a.时间}</span>
              </div>
            ))}
          </div>
        </Card>
      </div>
      <Card variant="borderless" title="快捷入口">
        <Space wrap>
          <Button onClick={() => go('/gateway/connections')}>在线连接</Button>
          <Button onClick={() => go('/gateway/messages')}>消息观测</Button>
          <Button onClick={() => go('/gateway/trace')}>消息追踪</Button>
          <Button onClick={() => go('/gateway/diagnose')}>通信诊断</Button>
        </Space>
      </Card>
    </>
  )
}
