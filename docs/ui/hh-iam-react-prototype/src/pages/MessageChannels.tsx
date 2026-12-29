import { useMemo, useState, type ReactNode } from 'react'
import { Button, Card, Drawer, Form, Input, Modal, Select, Space, Switch, Table, Tag, Tooltip } from 'antd'
import {
  ApiOutlined,
  AppstoreOutlined,
  BellOutlined,
  GlobalOutlined,
  MailOutlined,
  MobileOutlined,
  PlusOutlined,
  ReloadOutlined,
  SettingOutlined,
  SwapOutlined,
  UnorderedListOutlined,
  WechatOutlined,
} from '@ant-design/icons'
import { Heading, useHH } from '../shell/context'

type ChannelRow = {
  id: string
  name: string
  method: string
  account: string
  connected: '未配置' | '待测试' | '已连接'
  enabled: boolean
  endpoint: string
  desc: string
}

const channelSeed: ChannelRow[] = [
  { id: 'ali-sms', name: '阿里云短信', method: '短信', account: '—', connected: '未配置', enabled: false, endpoint: 'dysmsapi.aliyuncs.com', desc: '通过阿里云短信服务发送验证码与业务通知。' },
  { id: 'http-sms', name: '通用 HTTP 短信', method: '短信', account: '—', connected: '未配置', enabled: false, endpoint: '—', desc: '通过自定义 HTTP 网关对接短信通道。' },
  { id: 'smtp', name: 'SMTP 邮件', method: '邮件', account: '—', connected: '未配置', enabled: false, endpoint: 'smtp.example.com:465', desc: '使用标准 SMTP 协议发送邮件通知。' },
  { id: 'ding-app', name: '钉钉应用工作通知', method: '应用消息', account: '—', connected: '未配置', enabled: false, endpoint: 'oapi.dingtalk.com', desc: '通过钉钉企业内部应用工作通知发送消息。' },
  { id: 'feishu-app', name: '飞书应用消息', method: '应用消息', account: '—', connected: '未配置', enabled: false, endpoint: 'open.feishu.cn', desc: '通过飞书开放平台应用机器人发送消息。' },
  { id: 'wecom-app', name: '企业微信应用消息', method: '应用消息', account: '—', connected: '未配置', enabled: false, endpoint: 'qyapi.weixin.qq.com', desc: '通过企业微信自建应用发送应用消息。' },
  { id: 'ding-bot', name: '钉钉群机器人', method: '群机器人', account: '—', connected: '未配置', enabled: false, endpoint: 'oapi.dingtalk.com/robot', desc: '向钉钉群自定义机器人 Webhook 推送消息。' },
  { id: 'wecom-bot', name: '企业微信群机器人', method: '群机器人', account: '—', connected: '未配置', enabled: false, endpoint: 'qyapi.weixin.qq.com/cgi-bin/webhook', desc: '向企业微信群机器人 Webhook 推送消息。' },
  { id: 'inbox', name: '站内信', method: '站内信', account: '平台站内信', connected: '待测试', enabled: true, endpoint: '内置 /messages/inbox', desc: '平台内置站内信通道，用户可在消息中心查看。' },
  { id: 'realtime', name: '实时推送', method: '实时推送', account: '—', connected: '未配置', enabled: false, endpoint: 'wss://realtime.example.test', desc: '通过实时网关长连接推送消息。' },
  { id: 'webhook', name: '通用 Webhook', method: 'Webhook', account: '—', connected: '未配置', enabled: false, endpoint: 'https://', desc: '通过 HTTP POST 将消息投递到自定义地址。' },
]

function MethodIcon({ method }: { method: string }) {
  if (method === '短信') return <MobileOutlined />
  if (method === '邮件') return <MailOutlined />
  if (method === '站内信') return <BellOutlined />
  if (method === '实时推送') return <SwapOutlined />
  if (method === 'Webhook') return <GlobalOutlined />
  if (method === '群机器人') return <WechatOutlined />
  return <ApiOutlined />
}

