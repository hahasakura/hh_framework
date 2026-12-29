import { useState } from 'react'
import { Button, Card, Descriptions, Alert, Input, Select, Switch, Steps } from 'antd'
import { useHH, Heading, GridList, Diff, Field } from '../shell/context'
import { siteViews, openPlatformView } from '../shell/views'
import { Catalog, type CatalogSpec } from './Catalog'
import { options, deliver } from '../config/mockData'

const OpenPlatformView = openPlatformView

const specs: Record<string, CatalogSpec> = {
  instances: {
    subject: '网关实例',
    desc: '查看实例分组、当前连接与健康状态',
    fields: ['实例', '集群', '版本', '活动连接', '状态'],
    rows: [
      ['edge-01', '测试集群', 'v1.3.0', '1,284', '健康'],
      ['edge-02', '测试集群', 'v1.3.0', '986', '健康'],
      ['edge-03', '灰度集群', 'v1.4.0', '164', '观察中'],
    ],
    readOnly: true,
  },
  routes: {
    subject: '路由',
    desc: '匹配入口路径与已登记服务，仅对模拟路由表生效',
    fields: ['路径前缀', '上游服务', '超时（毫秒）', '状态'],
    rows: [
      ['/messages', '消息服务', '3000', '启用'],
      ['/workflow', '审批服务', '5000', '启用'],
      ['/jobs', '任务服务', '5000', '停用'],
    ],
    choices: { 上游服务: ['消息服务', '审批服务', '任务服务'] },
  },
  services: {
    subject: '服务',
    desc: '登记上游服务并查看发现方式',
    fields: ['服务', '发现方式', '可用实例', '状态'],
    rows: [
      ['审批服务', '注册中心', '2', '启用'],
      ['消息服务', '注册中心', '3', '启用'],
      ['任务服务', '静态清单', '1', '启用'],
    ],
    choices: { 发现方式: ['注册中心', '静态清单'] },
  },
  balance: {
    subject: '负载策略',
    desc: '按服务配置请求分配方式',
    fields: ['服务', '分配方式', '会话保持', '状态'],
    choices: { 分配方式: ['轮询', '最小连接', '加权轮询'], 会话保持: ['关闭', '开启'] },
    rows: [
      ['审批服务', '轮询', '关闭', '启用'],
      ['消息服务', '最小连接', '开启', '启用'],
    ],
  },
  limits: {
    subject: '限流策略',
    desc: '按服务配置单位时间内的请求上限',
    fields: ['策略', '作用域', '每秒请求数', '突发容量', '状态'],
    rows: [
      ['通知发送', '消息服务', '800', '120', '启用'],
      ['任务提交', '任务服务', '100', '20', '启用'],
    ],
  },
  circuit: {
    subject: '熔断策略',
    desc: '设置触发条件与恢复观察期',
    fields: ['服务', '失败率阈值', '恢复观察期', '状态'],
    rows: [
      ['消息服务', '15%', '30 秒', '启用'],
      ['审批服务', '10%', '60 秒', '启用'],
    ],
  },
  gray: {
    subject: '灰度规则',
    desc: '模拟流量分组，仅预览规则，不触发真实发布',
    fields: ['规则', '服务', '候选版本', '流量比例', '状态'],
    rows: [['消息服务测试组', '消息服务', 'v1.4.0', '10%', '启用']],
    choices: { 流量比例: ['0%', '5%', '10%', '20%', '50%'] },
  },
  access: {
    subject: '访问策略',
    desc: '查看调用方可访问的公开服务范围',
    fields: ['调用方', '服务', '允许动作', '状态'],
    rows: [
      ['接入方 A', '审批服务', '提交申请', '启用'],
      ['接入方 B', '消息服务', '读取通知', '启用'],
    ],
  },
  requests: {
    subject: '请求',
    desc: '按请求号、服务或结果查询合成请求',
    fields: ['请求号', '服务', '方法', '耗时', '结果'],
    rows: [
      ['REQ-001', '审批服务', 'POST', '48 ms', '200'],
      ['REQ-002', '消息服务', 'GET', '32 ms', '200'],
      ['REQ-003', '任务服务', 'POST', '2 ms', '429'],
    ],
    readOnly: true,
  },
  performance: {
    subject: '服务性能',
    desc: '查看各服务的合成延迟样本',
    fields: ['服务', '请求量', 'P50', 'P95', 'P99'],
    rows: [
      ['审批服务', '12,760', '19 ms', '48 ms', '76 ms'],
      ['消息服务', '35,100', '13 ms', '32 ms', '62 ms'],
      ['任务服务', '3,695', '32 ms', '92 ms', '120 ms'],
    ],
    readOnly: true,
  },
  errors: {
    subject: '错误',
    desc: '按原因与关联请求号检查异常样本',
    fields: ['请求号', '服务', '响应码', '原因', '处理建议'],
    rows: [
      ['REQ-003', '任务服务', '429', '超过速率上限', '稍后重试'],
      ['REQ-005', '消息服务', '503', '上游未就绪', '检查可用实例'],
    ],
    readOnly: true,
  },
  certs: {
    subject: '证书引用',
    desc: '仅展示证书引用与覆盖范围',
    fields: ['引用', '覆盖域名', '到期日', '状态'],
    rows: [['gateway-test', 'gateway.example.test', '2027-08-01', '有效']],
    readOnly: true,
  },
  config: {
    subject: '配置项',
    desc: '网关运行参数，仅作用于本站演示',
    fields: ['参数名', '值', '单位', '状态'],
    rows: [
      ['连接超时', '5', '秒', '启用'],
      ['空闲超时', '60', '秒', '启用'],
    ],
  },
  scenes: {
    subject: '消息场景',
    desc: '维护消息场景与默认站内模板',
    fields: ['场景', '事件', '模板', '状态'],
    rows: [
      ['审批待办', '待办到达', 'notice', '启用'],
      ['授权变更', '角色变更', 'notice', '启用'],
    ],
  },
  channels: {
    subject: '渠道',
    desc: '站内信负责持久消息，SSE 提供实时提醒。外部通道未开放。',
    fields: ['渠道名称', '发送方式', '连接范围', '状态'],
    rows: [
      ['站内信', '收件箱', '当前企业', '启用'],
      ['实时推送', 'SSE', '当前会话', '启用'],
      ['邮件', 'SMTP', '外部', '未开放'],
      ['短信', '短信', '外部', '未开放'],
    ],
    readOnly: true,
  },
  mapping: {
    subject: '场景发送配置',
    desc: '关联业务事件、接收对象和通知方式',
    fields: ['场景', '接收对象', '渠道', '状态'],
    rows: [
      ['审批待办', '当前处理人', '站内信 + SSE', '启用'],
      ['授权变更', '受影响成员', '站内信', '启用'],
    ],
    choices: { 渠道: ['站内信', '站内信 + SSE'] },
  },
  strategy: {
    subject: '发送策略',
    desc: '控制重试、去重与补读策略',
    fields: ['策略', '通知类型', '重试上限', '去重窗口', '状态'],
    rows: [
      ['待办提醒', '站内信', '3', '5 分钟', '启用'],
      ['授权通知', '站内信', '2', '1 分钟', '启用'],
    ],
  },
}
function Counters({ entries }: { entries: [string, string | number][] }) {
  return (
    <div className="hh-stats">
      {entries.map(([title, value]) => (
        <Card variant="borderless" key={title}>
          <span className="stat-label">{title}</span>
          <strong>{value}</strong>
        </Card>
      ))}
    </div>
  )
}
export function SitePage() {
  const { s, w, path, user, go, commit, set } = useHH()
  const key = path.split('/').pop()!
  const [sending, show] = useState(false)
  const [to, pick] = useState(user)
  const [body, edit] = useState('')
  const Page = siteViews[path]
  if (Page) return <Page />
  if (path.startsWith('/open/')) return <OpenPlatformView />
  if (path === '/operations/history')
    return (
      <>
        <Heading
          desc="查询执行代次、续租和重试结果"
          extra={<Button onClick={() => go('/operations/jobs')}>返回调度</Button>}
        />
        <GridList
          rows={w.jobs}
          columns={[
            { title: '任务', dataIndex: 'name' },
            { title: '代次', dataIndex: 'gen' },
            { title: '持有者', dataIndex: 'owner' },
            { title: '续租时间', dataIndex: 'time' },
            { title: '重试', dataIndex: 'retry' },
            { title: '结果', dataIndex: 'status' },
          ]}
        />
        <GridList
          rows={s.audits.filter(
            (r) =>
              r.tenant === s.tenant && ['触发', '模拟接管', '查回执', '完成', '取消执行'].includes(r.action),
          )}
          filter={false}
          tools={<b>执行事件</b>}
          columns={[
            { title: '请求号', dataIndex: 'id' },
            { title: '操作', dataIndex: 'action' },
            { title: '时间', dataIndex: 'time' },
            { title: '结果', dataIndex: 'result' },
          ]}
        />
      </>
    )
  if (key === 'audit')
    return (
      <>
        <Heading desc="当前企业的网关配置变更记录" />
        <GridList
          rows={s.audits.filter((r) => r.product === '实时网关' && r.tenant === s.tenant)}
          columns={[
            { title: '时间', dataIndex: 'time' },
            { title: '操作人', dataIndex: 'actor' },
            { title: '操作', dataIndex: 'action' },
            { title: '变更摘要', dataIndex: 'detail' },
            { title: '结果', dataIndex: 'result' },
          ]}
        />
      </>
    )
  if (key === 'preferences')
    return (
      <div className="hh-single">
        <Heading desc="修改当前账号的通知展示方式" />
        <Card variant="borderless">
          <Descriptions
            column={1}
            items={[
              { label: '站内信', children: '始终保留' },
              {
                label: '未读角标',
                children: (
                  <Switch
                    checked={w.preferences[user] !== false}
                    onChange={(v) =>
                      set((_, x) => {
                        x.preferences[user] = v
                      })
                    }
                  />
                ),
              },
              {
                label: '实时提醒',
                children: (
                  <Switch
                    checked={!s.offline}
                    onChange={(v) =>
                      set((d) => {
                        d.cursor = Math.max(0, ...w.inbox.map((m) => m.id))
                        d.offline = !v
                      })
                    }
                  />
                ),
              },
            ]}
          />
          <Button onClick={() => go('/messages/inbox')}>打开站内信</Button>
        </Card>
      </div>
    )
  if (key === 'apps')
    return (
      <>
        <Heading desc="已登记的通知调用方" />
        <GridList
          rows={s.apps.filter((a) => a.enabled)}
          columns={[
            { title: '应用', dataIndex: 'name' },
            { title: '客户端', dataIndex: 'client' },
            { title: '环境', dataIndex: 'env' },
            { title: '类型', render: (_, a) => (a.machine ? '服务身份' : 'Web 入口') },
          ]}
        />
      </>
    )
  if (key === 'records' || key === 'stats')
    return (
      <>
        <Heading
          desc="当前企业的站内投递与已读状态"
          extra={
            <Button
              type="primary"
              onClick={() => {
                edit('')
                show(true)
              }}
            >
              发送测试消息
            </Button>
          }
        />
        <Counters
          entries={[
            ['站内消息', w.inbox.length],
            ['已读', w.inbox.filter((m) => m.read).length],
            ['未读', w.inbox.filter((m) => !m.read).length],
            ['接收成员', new Set(w.inbox.map((m) => m.to)).size],
          ]}
        />
        <GridList
          rows={
            key === 'records'
              ? w.inbox
              : w.people.map((p) => ({
                  to: p.name,
                  title: '收到 ' + w.inbox.filter((m) => m.to === p.name).length + ' 条',
                  time: '已读 ' + w.inbox.filter((m) => m.to === p.name && m.read).length + ' 条',
                }))
          }
          columns={[
            { title: '接收成员', dataIndex: 'to' },
            { title: key === 'stats' ? '投递量' : '消息', dataIndex: 'title' },
            { title: key === 'stats' ? '已读量' : '时间', dataIndex: 'time' },
          ]}
        />
        {sending && (
          <Diff
            title="发送测试消息"
            reason={false}
            blocked={body.trim() ? '' : '请填写消息内容'}
            close={() => show(false)}
            save={() => commit('站内投递', to, (_, x) => deliver(x, to, '测试消息', body))}
          >
            <Field name="接收成员">
              <Select
                value={to}
                onChange={pick}
                options={options(w.people.filter((m) => m.active).map((m) => m.name))}
              />
            </Field>
            <Input.TextArea placeholder="消息内容" value={body} onChange={(e) => edit(e.target.value)} />
          </Diff>
        )}
      </>
    )
  if (key === 'docs')
    return (
      <div className="hh-single">
        <Heading />
        <Card variant="borderless" title="站内通知接入">
          <Steps
            orientation="vertical"
            current={-1}
            items={[
              { title: '确认接入应用', description: '使用已登记的应用标识，并限定当前企业和接收人。' },
              { title: '发布模板', description: '声明全部变量，在场景配置中选择对应模板。' },
              {
                title: '投递与补读',
                description: '以事件标识去重，断线后按游标补读。实时提醒关闭不影响审批。',
              },
            ]}
          />
          <Button onClick={() => go('/messages/templates')}>管理站内模板</Button>
        </Card>
      </div>
    )
  const spec = specs[key]
  if (!spec) return <Alert type="warning" title="此入口不可用" />
  return (
    <>
      {key === 'instances' && (
        <Counters
          entries={[
            ['网关实例', 3],
            ['当前连接', '2,434'],
            ['健康实例', 2],
            ['灰度实例', 1],
          ]}
        />
      )}
      <Catalog
        spec={spec}
        extra={key === 'instances' ? <Button onClick={() => go('/gateway/requests')}>请求监控</Button> : null}
      />
    </>
  )
}
