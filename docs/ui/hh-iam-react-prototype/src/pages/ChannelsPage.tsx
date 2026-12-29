import { useState } from 'react'
import { Input, Button, Space, Checkbox, Card, Tabs, Dropdown, Empty } from 'antd'
import {
  SearchOutlined,
  FilterOutlined,
  CheckOutlined,
  ReloadOutlined,
  AppstoreOutlined,
  FileTextOutlined,
  FolderOutlined,
  LeftOutlined,
  RightOutlined,
} from '@ant-design/icons'
import { Heading, GridList, Diff, useHH, Field, Add, StateTag } from '../shell/context'
import { Message, now } from '../config/mockData'
export function Templates() {
  const { w, commit } = useHH()
  const [draft, edit] = useState<(typeof w.templates)[number]>()
  const [publish, check] = useState(false)
  const missing = draft
    ? [...draft.body.matchAll(/\{([^{}]+)\}/g)].filter(
        (m) =>
          !draft.vars
            .split(/[,，]/)
            .map((x) => x.trim())
            .includes(m[1]),
      )
    : []
  return (
    <>
      <Heading
        desc="使用 {变量名} 插入动态值，历史模板版本可查"
        extra={
          <Add
            onClick={() => {
              check(false)
              edit({ code: '', body: '', title: '', version: 0, vars: '', published: false })
            }}
          >
            新建模板
          </Add>
        }
      />
      <GridList
        rows={w.templates}
        columns={[
          { title: '编号', dataIndex: 'code' },
          { title: '标题', dataIndex: 'title' },
          { title: '变量', dataIndex: 'vars' },
          { title: '版本', dataIndex: 'version' },
          { title: '状态', render: (_, t) => <StateTag value={t.published ? '已发布' : '草稿'} /> },
          {
            title: '操作',
            render: (_, t) => (
              <Button
                type="link"
                onClick={() => {
                  check(false)
                  edit(t)
                }}
              >
                查看与修订
              </Button>
            ),
          },
        ]}
      />
      {draft && (
        <Diff
          title="站内模板 · 新版本"
          close={() => edit(undefined)}
          blocked={
            !draft.code.trim() || !draft.title.trim() || !draft.body.trim()
              ? '请填写编号、标题和正文'
              : !draft.version && w.templates.some((t) => t.code === draft.code)
                ? '编号重复'
                : publish && missing.length
                  ? '存在未声明变量 ' + missing.map((x) => x[1]).join('、')
                  : ''
          }
          save={(why) =>
            commit('保存模板', draft.code + ' · ' + why, (_, x) => {
              x.templates.unshift({
                ...draft,
                published: publish,
                version:
                  1 + Math.max(0, ...x.templates.filter((t) => t.code === draft.code).map((t) => t.version)),
              })
            })
          }
        >
          {(['code', 'title', 'vars'] as const).map((k, i) => (
            <Field key={k} name={['模板编号', '标题', '变量（逗号分隔）'][i]}>
              <Input
                disabled={!!draft.version && k === 'code'}
                value={draft[k]}
                onChange={(e) => edit({ ...draft, [k]: e.target.value })}
              />
            </Field>
          ))}
          <Field name="正文">
            <Input.TextArea
              rows={4}
              value={draft.body}
              onChange={(e) => edit({ ...draft, body: e.target.value })}
            />
          </Field>
          <Checkbox checked={publish} onChange={(e) => check(e.target.checked)}>
            发布新版本
          </Checkbox>
        </Diff>
      )}
    </>
  )
}
const inboxSources = ['全部来源', '开放平台', '审批平台', '消息中心']
export function Inbox() {
  const { s, w, user, set, message } = useHH()
  const [tab, chooseTab] = useState('all')
  const [query, search] = useState('')
  const [sourceFilter, pickSource] = useState('全部来源')
  const [selectedId, selectMessage] = useState<number>()
  const [loadError, setLoadError] = useState(true)
  const today = now().slice(0, 10)

  const all = w.inbox.filter((m) => m.to === user && !m.archived && (!s.offline || m.id <= s.cursor))
  const matched = all.filter((m) => {
    const k = query.trim().toLowerCase()
    if (
      k &&
      ![m.title, m.body, m.source || '', m.scene || ''].some((v) => v.toLowerCase().includes(k))
    )
      return false
    if (sourceFilter !== '全部来源') {
      if (sourceFilter === '开放平台' && !m.title.includes('开放平台')) return false
      if (sourceFilter === '审批平台' && !m.title.includes('审批平台')) return false
      if (sourceFilter === '消息中心' && !m.title.includes('消息中心')) return false
    }
    return true
  })
  const visible = matched.filter((m) =>
    tab === 'all' ? true : tab === 'unread' ? !m.read : tab === 'pending' ? !!m.pending && !m.read : m.read,
  )
  const selected = visible.find((m) => m.id === selectedId) || visible[0]
  const currentIndex = selected ? visible.findIndex((m) => m.id === selected.id) : -1
  const groups: Record<string, Message[]> = {}
  visible.forEach((m) => {
    const day = m.time.slice(0, 10)
    ;(groups[day] ||= []).push(m)
  })

  const markRead = (id?: number) =>
    set((_, x) => {
      x.inbox.forEach((m) => {
        if (m.to === user && (!id || m.id === id)) m.read = true
      })
    })
  const toggleRead = (m: Message, value: boolean) =>
    set((_, x) => {
      const target = x.inbox.find((item) => item.id === m.id && item.to === user)
      if (target) target.read = value
    })
  const archive = (m: Message) => {
    set((_, x) => {
      const target = x.inbox.find((item) => item.id === m.id && item.to === user)
      if (target) {
        target.archived = true
        target.read = true
      }
    })
    message.success('消息已归档')
  }

  return (
    <>
      <Heading />
      <div className="inbox-layout">
        <Card variant="borderless" className="inbox-list-card">
          <div className="inbox-search-row">
            <Input
              allowClear
              prefix={<SearchOutlined />}
              placeholder="搜索标题、正文或来源"
              value={query}
              onChange={(e) => search(e.target.value)}
            />
            <Dropdown
              trigger={['click']}
              menu={{
                items: inboxSources.map((v) => ({ key: v, label: v })),
                selectedKeys: [sourceFilter],
                onClick: ({ key }) => pickSource(key),
              }}
            >
              <Button icon={<FilterOutlined />} aria-label="筛选来源" />
            </Dropdown>
          </div>
          <div className="inbox-actions-row">
            <Button
              type="link"
              icon={<CheckOutlined />}
              className="inbox-action-link"
              onClick={() => markRead()}
            >
              全部标为已读
            </Button>
            <Button
              type="text"
              size="small"
              icon={<ReloadOutlined />}
              aria-label="刷新消息"
              onClick={() => {
                setLoadError(false)
                message.success('已刷新消息')
              }}
            />
          </div>
          <Tabs
            activeKey={tab}
            onChange={chooseTab}
            className="inbox-tabs"
            items={[
              { key: 'all', label: '全部' },
              { key: 'unread', label: '未读' },
              { key: 'pending', label: '待确认' },
              { key: 'read', label: '已读' },
            ]}
          />
          {loadError && (
            <div className="inbox-error">
              <span>消息加载失败</span>
              <Button
                size="small"
                onClick={() => {
                  setLoadError(false)
                  message.success('消息已重新加载')
                }}
              >
                重试
              </Button>
            </div>
          )}
          <div className="inbox-list">
            {visible.length ? (
              Object.entries(groups).map(([day, list]) => (
                <div key={day}>
                  <div className="inbox-day">{day === today ? '今天' : day}</div>
                  {list.map((m) => (
                    <div
                      key={m.id}
                      role="button"
                      tabIndex={0}
                      className={'inbox-item' + (selected?.id === m.id ? ' selected' : '')}
                      onClick={() => selectMessage(m.id)}
                      onKeyDown={(e) => {
                        if (e.key === 'Enter') selectMessage(m.id)
                      }}
                    >
                      <Checkbox
                        checked={m.read}
                        onClick={(e) => e.stopPropagation()}
                        onChange={(e) => toggleRead(m, e.target.checked)}
                      />
                      <div className="inbox-item-main">
                        <b>{m.title}</b>
                        <span>{m.source || '消息中心'}</span>
                      </div>
                      <div className="inbox-item-side">
                        <span>{m.time.slice(11, 16)}</span>
                        {!m.read && <i className="inbox-dot" />}
                      </div>
                    </div>
                  ))}
                </div>
              ))
            ) : (
              <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无消息" />
            )}
          </div>
        </Card>
        <Card variant="borderless" className="inbox-detail-card">
          <div className="inbox-detail-bar">
            <Space>
              <Button
                type="link"
                icon={<CheckOutlined />}
                className="inbox-action-link"
                disabled={!selected || selected.read}
                onClick={() => selected && markRead(selected.id)}
              >
                标为已读
              </Button>
              <Button
                type="link"
                icon={<FolderOutlined />}
                className="inbox-action-link"
                disabled={!selected}
                onClick={() => selected && archive(selected)}
              >
                归档
              </Button>
            </Space>
            <Space size={2}>
              <span className="inbox-pager">
                {visible.length ? currentIndex + 1 : 0} / {visible.length}
              </span>
              <Button
                type="text"
                size="small"
                icon={<LeftOutlined />}
                aria-label="上一条"
                disabled={currentIndex <= 0}
                onClick={() => currentIndex > 0 && selectMessage(visible[currentIndex - 1].id)}
              />
              <Button
                type="text"
                size="small"
                icon={<RightOutlined />}
                aria-label="下一条"
                disabled={currentIndex < 0 || currentIndex >= visible.length - 1}
                onClick={() => currentIndex >= 0 && selectMessage(visible[currentIndex + 1].id)}
              />
            </Space>
          </div>
          {selected ? (
            <div className="inbox-detail-body">
              <h2 className="inbox-detail-title">{selected.title}</h2>
              <div className="inbox-detail-meta">
                <div className="inbox-source-avatar">
                  <AppstoreOutlined />
                </div>
                <div className="inbox-source-copy">
                  <b>{selected.source || '消息中心'}</b>
                  <span>发给我</span>
                </div>
                <span className="inbox-detail-time">{selected.time}</span>
              </div>
              <p className="inbox-detail-text">{selected.body}</p>
              <div className="inbox-origin">
                <div className="inbox-origin-head">
                  <Space size={6}>
                    <FileTextOutlined />
                    <b>消息来源</b>
                  </Space>
                  <span className="inbox-read-state">
                    <i className={selected.read ? 'read' : ''} />
                    {selected.read ? '已读' : '未读'}
                  </span>
                </div>
                <div className="inbox-origin-row">
                  <span>场景编码</span>
                  <b>{selected.scene || 'SYSTEM_NOTICE'}</b>
                </div>
                <div className="inbox-origin-row">
                  <span>消息分类</span>
                  <b>{selected.category || '通知'}</b>
                </div>
              </div>
            </div>
          ) : (
            <Empty description="请选择一条消息" />
          )}
        </Card>
      </div>
    </>
  )
}
