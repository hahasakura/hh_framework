import { useEffect, useState } from 'react'
import { Alert, Button, Card, Collapse, Empty, Input, Segmented, Select, Space, Steps, Table, Tag } from 'antd'
import type { TableProps } from 'antd'
import {
  CalendarOutlined,
  CheckCircleOutlined,
  ReloadOutlined,
  SendOutlined,
} from '@ant-design/icons'
import { Field, GridList, Heading, StateTag, useHH } from '../shell/context'
import { deliver, now, options } from '../config/mockData'
import { ConsolePage, type ConsoleSpec, StatCards, type Row } from './consoleKit'

type OpsRow = { id: string; app: string; scene: string; total: number; ok: number; fail: number; last: string }
const opsRows: OpsRow[] = [
  { id: '1', app: '审批平台', scene: '审批待办提醒', total: 1284, ok: 1278, fail: 6, last: '2026-12-24 18:20' },
  { id: '2', app: '审批平台', scene: '审批结果通知', total: 842, ok: 840, fail: 2, last: '2026-12-23 17:05' },
  { id: '3', app: '实时网关', scene: '网关告警通知', total: 396, ok: 394, fail: 2, last: '2026-12-22 16:40' },
  { id: '4', app: '任务中心', scene: '作业执行结果', total: 512, ok: 498, fail: 14, last: '2026-12-21 11:30' },
  { id: '5', app: '消息中心', scene: '系统公告', total: 268, ok: 268, fail: 0, last: '2026-12-20 09:15' },
  { id: '6', app: '开放平台', scene: '能力开通通知', total: 120, ok: 118, fail: 2, last: '2026-12-19 14:10' },
  { id: '7', app: '审批平台', scene: '审批待办提醒', total: 960, ok: 957, fail: 3, last: '2026-12-18 10:25' },
  { id: '8', app: '任务中心', scene: '对账结果通知', total: 88, ok: 70, fail: 18, last: '2026-12-17 22:10' },
]
const opsApps = ['全部授权应用', '审批平台', '实时网关', '任务中心', '消息中心', '开放平台']
const opsStart = '2026-12-18 00:00'
const opsEnd = '2026-12-24 23:59'
const timePattern = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/

