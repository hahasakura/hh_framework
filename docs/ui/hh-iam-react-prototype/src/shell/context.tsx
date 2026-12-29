import React, { createContext, useContext, useEffect, useRef, useState } from 'react'
import { App, Button, Modal, Input, Alert, Card, Empty, Tag, Drawer, Grid, Table } from 'antd'
import type { TableProps } from 'antd'
import { SearchOutlined, PlusOutlined } from '@ant-design/icons'
import { State, Workspace, Persona, A, B, users, now, uid } from '../config/mockData'
import { aliases, pages, allowed, siteOf, entryPath } from '../config/navigation'
import { PageHeader } from '../components/PageHeader'

import { switchDocument } from './transfer'
import type { SwitchStage } from './AppSwitchLoading'

type Change = (next: State, w: Workspace) => void
function readRoute() {
  try {
    const raw = decodeURIComponent(location.hash.replace(/^#\/?/, '').split('?')[0])
    return raw ? (raw === 'overview' ? '/' : aliases[raw] || '/' + raw) : entryPath()
  } catch {
    return '/missing'
  }
}
export function useShell(start: State) {
  const [s, render] = useState(start)
  const current = useRef(s)
  const [path, route] = useState(readRoute)
  const [visit, increment] = useState(0)
  const [transition, setTransition] = useState<SwitchStage | null>(null)
  const timers = useRef<number[]>([])
  const dirty = useRef(new Set<symbol>())
  const { message, modal } = App.useApp()
  const user = users[s.persona]
  const w = s.spaces[s.tenant]
  const compact = !Grid.useBreakpoint().md
  const set = (fn: Change) => {
    const draft = structuredClone(current.current)
    fn(draft, draft.spaces[draft.tenant])
    current.current = draft
    render(draft)
  }
  const commit = (action: string, detail: string, fn: Change, product = s.product) => {
    const id = 'HH-' + uid()
    const event = {
      id,
      actor: user,
      tenant: s.persona === 'platform' ? '平台' : s.tenant,
      product,
      action,
      detail,
      time: now(),
      result: '成功',
    }
    try {
      if (
        current.current.persona !== s.persona ||
        current.current.tenant !== s.tenant ||
        !pages.some((p) => p.path === path && allowed(current.current, p))
      )
        throw Error('身份或入口已变化，请重新进入。')
      set((d, x) => {
        fn(d, x)
        d.audits.unshift(event)
      })
      message.success(action + ' · ' + id)
      return true
    } catch (err) {
      const detail = err instanceof Error ? err.message : '请重新读取'
      set((d) => d.audits.unshift({ ...event, detail, result: '拒绝' }))
      message.error(detail)
      return false
    }
  }
  const guard = (fn: () => void) => {
    if (!dirty.current.size) {
      fn()
      return
    }
    modal.confirm({
      title: '存在未保存的更改',
      content: '离开将丢弃当前草稿。',
      okText: '放弃并继续',
      cancelText: '继续编辑',
      onOk: () => {
        dirty.current.clear()
        fn()
      },
    })
  }
  const clearTransition = () => {
    timers.current.forEach((id) => window.clearTimeout(id))
    timers.current = []
  }
  const completeNavigation = (dest: string, replace: boolean) => {
    if (siteOf(dest) !== siteOf(path) && process.env.NODE_ENV === 'production') {
      switchDocument(siteOf(dest), dest, current.current, replace).catch(() =>
        message.error('当前浏览器未允许在站点间传递演示数据，请使用 Chrome 或 Edge。'),
      )
      return
    }
    history[replace ? 'replaceState' : 'pushState'](null, '', dest === '/' ? '#/overview' : '#' + dest)
    route(dest)
    increment((n) => n + 1)
    window.scrollTo(0, 0)
  }
  const go = (dest: string, fn?: Change, replace = false) => {
    if (dest === path && !fn) return
    guard(() => {
      if (fn) set(fn)
      completeNavigation(dest, replace)
    })
  }
  // 保留最新的 go 引用，供只依赖 path 的 hashchange 监听调用
  const goRef = useRef(go)
  goRef.current = go
  const switchApp = (dest: string, fn?: Change, replace = false) => {
    guard(() => {
      if (fn) set(fn)
      clearTransition()
      setTransition('redirect')
      timers.current = [
        window.setTimeout(() => setTransition('callback'), 600),
        window.setTimeout(() => setTransition('permission'), 1150),
        window.setTimeout(() => {
          clearTransition()
          setTransition(null)
          completeNavigation(dest, replace)
        }, 1950),
      ]
    })
  }
  useEffect(() => () => clearTransition(), [])
  useEffect(() => {
    const navigate = () => {
      const dest = readRoute()
      if (dest === path) return
      history.replaceState(null, '', path === '/' ? '#/overview' : '#' + path)
      goRef.current(dest, undefined, true)
    }
    const leave = (e: BeforeUnloadEvent) => {
      if (dirty.current.size) {
        e.preventDefault()
        e.returnValue = true
      }
    }
    window.addEventListener('hashchange', navigate)
    window.addEventListener('beforeunload', leave)
    return () => {
      window.removeEventListener('hashchange', navigate)
      window.removeEventListener('beforeunload', leave)
    }
  }, [path])
  return {
    s,
    w,
    path,
    visit,
    user,
    go,
    switchApp,
    transition,
    guard,
    dirty,
    set,
    commit,
    compact,
    message,
    modal,
  }
}
export const Context = createContext<ReturnType<typeof useShell> | null>(null)
export const useHH = () => useContext(Context)!
export function useDraft(changed: boolean) {
  const { dirty } = useHH()
  useEffect(() => {
    const id = Symbol()
    const dirtySet = dirty.current
    if (changed) dirtySet.add(id)
    return () => {
      dirtySet.delete(id)
    }
  }, [changed, dirty])
}
export function Heading({ desc, extra }: { desc?: React.ReactNode; extra?: React.ReactNode }) {
  const { path } = useHH()
  return <PageHeader title={pages.find((p) => p.path === path)?.label} desc={desc} extra={extra} />
}
export function Diff({
  title,
  blocked,
  children,
  close,
  save,
  reason = true,
}: {
  title: string
  blocked?: string
  children: React.ReactNode
  close: () => void
  save: (reason: string) => boolean | void
  reason?: boolean
}) {
  useDraft(true)
  const [text, input] = useState('')
  const done = useRef(false)
  return (
    <Modal
      open
      title={title}
      onCancel={close}
      okText="确认提交"
      okButtonProps={{ disabled: !!blocked || (reason && !text.trim()) }}
      onOk={() => {
        if (done.current || blocked || (reason && !text.trim())) return
        done.current = true
        if (save(text.trim()) !== false) close()
        else done.current = false
      }}
    >
      <div className="hh-stack">
        {children}
        {blocked && <Alert type="error" showIcon title={blocked} />}
        {reason && (
          <label>
            变更原因（必填）
            <Input.TextArea
              value={text}
              onChange={(e) => input(e.target.value)}
              maxLength={120}
              rows={2}
              placeholder="填写原因以便审计"
            />
          </label>
        )}
      </div>
    </Modal>
  )
}
export function StateTag({ value }: { value: string }) {
  return (
    <Tag
      color={
        /失败|拒绝|阻断|驳回|失效|漂移|回滚/.test(value)
          ? 'error'
          : /待|暂停|未知|灰度|部分|审批中/.test(value)
            ? 'warning'
            : /成功|已激活|启用|通过|可用|已完成|已发布|就绪|一致/.test(value)
              ? 'success'
              : 'default'
      }
    >
      {value}
    </Tag>
  )
}
export function GridList<T extends object>({
  rows,
  columns,
  tools,
  filter = true,
  placeholder = '搜索当前列表',
  rowKey,
}: {
  rows: T[]
  columns: NonNullable<TableProps<T>['columns']>
  tools?: React.ReactNode
  filter?: boolean
  placeholder?: string
  rowKey?: (r: T) => string
}) {
  const [q, search] = useState('')
  const [currentPage, paginate] = useState(1)
  const { compact } = useHH()
  const filtered = rows.filter(
    (x) => !q || JSON.stringify(Object.values(x)).toLowerCase().includes(q.trim().toLowerCase()),
  )
  const key = (r: T) => (rowKey ? rowKey(r) : String(rows.indexOf(r)))
  return (
    <Card variant="borderless" className="hh-list">
      {(filter || tools) && (
        <div className="hh-toolbar">
          {filter && (
            <Input
              prefix={<SearchOutlined />}
              allowClear
              aria-label={placeholder}
              value={q}
              onChange={(e) => {
                search(e.target.value)
                paginate(1)
              }}
              placeholder={placeholder}
            />
          )}
          {tools}
          <Tag>共 {filtered.length} 条</Tag>
        </div>
      )}
      {compact ? (
        filtered.length ? (
          filtered.map((r, i) => (
            <section className="hh-record" key={key(r)}>
              {columns.map((col, j) => {
                const v = 'dataIndex' in col ? r[col.dataIndex as keyof T] : undefined
                return (
                  <div key={j}>
                    <small>{col.title as React.ReactNode}</small>
                    <div>{('render' in col && col.render ? col.render(v, r, i) : v) as React.ReactNode}</div>
                  </div>
                )
              })}
            </section>
          ))
        ) : (
          <Empty description={q ? '没有匹配的记录' : '暂无记录'} />
        )
      ) : (
        <Table<T>
          key={q}
          size="small"
          rowKey={key}
          dataSource={filtered}
          columns={columns}
          pagination={{
            size: 'small',
            current: Math.min(currentPage, Math.max(1, Math.ceil(filtered.length / 8))),
            onChange: paginate,
            pageSize: 8,
            hideOnSinglePage: true,
          }}
          scroll={{ x: 'max-content' }}
          locale={{ emptyText: q ? '没有匹配的记录' : '暂无记录' }}
        />
      )}
    </Card>
  )
}
export function Split({
  side,
  children,
  label = '选择对象',
}: {
  side: React.ReactNode
  children: React.ReactNode
  label?: string
}) {
  const [open, toggle] = useState(false)
  const small = !Grid.useBreakpoint().xl
  return (
    <div className={'hh-split' + (small ? ' small' : '')}>
      {small ? (
        <>
          <Button onClick={() => toggle(true)}>{label}</Button>
          <Drawer title={label} open={open} placement="left" onClose={() => toggle(false)}>
            <div
              onClick={(e) => {
                if ((e.target as Element).closest('.hh-choice,.role-row,.ant-tree-node-content-wrapper'))
                  toggle(false)
              }}
            >
              {side}
            </div>
          </Drawer>
        </>
      ) : (
        side
      )}
      <div>{children}</div>
    </div>
  )
}
export function Add({ onClick, children }: { onClick: () => void; children: React.ReactNode }) {
  return (
    <Button type="primary" icon={<PlusOutlined />} onClick={onClick}>
      {children}
    </Button>
  )
}
export function Field({ name, children }: { name: string; children: React.ReactNode }) {
  return (
    <div className="filter-field">
      <label>{name}</label>
      {children}
    </div>
  )
}

export function home(id: Persona) {
  return id === 'platform'
    ? '/manage/tenants'
    : id === 'release'
      ? '/versions'
      : id === 'tenant'
        ? '/manage/roles'
        : '/me/permissions'
}
export function useIdentities() {
  const { go } = useHH()
  return (id: Persona, dest = home(id)) =>
    go(dest, (d) => {
      d.persona = id
      d.logged = true
      if (
        !['platform', 'release'].includes(id) &&
        !d.tenants.some(
          (t) =>
            t.name === d.tenant &&
            t.status === '已激活' &&
            d.spaces[t.name].people.some((m) => m.name === users[id] && m.active),
        )
      )
        d.tenant =
          d.tenants.find(
            (t) =>
              t.status === '已激活' && d.spaces[t.name].people.some((m) => m.name === users[id] && m.active),
          )?.name || '企业甲'
      d.pool = id === 'other' ? 'Q' : 'P'
      d.product = id === 'other' ? B : A
      d.offline = false
    })
}