export function MessageChannels() {
  const { compact, message: toast } = useHH()
  const [rows, setRows] = useState(channelSeed)
  const [draft, setDraft] = useState({ name: '', method: '全部发送方式', status: '全部状态' })
  const [applied, setApplied] = useState({ name: '', method: '全部发送方式', status: '全部状态' })
  const [view, pickView] = useState<'list' | 'grid'>('list')
  const [editing, edit] = useState<ChannelRow>()
  const [detail, pickDetail] = useState<ChannelRow>()
  const [adding, showAdd] = useState(false)
  const [addDraft, setAddDraft] = useState({ name: '', method: '短信' })
  const [form, setForm] = useState({ account: '', endpoint: '', enabled: false })

  const methods = useMemo(() => ['全部发送方式', ...Array.from(new Set(channelSeed.map((r) => r.method)))], [])
  const filtered = rows.filter((r) => {
    if (applied.name && !(r.name + r.method + r.account).toLowerCase().includes(applied.name.toLowerCase()))
      return false
    if (applied.method !== '全部发送方式' && r.method !== applied.method) return false
    const state = r.connected === '已连接' ? '已连接' : r.connected
    if (applied.status === '已连接' && state !== '已连接') return false
    if (applied.status === '未配置' && state !== '未配置') return false
    if (applied.status === '待测试' && state !== '待测试') return false
    if (applied.status === '已启用' && !r.enabled) return false
    if (applied.status === '已停用' && r.enabled) return false
    return true
  })

  const openConfig = (r: ChannelRow) => {
    edit(r)
    setForm({ account: r.account === '—' ? '' : r.account, endpoint: r.endpoint === '—' ? '' : r.endpoint, enabled: r.enabled })
  }
  const patch = (id: string, next: Partial<ChannelRow>) =>
    setRows((list) => list.map((r) => (r.id === id ? { ...r, ...next } : r)))
  const statusDot = (r: ChannelRow) => (
    <span className={'msg-ch-state ' + (r.connected === '已连接' ? 'ok' : r.connected === '待测试' ? 'testing' : 'unset')}>
      <i />
      {r.connected}
    </span>
  )
  const reset = () => {
    setDraft({ name: '', method: '全部发送方式', status: '全部状态' })
    setApplied({ name: '', method: '全部发送方式', status: '全部状态' })
  }

  return (
    <>
      <Heading
        extra={
          <Button
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => {
              setAddDraft({ name: '', method: '短信' })
              showAdd(true)
            }}
          >
            新增渠道
          </Button>
        }
      />
      <Card variant="borderless" className="msg-ch-filter">
        <label>
          <span>渠道名称</span>
          <Input
            allowClear
            value={draft.name}
            onChange={(e) => setDraft({ ...draft, name: e.target.value })}
            onPressEnter={() => setApplied({ ...draft })}
            placeholder="搜索渠道名称或账号"
          />
        </label>
        <label>
          <span>发送方式</span>
          <Select
            value={draft.method}
            onChange={(method) => setDraft({ ...draft, method })}
            options={methods.map((v) => ({ label: v, value: v }))}
          />
        </label>
        <label>
          <span>配置状态</span>
          <Select
            value={draft.status}
            onChange={(status) => setDraft({ ...draft, status })}
            options={['全部状态', '未配置', '待测试', '已连接', '已启用', '已停用'].map((v) => ({ label: v, value: v }))}
          />
        </label>
        <div className="msg-ch-filter-actions">
          <Button type="primary" onClick={() => setApplied({ ...draft })}>
            查询
          </Button>
          <Button onClick={reset}>重置</Button>
        </div>
      </Card>

      <Card
        variant="borderless"
        className="msg-ch-list"
        title={
          <span className="iam-list-title">
            渠道列表 <Tag color="blue">{filtered.length}</Tag>
          </span>
        }
        extra={
          <Space size={4}>
            <Tooltip title="列表视图">
              <Button
                type={view === 'list' ? 'primary' : 'text'}
                ghost={view === 'list'}
                size="small"
                icon={<UnorderedListOutlined />}
                aria-label="列表视图"
                onClick={() => pickView('list')}
              />
            </Tooltip>
            <Tooltip title="卡片视图">
              <Button
                type={view === 'grid' ? 'primary' : 'text'}
                ghost={view === 'grid'}
                size="small"
                icon={<AppstoreOutlined />}
                aria-label="卡片视图"
                onClick={() => pickView('grid')}
              />
            </Tooltip>
            <Tooltip title="刷新">
              <Button
                type="text"
                size="small"
                icon={<ReloadOutlined />}
                aria-label="刷新渠道列表"
                onClick={() => toast.success('渠道列表已刷新')}
              />
            </Tooltip>
          </Space>
        }
      >
        {view === 'list' ? (
          <Table<ChannelRow>
            className="msg-ch-table"
            rowKey="id"
            size="small"
            pagination={false}
            dataSource={filtered}
            scroll={{ x: 860 }}
            locale={{ emptyText: '没有符合条件的渠道' }}
            columns={[
              {
                title: '渠道名称',
                width: 220,
                render: (_, r) => (
                  <ButtonsName onClick={() => pickDetail(r)}>
                    <span className="msg-ch-icon"><MethodIcon method={r.method} /></span>
                    <span>{r.name}</span>
                  </ButtonsName>
                ),
              },
              {
                title: '发送方式',
                dataIndex: 'method',
                width: 120,
                render: (v) => <Tag className="msg-ch-method">{v}</Tag>,
              },
              { title: '渠道账号', dataIndex: 'account', width: 160 },
              {
                title: '连接状态',
                width: 120,
                render: (_, r) => statusDot(r),
              },
              {
                title: '启用',
                width: 90,
                render: (_, r) =>
                  r.connected === '未配置' ? (
                    <span className="msg-ch-dash">—</span>
                  ) : (
                    <Switch
                      size="small"
                      aria-label={r.name + ' 启用'}
                      checked={r.enabled}
                      onChange={(v) => {
                        patch(r.id, { enabled: v })
                        toast.success(v ? '已启用 ' + r.name : '已停用 ' + r.name)
                      }}
                    />
                  ),
              },
              {
                title: '操作',
                width: 134,
                fixed: 'right',
                render: (_, r) => (
                  <Space size={12}>
                    <Button type="link" className="open-link" onClick={() => pickDetail(r)}>
                      查看
                    </Button>
                    <Button type="link" className="open-link" onClick={() => openConfig(r)}>
                      配置
                    </Button>
                  </Space>
                ),
              },
            ]}
          />
        ) : (
          <div className="msg-ch-grid">
            {filtered.map((r) => (
              <div className="msg-ch-grid-card" key={r.id}>
                <div className="msg-ch-grid-head">
                  <span className="msg-ch-icon"><MethodIcon method={r.method} /></span>
                  <div>
                    <b>{r.name}</b>
                    <small>{r.method} · {r.account}</small>
                  </div>
                  {statusDot(r)}
                </div>
                <p>{r.desc}</p>
                <div className="msg-ch-grid-foot">
                  <span>{r.endpoint}</span>
                  <Space>
                    <Button size="small" onClick={() => pickDetail(r)}>查看</Button>
                    <Button size="small" type="primary" onClick={() => openConfig(r)}>配置</Button>
                  </Space>
                </div>
              </div>
            ))}
            {!filtered.length && <div className="msg-ch-empty">没有符合条件的渠道</div>}
          </div>
        )}
      </Card>

      <Drawer title="渠道详情" size={compact ? '100%' : 480} open={!!detail} onClose={() => pickDetail(undefined)}
        extra={detail && <Button type="primary" size="small" icon={<SettingOutlined />} onClick={() => { pickDetail(undefined); openConfig(detail) }}>配置渠道</Button>}
      >
        {detail && (
          <div className="hh-stack">
            <div className="msg-ch-detail-head">
              <span className="msg-ch-icon big"><MethodIcon method={detail.method} /></span>
              <div>
                <b>{detail.name}</b>
                <small>{detail.method}</small>
              </div>
              {statusDot(detail)}
            </div>
            <dl className="iam-pm-dl">
              <dt>渠道名称</dt><dd>{detail.name}</dd>
              <dt>发送方式</dt><dd>{detail.method}</dd>
              <dt>渠道账号</dt><dd>{detail.account}</dd>
              <dt>连接状态</dt><dd>{detail.connected}</dd>
              <dt>启用状态</dt><dd>{detail.enabled ? '已启用' : '未启用'}</dd>
              <dt>服务地址</dt><dd>{detail.endpoint}</dd>
              <dt>说明</dt><dd>{detail.desc}</dd>
            </dl>
          </div>
        )}
      </Drawer>

      <Modal
        title={'配置渠道 · ' + (editing?.name || '')}
        open={!!editing}
        okText="保存配置"
        cancelText="取消"
        onCancel={() => edit(undefined)}
        onOk={() => {
          if (!editing) return
          const endpoint = form.endpoint.trim() || '—'
          const account = form.account.trim() || '—'
          patch(editing.id, {
            account,
            endpoint,
            enabled: form.enabled,
            connected: account !== '—' && endpoint !== '—' ? '已连接' : '待测试',
          })
          toast.success(editing.name + ' 配置已保存')
          edit(undefined)
        }}
      >
        {editing && (
          <Form layout="vertical" className="console-form">
            <Form.Item label="渠道名称">
              <Input value={editing.name} disabled />
            </Form.Item>
            <Form.Item label="渠道账号">
              <Input value={form.account} onChange={(e) => setForm({ ...form, account: e.target.value })} placeholder="请输入渠道账号 / AccessKey" />
            </Form.Item>
            <Form.Item label="服务地址">
              <Input value={form.endpoint} onChange={(e) => setForm({ ...form, endpoint: e.target.value })} placeholder="https:// 或 smtp.example.com:465" />
            </Form.Item>
            <Form.Item label="启用渠道">
              <Switch checked={form.enabled} onChange={(v) => setForm({ ...form, enabled: v })} />
            </Form.Item>
          </Form>
        )}
      </Modal>

      <Modal
        title="新增渠道"
        open={adding}
        okText="确认新增"
        cancelText="取消"
        okButtonProps={{ disabled: !addDraft.name.trim() }}
        onCancel={() => showAdd(false)}
        onOk={() => {
          const row: ChannelRow = {
            id: 'channel-' + Date.now(),
            name: addDraft.name.trim(),
            method: addDraft.method,
            account: '—',
            connected: '未配置',
            enabled: false,
            endpoint: '—',
            desc: '自定义新增渠道，请完成配置后测试连接。',
          }
          setRows((list) => [...list, row])
          showAdd(false)
          toast.success('渠道已新增，请继续完成配置')
        }}
      >
        <Form layout="vertical" className="console-form">
          <Form.Item label="渠道名称" required>
            <Input value={addDraft.name} onChange={(e) => setAddDraft({ ...addDraft, name: e.target.value })} placeholder="请输入渠道名称" />
          </Form.Item>
          <Form.Item label="发送方式">
            <Select
              value={addDraft.method}
              onChange={(method) => setAddDraft({ ...addDraft, method })}
              options={['短信', '邮件', '应用消息', '群机器人', '站内信', '实时推送', 'Webhook'].map((v) => ({ label: v, value: v }))}
            />
          </Form.Item>
        </Form>
      </Modal>
    </>
  )
}

function ButtonsName({ children, onClick }: { children: ReactNode; onClick: () => void }) {
  return (
    <button type="button" className="msg-ch-name-btn" onClick={onClick}>
      {children}
    </button>
  )
}