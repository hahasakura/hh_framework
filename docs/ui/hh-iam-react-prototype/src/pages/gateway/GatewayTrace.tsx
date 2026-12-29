import { useState } from 'react'
import { Alert, Button, Card, Descriptions, Input, Space, Steps } from 'antd'
import { SearchOutlined } from '@ant-design/icons'
import { GridList, Heading, StateTag } from '../../shell/context'
import { type Row } from '../consoleKit'

/* ------------------------------ 消息追踪 ------------------------------ */

const traceSamples: Row[] = [
  { 消息编号: 'MSG-20261228-0001', 主题: 'vehicle/state', 生产者: '接入方 A', 订阅者: '接入方 B', 服务质量: 'QoS 1', 大小: '1.2 KB', 结果: '已送达', 时间: '12-28 14:21:05' },
  { 消息编号: 'MSG-20261228-0002', 主题: 'notice/events', 生产者: '审批平台', 订阅者: '消息中心', 服务质量: 'QoS 1', 大小: '0.8 KB', 结果: '已送达', 时间: '12-28 14:20:48' },
  { 消息编号: 'MSG-20261228-0003', 主题: 'workflow/todo', 生产者: '审批平台', 订阅者: '审批平台', 服务质量: 'QoS 1', 大小: '0.6 KB', 结果: '已送达', 时间: '12-28 14:19:30' },
  { 消息编号: 'MSG-20261228-0008', 主题: 'vehicle/state', 生产者: '接入方 A', 订阅者: '接入方 B', 服务质量: 'QoS 1', 大小: '1.2 KB', 结果: '投递失败', 时间: '12-28 14:10:12' },
]

export function GatewayTrace() {
  const [query, setQuery] = useState('MSG-20261228-0001')
  const [traced, setTraced] = useState<Row | null>(traceSamples[0])
  const [miss, setMiss] = useState(false)
  const search = (id?: string) => {
    const target = (id ?? query).trim()
    if (id) setQuery(id)
    const found = traceSamples.find((r) => r.消息编号 === target)
    setTraced(found || null)
    setMiss(!found)
  }
  return (
    <>
      <Heading desc="按消息编号查看上报、规则匹配、投递与确认的完整轨迹" />
      <Card variant="borderless" style={{ marginBottom: 'var(--gap)' }}>
        <Space wrap style={{ width: '100%' }}>
          <Input
            style={{ maxWidth: 360 }}
            prefix={<SearchOutlined />}
            placeholder="输入消息编号，例如 MSG-20261228-0001"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            onPressEnter={() => search()}
          />
          <Button type="primary" onClick={() => search()}>
            追踪
          </Button>
          <span className="subline">可点击下方最近消息直接追踪</span>
        </Space>
      </Card>
      {miss && (
        <Alert
          type="warning"
          showIcon
          title="未找到该消息轨迹"
          description="请核对消息编号后重试，仅保留最近 24 小时的消息轨迹。"
          style={{ marginBottom: 'var(--gap)' }}
        />
      )}
      {traced && (
        <div className="console-two">
          <Card variant="borderless" title={'投递轨迹 · ' + traced.消息编号} style={{ marginBottom: 'var(--gap)' }}>
            <Steps
              orientation="vertical"
              current={traced.结果 === '已送达' ? 4 : 2}
              items={[
                {
                  title: '上报接收',
                  content: 'gateway-node-1 接收到 ' + traced.生产者 + ' 上报的 ' + traced.主题 + ' 消息（' + traced.大小 + '）。',
                },
                {
                  title: '规则匹配',
                  content: '命中路由 ' + traced.主题 + ' → ' + traced.订阅者 + '，默认 QoS 1。',
                },
                {
                  title: '消息投递',
                  content:
                    traced.结果 === '已送达'
                      ? '投递至订阅者 ' + traced.订阅者 + '，等待客户端确认。'
                      : '投递至订阅者 ' + traced.订阅者 + ' 失败：客户端连接已断开，已进入异常投递队列。',
                  status: traced.结果 === '已送达' ? 'finish' : 'error',
                },
                {
                  title: traced.结果 === '已送达' ? '客户端确认' : '等待重试',
                  content: traced.结果 === '已送达' ? '已收到客户端确认，轨迹闭环。' : '可在「异常投递」中重新投递。',
                },
              ]}
            />
          </Card>
          <Card variant="borderless" title="消息信息" style={{ marginBottom: 'var(--gap)' }}>
            <Descriptions
              column={1}
              items={[
                { label: '消息编号', children: traced.消息编号 },
                { label: '主题', children: traced.主题 },
                { label: '生产者', children: traced.生产者 },
                { label: '订阅者', children: traced.订阅者 },
                { label: '服务质量', children: traced.服务质量 },
                { label: '消息大小', children: traced.大小 },
                { label: '上报时间', children: traced.时间 },
                { label: '投递结果', children: <StateTag value={traced.结果} /> },
              ]}
            />
          </Card>
        </div>
      )}
      <GridList
        rows={traceSamples}
        placeholder="搜索最近消息"
        rowKey={(r) => r.消息编号}
        columns={[
          { title: '消息编号', dataIndex: '消息编号' },
          { title: '主题', dataIndex: '主题' },
          { title: '生产者', dataIndex: '生产者' },
          { title: '订阅者', dataIndex: '订阅者' },
          { title: '时间', dataIndex: '时间' },
          { title: '结果', render: (_, r: Row) => <StateTag value={r.结果} /> },
          {
            title: '操作',
            render: (_, r: Row) => (
              <Button type="link" onClick={() => search(r.消息编号)}>
                追踪
              </Button>
            ),
          },
        ]}
      />
    </>
  )
}