export function MessageOperations() {
  const { message } = useHH()
  const [app, chooseApp] = useState('全部授权应用')
  const [start, editStart] = useState(opsStart)
  const [end, editEnd] = useState(opsEnd)
  const [applied, apply] = useState({ app: '全部授权应用', start: opsStart, end: opsEnd })
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    if (!loading) return
    const timer = window.setTimeout(() => setLoading(false), 450)
    return () => window.clearTimeout(timer)
  }, [loading])

  const runQuery = () => {
    const a = start.trim()
    const b = end.trim()
    if (!timePattern.test(a) || !timePattern.test(b)) {
      message.warning('请按 YYYY-MM-DD HH:mm 格式填写受理时间')
      return
    }
    if (a > b) {
      message.warning('受理开始时间不能晚于结束时间')
      return
    }
    apply({ app, start: a, end: b })
    setLoading(true)
  }
  const reset = () => {
    chooseApp('全部授权应用')
    editStart(opsStart)
    editEnd(opsEnd)
    apply({ app: '全部授权应用', start: opsStart, end: opsEnd })
    setLoading(true)
  }
  const filtered = opsRows.filter(
    (r) =>
      (applied.app === '全部授权应用' || r.app === applied.app) &&
      r.last >= applied.start &&
      r.last <= applied.end,
  )
  const total = filtered.reduce((n, r) => n + r.total, 0)
  const ok = filtered.reduce((n, r) => n + r.ok, 0)
  const fail = filtered.reduce((n, r) => n + r.fail, 0)
  const rate = total ? ((ok / total) * 100).toFixed(1) + '%' : '—'
  const columns: TableProps<OpsRow>['columns'] = [
    { title: '来源应用', dataIndex: 'app' },
    { title: '场景', dataIndex: 'scene' },
    { title: '受理总量', dataIndex: 'total', render: (v: number) => v.toLocaleString('zh-CN') },
    { title: '成功送达', dataIndex: 'ok', render: (v: number) => v.toLocaleString('zh-CN') },
    { title: '失败 / 重试', dataIndex: 'fail', render: (v: number) => v.toLocaleString('zh-CN') },
    {
      title: '成功率',
      render: (_, r) => (r.total ? ((r.ok / r.total) * 100).toFixed(1) + '%' : '—'),
    },
    { title: '最近受理时间', dataIndex: 'last' },
  ]

  return (
    <>
      <Heading
        extra={
          <Button
            shape="circle"
            icon={<ReloadOutlined />}
            aria-label="刷新汇总"
            onClick={() => setLoading(true)}
          />
        }
      />
      <Card variant="borderless" className="message-ops-filter-card">
        <div className="message-ops-grid">
          <Field name="来源应用">
            <Select value={app} onChange={chooseApp} options={options(opsApps)} />
          </Field>
          <Field name="受理开始时间">
            <Input
              value={start}
              suffix={<CalendarOutlined />}
              placeholder="YYYY-MM-DD HH:mm"
              onChange={(e) => editStart(e.target.value)}
            />
          </Field>
          <Field name="受理结束时间（北京时间）">
            <Input
              value={end}
              suffix={<CalendarOutlined />}
              placeholder="YYYY-MM-DD HH:mm"
              onChange={(e) => editEnd(e.target.value)}
            />
          </Field>
          <div className="message-ops-actions">
            <Space>
              <Button type="primary" onClick={runQuery}>
                查询
              </Button>
              <Button onClick={reset}>重置</Button>
            </Space>
          </div>
        </div>
      </Card>
      {loading ? (
        <Card variant="borderless">
          <div className="message-ops-loading">正在汇总发送记录...</div>
        </Card>
      ) : (
        <div className="hh-stack">
          <StatCards
            entries={[
              ['受理总量', total.toLocaleString('zh-CN')],
              ['成功送达', ok.toLocaleString('zh-CN')],
              ['失败 / 重试', fail.toLocaleString('zh-CN')],
              ['整体成功率', rate],
            ]}
          />
          {filtered.length ? (
            <Card
              variant="borderless"
              title="发送汇总"
              extra={<span className="subline">{applied.start + ' 至 ' + applied.end}</span>}
            >
              <Table
                size="middle"
                rowKey="id"
                pagination={false}
                dataSource={filtered}
                columns={columns}
                scroll={{ x: 760 }}
              />
            </Card>
          ) : (
            <Card variant="borderless">
              <Empty description="该时间范围内暂无发送记录" />
            </Card>
          )}
        </div>
      )}
    </>
  )
}

