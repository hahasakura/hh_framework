import { useState } from 'react'
import { Button, Card, Input, Select, Steps, Space, Drawer, Tabs, Alert, Timeline, Tag } from 'antd'
import { Add, Heading, GridList, StateTag, Split, Field, Diff, useHH } from '../shell/context'
import { Ticket, Workspace, active, deliver, uid, options, now } from '../config/mockData'
function candidate(w: Workspace, t: Ticket) {
  const step = t.steps[t.step]
  return (
    step &&
    w.people.find(
      (p) =>
        p.active && active(p) && p.name !== t.applicant && (p.name === step || '岗位 · ' + p.post === step),
    )?.name
  )
}
export function Definitions() {
  const { w, commit } = useHH()
  const [index, pick] = useState(0)
  const [mode, open] = useState('')
  const [name, type] = useState('')
  const [steps, change] = useState<string[]>([])
  const current = w.definitions[index]
  const begin = (v: string) => {
    open(v)
    type(v === '新建定义' ? '' : current.name)
    change(v === '新建定义' ? [] : current.steps)
  }
  const disabling = mode === '停用定义'
  const published = mode === '发布新版本'
  const count = w.tickets.filter(
    (t) => t.definition === current.name && t.version === current.version && t.status === '审批中',
  ).length
  return (
    <>
      <Heading
        desc="已发布的节点顺序只读，进行中的实例保留原版本"
        extra={<Add onClick={() => begin('新建定义')}>新建定义</Add>}
      />
      <Split
        label="选择定义"
        side={
          <Card variant="borderless" title="审批定义">
            {w.definitions.map((d, i) => (
              <button
                key={i}
                className={'hh-choice ' + (index === i ? 'selected' : '')}
                onClick={() => pick(i)}
              >
                {d.name}{' '}
                <small>
                  V{d.version} · {d.enabled ? '启用' : d.published ? '停用' : '草稿'}
                </small>
              </button>
            ))}
          </Card>
        }
      >
        <Card
          title={current.name + ' · V' + current.version}
          variant="borderless"
          extra={<Tag>进行中 {count}</Tag>}
        >
          <div className="hh-stack">
            <Steps
              orientation="vertical"
              items={current.steps.map((title) => ({ title, content: '顺序审批' }))}
            />
            <Space wrap>
              <Button onClick={() => begin('保存草稿')}>另存草稿</Button>
              <Button type="primary" onClick={() => begin('发布新版本')}>
                发布新版本
              </Button>
              {current.enabled && (
                <Button danger onClick={() => begin('停用定义')}>
                  停用
                </Button>
              )}
            </Space>
          </div>
        </Card>
      </Split>
      {mode && (
        <Diff
          title={mode}
          close={() => open('')}
          blocked={
            !name.trim() || !steps.length || steps.includes('')
              ? '请填写名称和顺序节点'
              : mode === '新建定义' && w.definitions.some((d) => d.name === name.trim())
                ? '已有同名定义'
                : ''
          }
          save={(why) => {
            const ok = commit(mode, name + ' · ' + why, (_, x) => {
              if (disabling) {
                x.definitions[index].enabled = false
                return
              }
              const version =
                Math.max(0, ...x.definitions.filter((d) => d.name === name).map((d) => d.version)) + 1
              if (published)
                x.definitions
                  .filter((d) => d.name === name)
                  .forEach((d) => {
                    d.enabled = false
                  })
              x.definitions.unshift({ name: name.trim(), version, steps, enabled: published, published })
            })
            if (ok && !disabling) pick(0)
            return ok
          }}
        >
          <Field name="定义名称">
            <Input disabled={mode !== '新建定义'} value={name} onChange={(e) => type(e.target.value)} />
          </Field>
          {steps.map((step, i) => (
            <Space.Compact key={i} block>
              <Select
                disabled={disabling}
                placeholder={'节点 ' + (i + 1)}
                value={step || undefined}
                options={options([...new Set(w.people.flatMap((p) => [p.name, '岗位 · ' + p.post]))])}
                onChange={(v) => change(steps.map((x, j) => (i === j ? v : x)))}
              />
              {!disabling && <Button onClick={() => change(steps.filter((_, j) => i !== j))}>移除</Button>}
            </Space.Compact>
          ))}
          {!disabling && <Button onClick={() => change([...steps, ''])}>添加顺序节点</Button>}
          <Alert title={'已有 ' + count + ' 个实例保持原定义，当前操作仅影响新申请。'} type="info" />
        </Diff>
      )}
    </>
  )
}
export function Workflow({ access = false }: { access?: boolean } = {}) {
  const { s, w, commit, user, compact, path } = useHH()
  const [role, pickRole] = useState('')
  const [period, limit] = useState('30 天')
  const [tab, choose] = useState(
    access
      ? path.endsWith('.review')
        ? 'todo'
        : path.endsWith('.list')
          ? 'all'
          : 'mine'
      : path.endsWith('applied')
        ? 'mine'
        : path.endsWith('history')
          ? 'history'
          : path.endsWith('instances')
            ? 'all'
            : 'todo',
  )
  const [selected, pick] = useState('')
  const [mode, open] = useState('')
  const [subject, type] = useState('')
  const available = w.definitions.filter((d) => d.enabled && d.published)
  const [def, select] = useState(available[0]?.name)
  const definition = available.find((d) => d.name === def)
  const ticket = w.tickets.find((t) => t.id === selected)
  const pending = (t: Ticket) => t.status === '审批中'
  const list = w.tickets.filter((t) => !access || t.definition === '权限申请')
  const todo = list.filter((t) => pending(t) && candidate(w, t) === user)
  const mine = list.filter((t) => t.applicant === user)
  const history = list.filter(
    (t) =>
      t.history.some((h) => h.startsWith(user + ' ')) ||
      t.applicant === user ||
      (s.persona === 'tenant' && pending(t) && !candidate(w, t)),
  )
  const submit = mode === '发起申请'
  const perform = (why: string) =>
    commit(mode, (submit ? (access ? role : subject) : selected) + ' · ' + why, (_, x) => {
      if (submit && (definition || access)) {
        const row: Ticket = {
          id: 'WF-' + uid(),
          definition: access ? '权限申请' : definition!.name,
          version: access ? 1 : definition!.version,
          subject: access ? role + ' · ' + period : subject,
          applicant: user,
          steps: access ? [user === '林晓' ? '苏杭' : '林晓'] : [...definition!.steps],
          step: 0,
          status: '审批中',
          history: [user + ' 提交 · ' + now() + ' · ' + why],
          result: '尚无结论',
        }
        x.tickets.unshift(row)
        const reviewer = candidate(x, row)
        if (reviewer) deliver(x, reviewer, '新的审批待办', row.subject)
      } else {
        const t = x.tickets.find((t) => t.id === selected)
        if (!t || !pending(t) || t.step !== ticket?.step) throw Error('节点已更新，请刷新')
        if (mode === '撤回' ? user !== t.applicant : candidate(x, t) !== user) throw Error('当前没有处理资格')
        t.history.push(user + ' ' + mode + ' · ' + now() + ' · ' + why)
        if (mode === '通过' && t.step < t.steps.length - 1) {
          t.step++
          const reviewer = candidate(x, t)
          if (reviewer) deliver(x, reviewer, '新的审批待办', t.subject)
        } else {
          t.status = '已' + mode
          t.result = mode === '通过' ? '业务结果待核实' : '未执行'
          deliver(x, t.applicant, t.status + ' · ' + t.subject, t.result)
        }
      }
    })
  return (
    <>
      <Heading
        desc="按当前身份处理待办，审批结论与实际业务结果分别记录"
        extra={
          <Add
            onClick={() => {
              type('')
              pick('')
              open('发起申请')
            }}
          >
            发起申请
          </Add>
        }
      />
      <Tabs
        activeKey={tab}
        onChange={choose}
        items={[
          ...(s.persona === 'tenant'
            ? [{ key: 'all', label: (access ? '权限申请列表 (' : '审批实例 (') + list.length + ')' }]
            : []),
          { key: 'todo', label: (access ? '复核工作台 (' : '我的待办 (') + todo.length + ')' },
          { key: 'mine', label: (access ? '我的权限申请 (' : '我的申请 (') + mine.length + ')' },
          { key: 'history', label: '处理记录' },
        ]}
      />
      <GridList
        rows={
          tab === 'all' && s.persona === 'tenant'
            ? list
            : tab === 'todo'
              ? todo
              : tab === 'mine'
                ? mine
                : history
        }
        columns={[
          {
            title: '申请对象',
            render: (_, t) => (
              <>
                <b>{t.subject}</b>
                <small className="subline">
                  {t.id} · V{t.version}
                </small>
              </>
            ),
          },
          { title: '发起人', dataIndex: 'applicant' },
          {
            title: '当前步骤',
            render: (_, t) => (pending(t) ? candidate(w, t) || '无人可办 · 停在原节点' : '已结束'),
          },
          { title: '审批状态', render: (_, t) => <StateTag value={t.status} /> },
          { title: '业务结果', dataIndex: 'result' },
          {
            title: '操作',
            render: (_, t) => (
              <Space wrap>
                <Button type="link" onClick={() => pick(t.id)}>
                  详情
                </Button>
                {pending(t) &&
                  (t.applicant === user ? ['撤回'] : candidate(w, t) === user ? ['通过', '驳回'] : []).map(
                    (a) => (
                      <Button
                        type="link"
                        danger={a === '驳回'}
                        key={a}
                        onClick={() => {
                          pick(t.id)
                          open(a)
                        }}
                      >
                        {a}
                      </Button>
                    ),
                  )}
              </Space>
            ),
          },
        ]}
      />
      <Drawer
        size={compact ? '100%' : 560}
        title={ticket?.subject}
        open={!!ticket && !mode}
        onClose={() => pick('')}
      >
        {ticket && (
          <div className="hh-stack">
            <b>
              {ticket.definition} · V{ticket.version}
            </b>
            <Steps
              orientation="vertical"
              current={ticket.status === '已通过' ? ticket.steps.length : ticket.step}
              items={ticket.steps.map((title) => ({ title }))}
            />
            <Timeline items={ticket.history.map((content) => ({ content }))} />
            <Alert title={ticket.status + ' · ' + ticket.result} type="info" />
          </div>
        )}
      </Drawer>
      {mode && (
        <Diff
          title={mode}
          blocked={
            submit && (access ? !role : !definition || !subject.trim())
              ? access
                ? '请选择申请角色'
                : '请选择有效审批定义并填写申请对象'
              : ''
          }
          close={() => {
            open('')
            pick('')
          }}
          save={(why) => {
            const ok = perform(why)
            if (ok) choose(submit ? 'mine' : 'history')
            return ok
          }}
        >
          {submit && access ? (
            <>
              <Field name="申请角色">
                <Select
                  value={role || undefined}
                  options={w.roles
                    .filter((r) => r.enabled)
                    .map((r) => ({ value: r.name, label: r.name + ' · ' + r.product }))}
                  onChange={pickRole}
                />
              </Field>
              <Field name="申请期限">
                <Select
                  value={period}
                  onChange={limit}
                  options={['30 天', '90 天', '长期'].map((value) => ({ value, label: value }))}
                />
              </Field>
            </>
          ) : submit ? (
            <>
              <Field name="审批定义">
                <Select
                  value={def}
                  onChange={select}
                  options={available.map((d) => ({ label: d.name + ' · V' + d.version, value: d.name }))}
                />
              </Field>
              <Field name="申请对象">
                <Input value={subject} maxLength={60} onChange={(e) => type(e.target.value)} />
              </Field>
              <p>节点 {definition?.steps.join(' → ')}</p>
            </>
          ) : (
            <b>
              {ticket?.subject} · 第 {(ticket?.step || 0) + 1} 步
            </b>
          )}
          <Alert type="info" title="禁止自审。无人可办时保留原节点，最终通过后仍待调用方核验。" />
        </Diff>
      )}
    </>
  )
}
