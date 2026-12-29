import { useState } from 'react'
import { Button, Card, Drawer, Descriptions, Select, Switch, Table, Empty } from 'antd'
import {
  CalendarOutlined,
  ReloadOutlined,
  ArrowUpOutlined,
  TeamOutlined,
  DesktopOutlined,
  AppstoreOutlined,
  SafetyCertificateOutlined,
} from '@ant-design/icons'
import { PageHeader } from '../components/PageHeader'
import { StateTag, useHH } from '../shell/context'

type AuthEvent = {
  key: string
  event: string
  source: string
  actor: string
  ip: string
  time: string
  result: string
}

const initialEvents: AuthEvent[] = [
  { key: '1', event: '令牌签发', source: 'Realtime Gateway 服务身份', actor: '—', ip: '172.22.0.9', time: '2026/12/24 21:24', result: '成功' },
  { key: '2', event: '令牌签发', source: '消息中心服务身份', actor: '—', ip: '172.22.0.1', time: '2026/12/24 21:24', result: '成功' },
  { key: '3', event: '令牌签发', source: '统一能力开放服务', actor: '—', ip: '172.22.0.27', time: '2026/12/24 21:23', result: '成功' },
  { key: '4', event: '用户登录', source: '本机管理员 · 统一身份认证平台', actor: 'admin', ip: '172.22.0.1', time: '2026/12/24 21:20', result: '成功' },
  { key: '5', event: '授权变更', source: '企业工作台管理员', actor: '顾清', ip: '172.22.0.8', time: '2026/12/24 20:56', result: '成功' },
]

const trendPoints = [
  { day: '12/18', value: 720 },
  { day: '12/19', value: 1620 },
  { day: '12/20', value: 1360 },
  { day: '12/21', value: 905 },
  { day: '12/22', value: 860 },
  { day: '12/23', value: 850 },
  { day: '12/24', value: 810 },
]

const rankings = [
  { rank: '01', name: '统一能力开放服务', value: 32 },
  { rank: '02', name: '智慧后勤服务', value: 16 },
  { rank: '03', name: 'CRM 服务身份', value: 15 },
  { rank: '04', name: '消息中心服务身份', value: 7 },
  { rank: '05', name: '企业身份服务', value: 4 },
]

function TrendChart() {
  const width = 760
  const height = 190
  const left = 44
  const right = 16
  const top = 14
  const bottom = 28
  const max = 1800
  const plotW = width - left - right
  const plotH = height - top - bottom
  const x = (i: number) => left + (plotW * i) / (trendPoints.length - 1)
  const y = (v: number) => top + plotH - (plotH * v) / max
  const line = trendPoints.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join(' ')
  const area = `${line} L${x(trendPoints.length - 1)},${top + plotH} L${x(0)},${top + plotH} Z`
  return (
    <svg className="iam-trend-svg" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="认证趋势折线图">
      <defs>
        <linearGradient id="iamTrendFill" x1="0" y1="0" x2="0" y2="1">
          <stop offset="0%" stopColor="var(--brand)" stopOpacity="0.22" />
          <stop offset="100%" stopColor="var(--brand)" stopOpacity="0.02" />
        </linearGradient>
      </defs>
      {[0, 450, 900, 1350, 1800].map((tick) => (
        <g key={tick}>
          <line x1={left} x2={width - right} y1={y(tick)} y2={y(tick)} stroke="var(--line)" strokeDasharray="3 4" />
          <text x={left - 10} y={y(tick) + 4} textAnchor="end" className="iam-chart-tick">
            {tick.toLocaleString()}
          </text>
        </g>
      ))}
      {trendPoints.map((p, i) => (
        <text key={p.day} x={x(i)} y={height - 6} textAnchor="middle" className="iam-chart-tick">
          {p.day}
        </text>
      ))}
      <path d={area} fill="url(#iamTrendFill)" />
      <path d={line} fill="none" stroke="var(--brand)" strokeWidth="2" />
      {trendPoints.map((p, i) => (
        <circle key={p.day} cx={x(i)} cy={y(p.value)} r="3" fill="#fff" stroke="var(--brand)" strokeWidth="1.8" />
      ))}
    </svg>
  )
}