const initialTestHistory: Row[] = [
  { 消息编号: 'MSG-1201', 接收成员: '林晓', 标题: '测试消息', 通道: '站内信', 发送时间: '12-28 13:20', 结果: '已投递' },
  { 消息编号: 'MSG-1200', 接收成员: '周宁', 标题: '审批待办提醒', 通道: '站内信 + SSE', 发送时间: '12-28 11:05', 结果: '已投递' },
]
export function MessageTest() {
  const { w, path, commit, user, message } = useHH()
  const people = w.people.filter((p) => p.active).map((p) => p.name)
  const [app, chooseApp] = useState('审批平台')
  const [to, chooseTo] = useState(people.includes(user) ? user : people[0] || '')
  const [title, setTitle] = useState('')
  const [body, editBody] = useState('')
  const [channel, chooseChannel] = useState('站内信')
  const [result, setResult] = useState<{ id: string; to: string; title: string; time: string } | null>(null)
  const history: Row[] = w.configRows[path] || initialTestHistory
  const blocked = !to || !title.trim() || !body.trim()

  const send = () => {
    if (blocked) return
    const id = 'MSG-' + Date.now().toString().slice(-6)
    const time = now().slice(5, 16)
    const row: Row = {
      消息编号: id,
      接收成员: to,
      标题: title.trim(),
      通道: channel,
      发送时间: time,
      结果: '已投递',
    }
    const ok = commit('发送测试消息', app + ' → ' + to + ' · ' + title.trim(), (_, x) => {
      deliver(x, to, title.trim(), body.trim())
      x.configRows[path] = [row, ...(x.configRows[path] || initialTestHistory)]
    })
    if (ok) {
      setResult({ id, to, title: title.trim(), time })
      editBody('')
    }
  }

  return (
    <>
      <Heading
        desc="选择接入应用与接收成员，验证站内信和实时提醒的投递效果"
        extra={
          <Button
            icon={<ReloadOutlined />}
            onClick={() => {
              setTitle('')
              editBody('')
              setResult(null)
              message.info('已清空测试内容')
            }}
          >
            重置
          </Button>
        }
      />
      <Card variant="borderless" title="发送测试消息" style={{ marginBottom: 'var(--gap)' }}>
        <div className="hh-stack">
          <div className="console-form hh-stack">
            <div className="console-grid">
              <Field name="接入应用">
                <Select
                  value={app}
                  onChange={chooseApp}
                  options={options(['审批平台', '实时网关', '任务中心'])}
                />
              </Field>
              <Field name="接收成员">
                <Select value={to} onChange={chooseTo} options={options(people)} />
              </Field>
              <Field name="发送通道">
                <Select
                  value={channel}
                  onChange={chooseChannel}
                  options={options(['站内信', '站内信 + SSE'])}
                />
              </Field>
              <Field name="消息标题">
                <Input
                  maxLength={60}
                  value={title}
                  placeholder="请输入消息标题"
                  onChange={(e) => setTitle(e.target.value)}
                />
              </Field>
            </div>
            <Field name="消息内容">
              <Input.TextArea
                rows={3}
                maxLength={300}
                value={body}
                placeholder="请输入测试消息正文"
                onChange={(e) => editBody(e.target.value)}
              />
            </Field>
            <Space wrap>
              <Button type="primary" icon={<SendOutlined />} disabled={blocked} onClick={send}>
                发送测试
              </Button>
              <span className="subline">发送后消息会写入接收成员的「我的站内信」，本次操作记录在审计事件中。</span>
            </Space>
          </div>
          {result && (
            <Alert
              type="success"
              showIcon
              icon={<CheckCircleOutlined />}
              title={'已投递给 ' + result.to + ' · 消息编号 ' + result.id}
              description={'「' + result.title + '」已于 ' + result.time + ' 投递，可在「我的站内信」查看。'}
            />
          )}
        </div>
      </Card>
      <GridList
        rows={history}
        placeholder="搜索测试记录"
        columns={[
          { title: '消息编号', dataIndex: '消息编号' },
          { title: '接收成员', dataIndex: '接收成员' },
          { title: '标题', dataIndex: '标题' },
          { title: '通道', dataIndex: '通道' },
          { title: '发送时间', dataIndex: '发送时间' },
          { title: '结果', dataIndex: '结果', render: (_, r: Row) => <StateTag value={r.结果} /> },
        ]}
      />
    </>
  )
}

