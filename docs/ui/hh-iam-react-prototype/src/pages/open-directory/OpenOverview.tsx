import { useState } from 'react'
import { Button, Card, Empty, message } from 'antd'
import {
  ApiOutlined,
  AuditOutlined,
  BankOutlined,
  CloudServerOutlined,
  DeploymentUnitOutlined,
  SafetyCertificateOutlined,
  ShopOutlined,
  MailOutlined,
  ReloadOutlined,
  RightOutlined,
  ArrowUpOutlined,
  ThunderboltOutlined,
} from '@ant-design/icons'
import { Heading, useHH } from '../../shell/context'

const providers = [
  { name: '审批中心', code: 'bb-approval-srv', modules: 1, apis: 3, events: 0, status: '已接入', icon: <AuditOutlined />, tone: 'blue', target: '/open/providers' },
  { name: '企业身份服务', code: 'identity', modules: 1, apis: 2, events: 0, status: '已接入', icon: <SafetyCertificateOutlined />, tone: 'indigo', target: '/open/providers' },
  { name: '物联网平台', code: 'bb-iot-device-srv', modules: 6, apis: 8, events: 2, status: '已接入', icon: <DeploymentUnitOutlined />, tone: 'blue', target: '/open/providers' },
  { name: '消息中心', code: 'bb-message-center-srv', modules: 1, apis: 3, events: 0, status: '已接入', icon: <MailOutlined />, tone: 'teal', target: '/open/providers' },
  { name: '实时网关', code: 'bb-realtime-gateway', modules: 1, apis: 1, events: 0, status: '已接入', icon: <ThunderboltOutlined />, tone: 'blue', target: '/open/providers' },
  { name: '通用交易平台', code: 'bb-trade-srv', modules: 8, apis: 13, events: 0, status: '待接入', icon: <ShopOutlined />, tone: 'amber', target: '/open/providers' },
]

const auditGroups = [
  { label: '企业入驻', value: 0, hint: '无' },
  { label: '能力授权', value: 0, hint: '无' },
  { label: '应用上线', value: 0, hint: '无' },
]

const abnormalGroups = [
  { label: '投递异常的订阅', value: 0, hint: '无' },
  { label: '错误率 > 5% 的应用', value: 0, hint: '无' },
  { label: '应用仍在用废弃接口', value: 0, hint: '无' },
]

export function OpenOverview() {
  const { go } = useHH()
  const [mode, pick] = useState<'call' | 'push'>('call')
  const [sampled, setSampled] = useState('2026-12-28 14:22:30')
  return (
    <div className="open-overview">
      <Heading />
      <div className="open-provider-grid">
        {providers.map((p) => (
          <button
            key={p.name}
            type="button"
            className="open-ov-provider"
            onClick={() => go(p.target)}
          >
            <span className={'open-ov-provider-icon tone-' + p.tone}>{p.icon}</span>
            <span className="open-ov-provider-main">
              <b>{p.name}</b>
              <small>
                {p.modules} 个模块 · {p.apis} 个 API · {p.events} 事件
              </small>
            </span>
            <span className="open-ov-provider-side">
              <span className={'open-ov-status ' + (p.status === '已接入' ? 'ok' : 'pending')}>
                <i />
                {p.status}
              </span>
              <RightOutlined />
            </span>
          </button>
        ))}
      </div>

      <div className="open-ov-panels">
        <Card
          variant="borderless"
          className="open-ov-card"
          title="待审批"
          extra={<Button type="link" className="open-link" onClick={() => go('/open/approvals')}>审批中心</Button>}
        >
          <div className="open-ov-metrics">
            {auditGroups.map((m) => (
              <div key={m.label}>
                <span>{m.label}</span>
                <strong>{m.value}</strong>
                <small>{m.hint}</small>
              </div>
            ))}
          </div>
        </Card>
        <Card variant="borderless" className="open-ov-card" title="异常">
          <div className="open-ov-metrics">
            {abnormalGroups.map((m) => (
              <div key={m.label}>
                <span>{m.label}</span>
                <strong>{m.value}</strong>
                <small>{m.hint}</small>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <div className="open-ov-kpis">
        {[
          ['今日生产调用', '0', '失败 0'],
          ['调用成功率', '—', '已完成调用'],
          ['P95 延迟', '—', ''],
          ['今日推送', '0', '已送达 0'],
          ['推送送达率', '—', '死信 0'],
          ['接入规模', '0 家', '0 个应用在生产'],
        ].map(([label, value, foot]) => (
          <Card variant="borderless" className="open-ov-kpi" key={label}>
            <span>{label}</span>
            <strong>{value}</strong>
            <small>{foot || '\u00a0'}</small>
          </Card>
        ))}
      </div>

      <div className="open-ov-bottom">
        <Card
          variant="borderless"
          className="open-ov-chart-card"
          title="近 24 小时调用量"
          extra={
            <span className="open-ov-switch">
              <button type="button" className={mode === 'call' ? 'active' : ''} onClick={() => pick('call')}>调用</button>
              <button type="button" className={mode === 'push' ? 'active' : ''} onClick={() => pick('push')}>推送</button>
            </span>
          }
        >
          <div className="open-ov-legend">
            <span><i className="ok" />成功</span>
            <span><i className="bad" />失败</span>
            <Button type="text" size="small" icon={<ReloadOutlined />} aria-label="刷新图表" onClick={() => { setSampled('2026-12-28 ' + new Date().toLocaleTimeString('zh-CN', { hour12: false })); message.success('已刷新') }} />
          </div>
          <div className="open-ov-chart" role="img" aria-label="近 24 小时调用量：暂无生产调用">
            {[0, 1, 2, 3].map((i) => <span key={i} />)}
          </div>
          <small className="open-ov-sampled">最后采样 {sampled}</small>
        </Card>
        <Card
          variant="borderless"
          className="open-ov-rank-card"
          title="今日调用最多的应用"
          extra={<Button type="link" className="open-link" onClick={() => go('/open/apps')}>全部应用</Button>}
        >
          <Empty
            image={Empty.PRESENTED_IMAGE_SIMPLE}
            description={
              <span className="open-ov-empty">
                <CloudServerOutlined />
                今天还没有生产调用
              </span>
            }
          />
        </Card>
      </div>

      <div className="open-ov-footlinks">
        <Button icon={<BankOutlined />} onClick={() => go('/open/catalog')}>能力目录</Button>
        <Button icon={<ApiOutlined />} onClick={() => go('/open/calls')}>调用日志</Button>
        <Button icon={<ArrowUpOutlined />} onClick={() => go('/open/releases')}>版本发布</Button>
      </div>
    </div>
  )
}