function Donut() {
  const r = 54
  const c = 2 * Math.PI * r
  const success = 0.9973
  return (
    <svg className="iam-donut-svg" viewBox="0 0 140 140" role="img" aria-label="认证成功率 99.73%">
      <circle cx="70" cy="70" r={r} fill="none" stroke="var(--fill)" strokeWidth="14" />
      <circle
        cx="70"
        cy="70"
        r={r}
        fill="none"
        stroke="#14a38b"
        strokeWidth="14"
        strokeDasharray={`${c * success} ${c}`}
        strokeLinecap="round"
        transform="rotate(-90 70 70)"
      />
      <text x="70" y="66" textAnchor="middle" className="iam-donut-label">成功率</text>
      <text x="70" y="84" textAnchor="middle" className="iam-donut-value">99.73%</text>
    </svg>
  )
}

export function IamOverview() {
  const { s, go } = useHH()
  const [range, setRange] = useState('近 7 天')
  const [compare, setCompare] = useState(true)
  const [scope, setScope] = useState('全部认证')
  const [failedOnly, setFailedOnly] = useState(false)
  const [events, setEvents] = useState<AuthEvent[]>(initialEvents)
  const [detail, pick] = useState<AuthEvent>()
  const visible = failedOnly ? events.filter((e) => e.result !== '成功') : events

  const refresh = () => {
    setEvents([...initialEvents])
  }

  const stats = [
    { label: '用户总数', value: '1', foot: '已停用 0', icon: <TeamOutlined />, tone: 'blue' },
    { label: '在线用户', value: '1', foot: '', icon: <DesktopOutlined />, tone: 'green' },
    { label: '接入应用', value: '45', foot: '', icon: <AppstoreOutlined />, tone: 'purple' },
    { label: '角色总数', value: '5', foot: '', icon: <SafetyCertificateOutlined />, tone: 'amber' },
  ]

  return (
    <div className="iam-overview">
      <PageHeader
        title="身份总览"
        extra={
          <>
            <span className="iam-date-label">
              <CalendarOutlined /> 2026/12/18 至 2026/12/24
            </span>
            <Select
              aria-label="统计范围"
              value={range}
              onChange={setRange}
              options={['近 7 天', '近 30 天'].map((v) => ({ label: v, value: v }))}
            />
            <Button icon={<ReloadOutlined />} aria-label="刷新总览" onClick={refresh} />
          </>
        }
      />

      <Card variant="borderless" className="iam-ov-stats">
        {stats.map((st) => (
          <div className="iam-ov-stat" key={st.label}>
            <span className={'iam-ov-icon tone-' + st.tone}>{st.icon}</span>
            <div>
              <span className="iam-ov-stat-label">{st.label}</span>
              <strong>{st.value}</strong>
              {st.foot && <small>{st.foot}</small>}
            </div>
            <ArrowUpOutlined className="iam-ov-stat-arrow" />
          </div>
        ))}
      </Card>

      <div className="iam-ov-row">
        <Card
          variant="borderless"
          className="iam-ov-card"
          title="认证趋势"
          extra={
            <div className="iam-ov-tools">
              <span className="iam-ov-compare">
                对比上周期
                <Switch size="small" checked={compare} onChange={setCompare} />
              </span>
              <Select
                size="small"
                aria-label="认证范围"
                value={scope}
                onChange={setScope}
                options={['全部认证', '密码登录', '令牌签发'].map((v) => ({ label: v, value: v }))}
              />
            </div>
          }
        >
          <div className="iam-trend-total">
            <span>认证总量</span>
            <b>7,096</b>
            <ArrowUpOutlined />
          </div>
          <TrendChart />
          {!compare && <small className="iam-ov-hint">已隐藏上周期对比曲线</small>}
        </Card>

        <Card
          variant="borderless"
          className="iam-ov-card iam-auth-result"
          title="认证结果"
          extra={
            <Button type="link" className="open-link" onClick={() => go('/appsec.audit')}>
              认证记录 <span aria-hidden="true">›</span>
            </Button>
          }
        >
          <Donut />
          <div className="iam-result-legend">
            <div>
              <span><i className="dot ok" />认证成功</span>
              <b>7,077</b>
            </div>
            <div>
              <span><i className="dot bad" />认证失败</span>
              <b>19</b>
            </div>
            <div>
              <span><i className="dot warn" />认证拒绝</span>
              <b>0</b>
            </div>
          </div>
        </Card>
      </div>

      <div className="iam-ov-row iam-ov-bottom">
        <Card
          variant="borderless"
          className="iam-ov-card"
          title="最新审计事件"
          extra={
            <div className="iam-ov-tools">
              <span className="iam-ov-compare">
                只看失败
                <Switch size="small" checked={failedOnly} onChange={setFailedOnly} />
              </span>
              <Button type="link" className="open-link" onClick={() => go('/appsec.audit')}>
                查看全部 <span aria-hidden="true">›</span>
              </Button>
            </div>
          }
        >
          <Table<AuthEvent>
            className="iam-ov-table"
            size="small"
            rowKey="key"
            pagination={false}
            dataSource={visible}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无失败事件" /> }}
            columns={[
              {
                title: '事件 / 应用',
                dataIndex: 'event',
                render: (_, r) => (
                  <div className="iam-event-cell">
                    <b>{r.event}</b>
                    <small>{r.source}</small>
                  </div>
                ),
              },
              {
                title: '操作人 / 来源 IP',
                render: (_, r) => (
                  <div className="iam-event-cell">
                    <span>{r.actor}</span>
                    <small>{r.ip}</small>
                  </div>
                ),
              },
              { title: '发生时间', dataIndex: 'time' },
              {
                title: '结果',
                dataIndex: 'result',
                render: (v) => (
                  <span className="iam-result-tag">
                    <i /> {v}
                  </span>
                ),
              },
              {
                title: '操作',
                render: (_, r) => (
                  <Button type="link" className="open-link" onClick={() => pick(r)}>
                    详情
                  </Button>
                ),
              },
            ]}
          />
        </Card>

        <Card
          variant="borderless"
          className="iam-ov-card iam-rank-card"
          title="应用认证排行"
          extra={
            <Button type="link" className="open-link" onClick={() => go('/open/apps')}>
              全部应用 <span aria-hidden="true">›</span>
            </Button>
          }
        >
          <div className="iam-rank-list">
            {rankings.map((r) => (
              <div className="iam-rank-row" key={r.rank}>
                <span className="iam-rank-no">{r.rank}</span>
                <div className="iam-rank-main">
                  <div>
                    <b>{r.name}</b>
                    <span>{r.value}</span>
                  </div>
                  <div className="iam-rank-bar">
                    <i style={{ width: `${(r.value / rankings[0].value) * 100}%` }} />
                  </div>
                </div>
              </div>
            ))}
          </div>
        </Card>
      </div>

      <Drawer title="审计事件详情" size={460} open={!!detail} onClose={() => pick(undefined)}>
        {detail && (
          <Descriptions
            column={1}
            items={[
              { label: '事件', children: detail.event },
              { label: '来源应用', children: detail.source },
              { label: '操作人', children: detail.actor },
              { label: '来源 IP', children: detail.ip },
              { label: '发生时间', children: detail.time },
              { label: '结果', children: <StateTag value={detail.result} /> },
              { label: '当前身份', children: s.persona },
            ]}
          />
        )}
      </Drawer>
    </div>
  )
}