const codesSpec: ConsoleSpec = {
  desc: '查看验证码发送流水，可对失败或过期的记录重新发送',
  fields: ['流水号', '场景', '接收人', '通道', '状态', '发送时间'],
  filterField: '状态',
  initial: [
    { 流水号: 'VC-1024', 场景: '登录验证', 接收人: '林晓', 通道: '站内信', 状态: '已送达', 发送时间: '12-28 14:32' },
    { 流水号: 'VC-1023', 场景: '绑定手机', 接收人: '周宁', 通道: '站内信', 状态: '已过期', 发送时间: '12-28 14:20' },
    { 流水号: 'VC-1022', 场景: '重置密码', 接收人: '沈禾', 通道: '站内信', 状态: '发送失败', 发送时间: '12-28 14:05' },
    { 流水号: 'VC-1021', 场景: '登录验证', 接收人: '苏杭', 通道: '站内信', 状态: '已送达', 发送时间: '12-28 13:58' },
  ],
  stats: (rows) => [
    ['今日发送', rows.length],
    ['已送达', rows.filter((r) => r.状态 === '已送达').length],
    ['已过期', rows.filter((r) => r.状态 === '已过期').length],
    ['发送失败', rows.filter((r) => r.状态 === '发送失败').length],
  ],
  actions: [
    {
      label: '重发',
      when: (r) => r.状态 !== '已送达',
      apply: (r) => {
        r.状态 = '已送达'
        r.发送时间 = now().slice(5, 16)
      },
    },
  ],
  note: '验证码只在当前企业范围内发送与留痕，外部短信通道未开放。',
}
export function MessageCodes() {
  return <ConsolePage spec={codesSpec} />
}

const deadLettersSpec: ConsoleSpec = {
  desc: '投递失败并多次重试后进入死信，可重试补发或标记忽略',
  fields: ['消息编号', '接收人', '标题', '失败原因', '重试次数', '状态', '失败时间'],
  filterField: '状态',
  initial: [
    { 消息编号: 'DL-2031', 接收人: '周宁', 标题: '审批待办提醒', 失败原因: '实时连接已断开', 重试次数: '2', 状态: '待处理', 失败时间: '12-28 13:40' },
    { 消息编号: 'DL-2030', 接收人: '苏杭', 标题: '授权变更通知', 失败原因: '接收人未订阅', 重试次数: '1', 状态: '待处理', 失败时间: '12-28 13:12' },
    { 消息编号: 'DL-2029', 接收人: '沈禾', 标题: '处理结果通知', 失败原因: '模板变量缺失', 重试次数: '3', 状态: '已忽略', 失败时间: '12-28 11:30' },
  ],
  stats: (rows) => [
    ['待处理', rows.filter((r) => r.状态 === '待处理').length],
    ['重试成功', rows.filter((r) => r.状态 === '重试成功').length],
    ['已忽略', rows.filter((r) => r.状态 === '已忽略').length],
    ['死信总数', rows.length],
  ],
  actions: [
    {
      label: '重试',
      when: (r) => r.状态 === '待处理',
      apply: (r, w) => {
        r.状态 = '重试成功'
        r.重试次数 = String(Number(r.重试次数) + 1)
        r.失败时间 = now().slice(5, 16)
        deliver(w, r.接收人, r.标题, '死信重试补发：' + r.标题)
      },
    },
    {
      label: '忽略',
      danger: true,
      when: (r) => r.状态 === '待处理',
      apply: (r) => {
        r.状态 = '已忽略'
      },
    },
  ],
  note: '死信仅保留最近 7 天；重试补发会重新投递到接收人的站内信。',
}
export function MessageDeadLetters() {
  return <ConsolePage spec={deadLettersSpec} />
}

