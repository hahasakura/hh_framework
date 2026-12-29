import { useState } from 'react'
import { Button, Card, Steps, Drawer, Input, Space, Alert, Empty, Tag } from 'antd'
import { RightOutlined, SearchOutlined, FileDoneOutlined, MailOutlined, SendOutlined, ArrowRightOutlined } from '@ant-design/icons'
import { Heading, StateTag, Diff, Field, useHH } from '../../shell/context'
import { Ticket, active, deliver, now, uid } from '../../config/mockData'
import { candidate, ccSeeds, AppTemplate, appCatalog } from './shared'

export function ApprovalCenter() {
  const { w, user, commit, go, compact } = useHH()
  const [keyword, search] = useState('')
  const [picked, pickTemplate] = useState<AppTemplate | null>(null)
  const [subject, typeSubject] = useState('')
  const [detailId, setDetailId] = useState('')

  const todo = w.tickets.filter((t) => t.status === '审批中' && candidate(w, t) === user)
  const minePending = w.tickets.filter((t) => t.applicant === user && t.status === '审批中')
  const ccRows = w.configRows['/workflow/cc'] || ccSeeds
  const ccUnread = ccRows.filter((r) => r.状态 === '未读').length
  const current = w.tickets.find((t) => t.id === detailId)
  const templates = appCatalog.filter((t) =>
    [t.name, t.category, t.desc].some((v) => v.toLowerCase().includes(keyword.trim().toLowerCase())),
  )
  const steps = w.people
    .filter((p) => p.active && active(p) && p.name !== user && ['林晓', '苏杭'].includes(p.name))
    .map((p) => p.name)
  const approvers = steps.length ? steps : w.people.filter((p) => p.active && p.name !== user).slice(0, 1).map((p) => p.name)

  const cards = [
    {
      label: '待我处理',
      value: todo.length,
      to: '/workflow/todo',
      icon: <FileDoneOutlined />,
      style: { background: 'var(--highlight)', color: 'var(--brand)' },
    },
    {
      label: '抄送我的',
      value: ccUnread,
      to: '/workflow/cc',
      icon: <MailOutlined />,
      style: {
        background: 'color-mix(in srgb, var(--success) 10%, transparent)',
        color: 'var(--success)',
      },
    },
    {
      label: '我发起 · 审批中',
      value: minePending.length,
      to: '/workflow/applied',
      icon: <SendOutlined />,
      style: { background: 'color-mix(in srgb, #d97706 12%, transparent)', color: '#d97706' },
    },
  ]

  const submit = () => {
    if (!picked || !subject.trim() || !approvers.length) return false
    const row: Ticket = {
      id: 'WF-' + uid(),
      definition: picked.name,
      version: 1,
      subject: subject.trim(),
      applicant: user,
      steps: approvers,
      step: 0,
      status: '审批中',
      history: [user + ' 提交申请 · ' + now()],
      result: '尚无结论',
    }
    const ok = commit('发起申请', picked.name + ' · ' + subject.trim(), (_, x) => {
      x.tickets.unshift(row)
      const reviewer = candidate(x, row)
      if (reviewer) deliver(x, reviewer, '新的审批待办', row.subject)
    })
    if (ok) {
      pickTemplate(null)
      typeSubject('')
      window.setTimeout(() => go('/workflow/applied'), 60)
    }
    return ok
  }

  return (
    <>
      <Heading />
      <div className="approval-stats">
        {cards.map((c) => (
          <button key={c.label} type="button" className="approval-stat" onClick={() => go(c.to)}>
            <span className="approval-stat-icon" style={c.style}>
              {c.icon}
            </span>
            <span className="approval-stat-copy">
              <span>{c.label}</span>
              <b>{c.value}</b>
            </span>
            <RightOutlined className="approval-stat-arrow" />
          </button>
        ))}
      </div>
      <div className="approval-grid">
        <Card
          variant="borderless"
          title="发起申请"
          extra={
            <Input
              allowClear
              className="approval-search"
              prefix={<SearchOutlined />}
              placeholder="搜索名称、分类或说明"
              value={keyword}
              onChange={(e) => search(e.target.value)}
            />
          }
        >
          {templates.length ? (
            <div className="approval-apps">
              {templates.map((t) => (
                <button
                  key={t.name}
                  type="button"
                  className="approval-app"
                  onClick={() => {
                    pickTemplate(t)
                    typeSubject('')
                  }}
                >
                  <div>
                    <b>{t.name}</b>
                    <Tag>{t.category}</Tag>
                  </div>
                  <span>{t.desc}</span>
                  <ArrowRightOutlined />
                </button>
              ))}
            </div>
          ) : (
            <Empty description="没有匹配的申请" />
          )}
        </Card>
        <Card
          variant="borderless"
          title="待办速览"
          extra={
            <Button type="link" onClick={() => go('/workflow/todo')}>
              查看全部
            </Button>
          }
        >
          {todo.length ? (
            <div className="approval-todos">
              {todo.slice(0, 5).map((t) => (
                <button key={t.id} type="button" className="approval-todo" onClick={() => setDetailId(t.id)}>
                  <b>{t.subject}</b>
                  <small>
                    {t.definition} · {t.applicant} 发起
                  </small>
                </button>
              ))}
            </div>
          ) : (
            <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无待办" />
          )}
        </Card>
      </div>
      <Drawer
        size={compact ? '100%' : 520}
        title={current?.subject}
        open={!!current}
        onClose={() => setDetailId('')}
      >
        {current && (
          <div className="hh-stack">
            <b>
              {current.definition} · V{current.version}
            </b>
            <Space wrap>
              <StateTag value={current.status} />
              <span>发起人：{current.applicant}</span>
            </Space>
            <Steps
              orientation="vertical"
              current={current.status === '已通过' ? current.steps.length : current.step}
              items={current.steps.map((title) => ({ title }))}
            />
            <Alert type="info" showIcon title={current.status + ' · ' + current.result} />
            <Button
              type="primary"
              onClick={() => {
                setDetailId('')
                go('/workflow/todo')
              }}
            >
              去我的待办处理
            </Button>
          </div>
        )}
      </Drawer>
      {picked && (
        <Diff
          title={'发起' + picked.name}
          reason={false}
          close={() => pickTemplate(null)}
          blocked={!subject.trim() ? '请填写申请说明' : ''}
          save={submit}
        >
          <Field name="申请说明">
            <Input
              value={subject}
              maxLength={60}
              placeholder={'例如：' + picked.desc}
              onChange={(e) => typeSubject(e.target.value)}
            />
          </Field>
          <Alert type="info" showIcon title={'审批路径：' + approvers.join(' → ')} />
        </Diff>
      )}
    </>
  )
}