const guideCopy = {
  inbox: {
    title: '站内信接入',
    steps: [
      { title: '登记接入应用', content: '在「接入应用」中确认应用标识与启用状态，仅允许投递到当前企业的成员。' },
      { title: '发布消息模板', content: '在「站内模板」中声明全部变量并发布新版本，未声明变量会被阻止发布。' },
      { title: '配置场景发送', content: '在「场景配置」中绑定业务事件、接收对象与模板。' },
      { title: '验证投递与补读', content: '使用「消息发送测试」验证；断线后按游标补读，实时提醒关闭不影响站内信。' },
    ],
    code: `POST /api/v1/notifications
{
  "app": "approval-service",
  "scene": "approval.todo",
  "receivers": ["林晓"],
  "template": "notice",
  "vars": { "结果": "待复核" }
}`,
    tip: '站内信始终持久保留，事件标识用于去重；投递失败会进入重试队列，超过上限后进入死信。',
  },
  sse: {
    title: '实时提醒（SSE）',
    steps: [
      { title: '建立事件流连接', content: '以当前登录会话建立 SSE 连接，浏览器不持有令牌。' },
      { title: '按游标恢复', content: '断线重连时携带上次游标，服务端只补发游标之后的事件。' },
      { title: '本地展示提醒', content: '收到事件后刷新未读角标；丢弃实时连接不影响站内信与待办。' },
    ],
    code: `GET /api/v1/notifications/stream?cursor=128
Accept: text/event-stream

event: notification
id: 129
data: {"title":"审批待办提醒","time":"2026-12-28 14:20:00"}`,
    tip: '在「通知偏好」中关闭实时提醒后，刷新页面会按游标补读未读消息。',
  },
}
const faqItems = [
  { key: '1', label: '接入应用显示已停用，还能发送消息吗？', children: <p>不能。停用后该应用的测试发送和业务投递都会被拒绝，可在「应用运营」中重新启用。</p> },
  { key: '2', label: '消息发送测试会真的通知到成员吗？', children: <p>会写入当前企业工作区的「我的站内信」，仅用于本地原型演示，不连接真实服务。</p> },
  { key: '3', label: '验证码和死信有什么区别？', children: <p>验证码记录用于登录、绑定手机等一次性验证码；死信是普通通知多次重试仍失败后的兜底队列。</p> },
  { key: '4', label: '如何查看一次发送的完整轨迹？', children: <p>在「发送记录」中查看投递与已读状态，在「死信」中处理失败消息，审计中心可按请求号回查操作。</p> },
]
export function MessageGuide() {
  const [mode, pickMode] = useState<'inbox' | 'sse'>('inbox')
  const [app, chooseApp] = useState('审批平台')
  const [checked, setChecked] = useState<string | null>(null)
  const copy = guideCopy[mode]
  const check = () => {
    setChecked(
      app === '任务中心'
        ? '配置检查未通过：接入应用「任务中心」当前为停用状态，请先在应用运营中启用。'
        : '配置检查通过：接入应用「' + app + '」已登记，站内模板与场景发送配置均就绪。',
    )
  }
  return (
    <>
      <Heading desc="从接入应用到投递补读的完整接入说明，可切换查看站内信与实时提醒" />
      <Card variant="borderless" style={{ marginBottom: 'var(--gap)' }}>
        <div className="hh-stack">
          <Segmented
            block
            value={mode}
            onChange={(v) => pickMode(v as 'inbox' | 'sse')}
            options={[
              { label: '站内信接入', value: 'inbox' },
              { label: '实时提醒（SSE）', value: 'sse' },
            ]}
          />
          <Steps orientation="vertical" current={-1} items={copy.steps} />
          <pre className="console-code">{copy.code}</pre>
          <Alert type="info" showIcon title={copy.tip} />
        </div>
      </Card>
      <Card variant="borderless" title="接入配置自检" style={{ marginBottom: 'var(--gap)' }}>
        <div className="hh-stack">
          <div className="console-grid">
            <Field name="接入应用">
              <Select
                value={app}
                onChange={(v) => {
                  chooseApp(v)
                  setChecked(null)
                }}
                options={options(['审批平台', '实时网关', '任务中心'])}
              />
            </Field>
          </div>
          <Space wrap>
            <Button type="primary" onClick={check}>
              检查配置
            </Button>
            {checked && (
              <Tag color={checked.includes('未通过') ? 'error' : 'success'}>
                {checked.includes('未通过') ? '未通过' : '通过'}
              </Tag>
            )}
          </Space>
          {checked && <Alert type={checked.includes('未通过') ? 'warning' : 'success'} showIcon title={checked} />}
        </div>
      </Card>
      <Card variant="borderless" title="常见问题">
        <Collapse ghost items={faqItems} />
      </Card>
    </>
  )
}

