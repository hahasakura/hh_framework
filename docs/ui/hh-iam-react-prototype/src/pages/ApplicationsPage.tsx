import { useEffect, useMemo, useState } from 'react'
import {
  Button,
  Card,
  Checkbox,
  Drawer,
  Dropdown,
  Input,
  Pagination,
  Popover,
  Select,
  Table,
  Tooltip,
  type TableProps,
} from 'antd'
import {
  AppstoreOutlined,
  AuditOutlined,
  CaretDownOutlined,
  ColumnHeightOutlined,
  CopyOutlined,
  EllipsisOutlined,
  MinusCircleOutlined,
  PlusOutlined,
  ReloadOutlined,
  SafetyOutlined,
  SearchOutlined,
} from '@ant-design/icons'
import { PageHeader } from '../components/PageHeader'
import { useHH, useDraft } from '../shell/context'
import { uid } from '../config/mockData'
import type { AppClient, AppClientType, AppGrant } from '../config/appClients'

type SearchMode = 'name' | 'client' | 'callback'

const SEARCH_MODES: { label: string; value: SearchMode; placeholder: string }[] = [
  { label: '按应用名称', value: 'name', placeholder: '搜索应用名称' },
  { label: '按 Client ID', value: 'client', placeholder: '搜索 Client ID' },
  { label: '按回调域名', value: 'callback', placeholder: '搜索登录回调域名' },
]

const GRANT_OPTIONS: { label: string; value: AppGrant }[] = [
  { label: '授权码模式', value: 'authorization_code' },
  { label: '刷新令牌', value: 'refresh_token' },
  { label: '客户端凭证', value: 'client_credentials' },
]

const BASE_SCOPES = [
  { label: '内部调用（internal）', value: 'internal' },
  { label: 'iam.token.validate', value: 'iam.token.validate' },
]
const OIDC_SCOPES = [
  { label: 'openid', value: 'openid' },
  { label: 'profile', value: 'profile' },
]

function newSecret() {
  const raw = Array.from(crypto.getRandomValues(new Uint8Array(18)), (b) => b.toString(16).padStart(2, '0')).join('')
  return 'sc_' + raw
}

function stamp() {
  return new Date().toLocaleString('sv-SE', { timeZone: 'Asia/Shanghai' }).slice(0, 16)
}

function ttlText(seconds: number) {
  if (!seconds) return '—'
  if (seconds % 60 === 0) return seconds / 60 + '分钟'
  return seconds + '秒'
}

function callbackSummary(hosts: string[]) {
  if (!hosts.length) return null
  return { first: hosts[0], more: hosts.length - 1 }
}

function emptyClient(): AppClient {
  return {
    id: 'app-' + uid(),
    name: '',
    clientId: '',
    enabled: true,
    clientType: 'confidential',
    callbacks: [],
    protocol: 'OAuth 2.0',
    pkce: false,
    accessTokenTtl: 300,
    refreshTokenTtl: 2592000,
    secret: newSecret(),
    grants: ['client_credentials'],
    requireConsent: false,
    scopes: ['internal', 'iam.token.validate'],
    updatedAt: '—',
  }
}

const DEFAULT_COLUMNS = { callback: true, protocol: true, pkce: true, ttl: true }
type ColumnKey = keyof typeof DEFAULT_COLUMNS

export function ApplicationsPage() {
  const { s, set, message, modal, go } = useHH()
  const rows = s.appClients

  const [keyword, setKeyword] = useState('')
  const [mode, setMode] = useState<SearchMode>('name')
  const [applied, setApplied] = useState<{ keyword: string; mode: SearchMode }>({ keyword: '', mode: 'name' })
  const [page, setPage] = useState(1)
  const [pageSize, setPageSize] = useState(10)
  const [visibleColumns, setVisibleColumns] = useState(DEFAULT_COLUMNS)

  const [draft, setDraft] = useState<AppClient>()
  const [original, setOriginal] = useState<AppClient>()
  const [isNew, setIsNew] = useState(false)
  const [tab, setTab] = useState('access')
  const [scopeOpen, setScopeOpen] = useState(true)
  const [touched, setTouched] = useState(false)

  const openEditor = (row: AppClient) => {
    const copy = structuredClone(row)
    setOriginal(copy)
    setDraft(structuredClone(row))
    setIsNew(false)
    setTab('access')
    setScopeOpen(true)
    setTouched(false)
  }
  const openCreator = () => {
    setOriginal(undefined)
    setDraft(emptyClient())
    setIsNew(true)
    setTab('access')
    setScopeOpen(true)
    setTouched(false)
  }

  // 从其他页面携带 client 打开配置抽屉（兼容原有 inspectClient 入口）
  useEffect(() => {
    if (s.inspectClient) {
      const matched = rows.find((a) => a.clientId === s.inspectClient)
      if (matched) openEditor(matched)
      set((d) => {
        d.inspectClient = ''
      })
    }
    // 仅在进入页面时读取一次路由携带的 inspectClient，随后立即清空
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [])

  const patch = (part: Partial<AppClient>) => {
    setTouched(true)
    setDraft((d) => (d ? { ...d, ...part } : d))
  }

  const changed = !!draft && (!original || JSON.stringify(draft) !== JSON.stringify(original))
  useDraft(changed)

  const currentMode = SEARCH_MODES.find((m) => m.value === mode) || SEARCH_MODES[0]

  const filtered = useMemo(() => {
    const kw = applied.keyword.trim().toLowerCase()
    if (!kw) return rows
    return rows.filter((r) => {
      if (applied.mode === 'client') return r.clientId.toLowerCase().includes(kw)
      if (applied.mode === 'callback') return r.callbacks.some((h) => h.toLowerCase().includes(kw))
      return r.name.toLowerCase().includes(kw)
    })
  }, [rows, applied])

  const maxPage = Math.max(1, Math.ceil(filtered.length / pageSize))
  const currentPage = Math.min(page, maxPage)
  const pageRows = filtered.slice((currentPage - 1) * pageSize, currentPage * pageSize)

  const query = () => {
    setApplied({ keyword, mode })
    setPage(1)
  }
  const reset = () => {
    setKeyword('')
    setMode('name')
    setApplied({ keyword: '', mode: 'name' })
    setPage(1)
  }

  const error = useMemo(() => {
    if (!draft) return ''
    const clientId = draft.clientId.trim()
    if (!draft.name.trim()) return '请填写应用名称'
    if (!clientId) return '请填写 Client ID'
    if (!/^[a-zA-Z0-9][a-zA-Z0-9._-]*$/.test(clientId)) return 'Client ID 仅支持字母、数字、点、下划线和连字符'
    if (rows.some((a) => a.id !== draft.id && a.clientId === clientId)) return 'Client ID 已存在，请更换'
    if (draft.clientType === 'public' && !draft.callbacks.filter((h) => h.trim()).length)
      return '公共客户端至少需要登记一个登录回调域名'
    if (draft.clientType === 'public' && draft.callbacks.some((h) => !h.trim()))
      return '登录回调域名不能为空，请删除空行或补全'
    if (draft.accessTokenTtl <= 0) return '访问令牌有效期必须大于 0 秒'
    if (draft.refreshTokenTtl <= 0) return '刷新令牌有效期必须大于 0 秒'
    return ''
  }, [draft, rows])

  const closeEditor = () => {
    if (changed) {
      modal.confirm({
        title: '放弃未保存的更改？',
        content: '关闭后，本次修改不会保存。',
        okText: '放弃',
        cancelText: '继续编辑',
        onOk: () => setDraft(undefined),
      })
    } else {
      setDraft(undefined)
    }
  }

  const cancelChanges = () => {
    if (!draft) return
    if (!changed) {
      setDraft(undefined)
      return
    }
    modal.confirm({
      title: '取消本次更改？',
      content: '将恢复到上次保存的配置。',
      okText: '取消更改',
      cancelText: '继续编辑',
      onOk: () => {
        if (isNew || !original) setDraft(undefined)
        else setDraft(structuredClone(original))
      },
    })
  }

  const save = () => {
    if (!draft || error) return
    const saved: AppClient = {
      ...draft,
      name: draft.name.trim(),
      clientId: draft.clientId.trim(),
      callbacks: draft.callbacks.map((h) => h.trim()).filter(Boolean),
      updatedAt: stamp(),
    }
    set((d) => {
      const index = d.appClients.findIndex((a) => a.id === saved.id)
      if (index < 0) d.appClients.unshift(saved)
      else d.appClients[index] = saved
    })
    message.success(isNew ? '应用已接入' : '应用配置已保存')
    setOriginal(undefined)
    setDraft(undefined)
    setIsNew(false)
  }

  const copy = async (text: string, label: string) => {
    try {
      await navigator.clipboard.writeText(text)
      message.success(label + '已复制')
    } catch {
      message.info(text)
    }
  }

  const switchClientType = (next: AppClientType) => {
    if (!draft || draft.clientType === next) return
    if (next === 'public') {
      patch({
        clientType: 'public',
        protocol: 'OIDC',
        pkce: true,
        grants: ['authorization_code', 'refresh_token'],
        requireConsent: true,
        secret: '',
        scopes: [...new Set([...draft.scopes, 'internal', 'iam.token.validate', 'openid', 'profile'])],
      })
    } else {
      patch({
        clientType: 'confidential',
        protocol: 'OAuth 2.0',
        pkce: false,
        grants: ['client_credentials'],
        requireConsent: false,
        secret: draft.secret || newSecret(),
        scopes: draft.scopes.includes('internal') ? draft.scopes.filter((x) => !['openid', 'profile'].includes(x)) : ['internal', 'iam.token.validate'],
      })
    }
  }

  const columns = [
    {
      title: '应用名称 / Client ID',
      key: 'name',
      render: (_: unknown, r: AppClient) => (
        <div className="iam-app-name">
          <span className="iam-app-icon">
            <AppstoreOutlined />
          </span>
          <div>
            <b title={r.name}>{r.name}</b>
            <small title={r.clientId}>{r.clientId}</small>
          </div>
        </div>
      ),
    },
    {
      title: '应用状态',
      key: 'status',
      width: 78,
      render: (_: unknown, r: AppClient) => (
        <span className={'iam-app-status ' + (r.enabled ? 'on' : 'off')}>
          <i />
          {r.enabled ? '已启用' : '已停用'}
        </span>
      ),
    },
    {
      title: '客户端类型',
      key: 'clientType',
      width: 86,
      render: (_: unknown, r: AppClient) => (r.clientType === 'public' ? '公共客户端' : '机密客户端'),
    },
    visibleColumns.callback && {
      title: '登录回调域名',
      key: 'callback',
      width: 254,
      render: (_: unknown, r: AppClient) => {
        const summary = callbackSummary(r.callbacks)
        if (!summary)
          return (
            <span className="iam-app-dash" aria-label="未配置">
              —
            </span>
          )
        return (
          <span className="iam-app-callbacks" title={r.callbacks.join('、')}>
            {summary.first}
            {summary.more > 0 && <em> +{summary.more}</em>}
          </span>
        )
      },
    },
    visibleColumns.protocol && {
      title: '认证协议',
      key: 'protocol',
      width: 80,
      render: (_: unknown, r: AppClient) => r.protocol,
    },
    visibleColumns.pkce && {
      title: 'PKCE',
      key: 'pkce',
      width: 72,
      render: (_: unknown, r: AppClient) => (
        <span className={'iam-app-pkce ' + (r.pkce ? 'on' : '')}>
          <SafetyOutlined />
          {r.pkce ? '开启' : '关闭'}
        </span>
      ),
    },
    visibleColumns.ttl && {
      title: '访问令牌有效期',
      key: 'ttl',
      width: 110,
      render: (_: unknown, r: AppClient) => ttlText(r.accessTokenTtl),
    },
    {
      title: '操作',
      key: 'action',
      width: 100,
      render: (_: unknown, r: AppClient) => (
        <span className="iam-app-actions">
          <Button type="link" className="open-link" onClick={() => openEditor(r)}>
            配置
          </Button>
          <Button
            type="link"
            className="open-link"
            onClick={() => {
              message.info('正在打开「' + r.name + '」的安全审计记录')
              go('/appsec.audit')
            }}
          >
            安全审计
          </Button>
        </span>
      ),
    },
  ].filter(Boolean) as TableProps<AppClient>['columns']

  const columnSetting = (
    <div className="iam-col-pop">
      <b>展示列</b>
      {(Object.keys(DEFAULT_COLUMNS) as ColumnKey[]).map((key) => (
        <Checkbox
          key={key}
          checked={visibleColumns[key]}
          onChange={(e) => setVisibleColumns({ ...visibleColumns, [key]: e.target.checked })}
        >
          {{ callback: '登录回调域名', protocol: '认证协议', pkce: 'PKCE', ttl: '访问令牌有效期' }[key]}
        </Checkbox>
      ))}
    </div>
  )

  const moreMenu = draft
    ? {
        items: [
          { key: 'copy', label: '复制 Client ID' },
          { key: 'audit', label: '安全审计' },
          { type: 'divider' as const },
          { key: 'toggle', label: draft.enabled ? '停用应用' : '启用应用' },
        ],
        onClick: ({ key }: { key: string }) => {
          if (!draft) return
          if (key === 'copy') copy(draft.clientId, 'Client ID ')
          else if (key === 'audit') {
            message.info('正在打开「' + draft.name + '」的安全审计记录')
            go('/appsec.audit')
          } else if (key === 'toggle') patch({ enabled: !draft.enabled })
        },
      }
    : undefined

  const scopeOptions = draft?.protocol === 'OIDC' ? [...BASE_SCOPES, ...OIDC_SCOPES] : BASE_SCOPES

  return (
    <div className="iam-app-page">
      <PageHeader
        title="应用接入"
        extra={
          <Button type="primary" icon={<PlusOutlined />} onClick={openCreator}>
            接入应用
          </Button>
        }
      />

      <Card variant="borderless" className="iam-app-filter">
        <label>
          <span>关键词</span>
          <Input
            allowClear
            prefix={<SearchOutlined />}
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onPressEnter={query}
            placeholder={currentMode.placeholder}
          />
        </label>
        <label>
          <span>应用搜索方式</span>
          <Select
            value={mode}
            onChange={(v) => setMode(v)}
            options={SEARCH_MODES.map(({ label, value }) => ({ label, value }))}
          />
        </label>
        <div className="iam-app-filter-actions">
          <Button type="primary" onClick={query}>
            查询
          </Button>
          <Button onClick={reset}>重置</Button>
        </div>
      </Card>

      <Card
        variant="borderless"
        className="iam-app-list"
        title={
          <span className="iam-list-title">
            应用列表 <span className="iam-app-count">{filtered.length}</span>
          </span>
        }
        extra={
          <>
            <Tooltip title="刷新">
              <Button
                type="text"
                aria-label="刷新应用列表"
                icon={<ReloadOutlined />}
                onClick={() => message.success('应用列表已刷新')}
              />
            </Tooltip>
            <Popover trigger="click" placement="bottomRight" content={columnSetting} arrow={false}>
              <Tooltip title="列设置">
                <Button type="text" aria-label="列设置" icon={<ColumnHeightOutlined />} />
              </Tooltip>
            </Popover>
          </>
        }
      >
        <Table<AppClient>
          className="iam-app-table"
          size="small"
          rowKey="id"
          pagination={false}
          dataSource={pageRows}
          columns={columns}
          scroll={{ x: 940, y: 392 }}
          locale={{ emptyText: '没有符合条件的应用，调整关键词或重置筛选后再试' }}
        />
        <div className="iam-app-foot">
          <span>共 {filtered.length} 条</span>
          <div className="iam-app-pager">
            <Select
              size="small"
              value={pageSize}
              onChange={(v) => {
                setPageSize(v)
                setPage(1)
              }}
              options={[10, 20, 50].map((v) => ({ value: v, label: v + ' 条/页' }))}
              popupMatchSelectWidth={false}
              aria-label="每页条数"
            />
            <Pagination
              size="small"
              current={currentPage}
              pageSize={pageSize}
              total={filtered.length}
              showSizeChanger={false}
              onChange={(p) => setPage(p)}
            />
          </div>
        </div>
      </Card>

      <Drawer
        rootClassName="iam-drawer iam-app-drawer"
        title={isNew ? '接入应用' : '应用配置'}
        size={484}
        open={!!draft}
        onClose={closeEditor}
        closable={{ placement: 'end', 'aria-label': '关闭' }}
        footer={
          draft ? (
            <div className="iam-drawer-foot">
              <small>最近更新：{draft.updatedAt}</small>
              <div className="iam-drawer-foot-actions">
                <Button onClick={cancelChanges}>取消更改</Button>
                <Button type="primary" disabled={!changed || !!error} onClick={save}>
                  保存配置
                </Button>
              </div>
            </div>
          ) : null
        }
      >
        {draft && (
          <div className="iam-app-drawer-body">
            <div className="iam-app-drawer-head">
              <span className="iam-app-icon">
                <AppstoreOutlined />
              </span>
              <div className="iam-app-drawer-copy">
                <div className="iam-app-drawer-title-row">
                  <b>{draft.name || '未命名应用'}</b>
                  <span className={'iam-status-pill ' + (draft.enabled ? 'on' : 'off')}>
                    <i />
                    {draft.enabled ? '已启用' : '已停用'}
                  </span>
                </div>
                <small>{draft.clientId || '尚未填写 Client ID'}</small>
              </div>
              {!isNew && (
                <div className="iam-app-drawer-tools">
                  <Button
                    icon={<AuditOutlined />}
                    onClick={() => {
                      message.info('正在打开「' + draft.name + '」的安全审计记录')
                      go('/appsec.audit')
                    }}
                  >
                    安全审计
                  </Button>
                  <Dropdown trigger={['click']} menu={moreMenu} placement="bottomRight">
                    <Button aria-label="更多操作" icon={<EllipsisOutlined />} />
                  </Dropdown>
                </div>
              )}
            </div>

            <div className="iam-app-tabs" role="tablist" aria-label="应用配置分区">
              {[
                { key: 'access', label: '接入配置' },
                { key: 'security', label: '安全信息' },
              ].map((t) => (
                <button
                  key={t.key}
                  type="button"
                  role="tab"
                  aria-selected={tab === t.key}
                  className={tab === t.key ? 'active' : ''}
                  onClick={() => setTab(t.key)}
                >
                  {t.label}
                </button>
              ))}
            </div>

            {tab === 'access' ? (
              <div className="iam-app-tabpanel">
                <h4 className="iam-section-title">基本信息</h4>
                <div className="iam-form-two">
                  <label>
                    <span>
                      应用名称<span className="iam-req">*</span>
                    </span>
                    <Input
                      value={draft.name}
                      status={touched && !draft.name.trim() ? 'error' : undefined}
                      placeholder="请输入应用名称"
                      onChange={(e) => patch({ name: e.target.value })}
                    />
                  </label>
                  <label>
                    <span>认证协议</span>
                    <Input className="iam-field-readonly" value={draft.protocol} readOnly tabIndex={-1} />
                  </label>
                </div>

                <h4 className="iam-section-title iam-mt">客户端配置</h4>
                <div className="iam-form-row">
                  <span className="iam-form-label">
                    Client ID<span className="iam-req">*</span>
                  </span>
                  <div className="iam-input-group">
                    <Input
                      className={'iam-field-readonly iam-input-mono' + (isNew ? '' : '')}
                      value={draft.clientId}
                      readOnly={!isNew}
                      placeholder="请输入 Client ID"
                      onChange={(e) => isNew && patch({ clientId: e.target.value })}
                    />
                    <Button
                      aria-label="复制 Client ID"
                      icon={<CopyOutlined />}
                      onClick={() => draft.clientId && copy(draft.clientId, 'Client ID ')}
                    />
                  </div>
                </div>
                <div className="iam-form-row">
                  <span className="iam-form-label">客户端类型</span>
                  <div className="iam-type-toggle" role="group" aria-label="客户端类型">
                    <button
                      type="button"
                      className={draft.clientType === 'confidential' ? 'active' : ''}
                      aria-pressed={draft.clientType === 'confidential'}
                      onClick={() => switchClientType('confidential')}
                    >
                      机密客户端
                    </button>
                    <button
                      type="button"
                      className={draft.clientType === 'public' ? 'active' : ''}
                      aria-pressed={draft.clientType === 'public'}
                      onClick={() => switchClientType('public')}
                    >
                      公共客户端
                    </button>
                  </div>
                </div>
                <div className="iam-form-row">
                  <span className="iam-form-label">Client Secret</span>
                  <div className="iam-input-group">
                    <Input
                      className="iam-field-readonly iam-secret-input"
                      type="password"
                      value={draft.clientType === 'confidential' ? draft.secret || '••••••••••••' : ''}
                      placeholder="公共客户端不签发 Secret"
                      readOnly
                      disabled={draft.clientType === 'public'}
                      tabIndex={-1}
                    />
                    <Button
                      disabled={draft.clientType === 'public'}
                      onClick={() => {
                        patch({ secret: newSecret() })
                        message.success('已生成新的 Client Secret，保存配置后生效')
                      }}
                    >
                      轮换密钥
                    </Button>
                  </div>
                </div>
                <div className="iam-form-row">
                  <span className="iam-form-label">授权模式</span>
                  <Checkbox.Group
                    className="iam-check-row"
                    value={draft.grants}
                    options={GRANT_OPTIONS}
                    onChange={(values) => patch({ grants: values as AppGrant[] })}
                  />
                </div>
                <div className="iam-form-row">
                  <span className="iam-form-label">安全选项</span>
                  <Checkbox.Group
                    className="iam-check-row"
                    value={[draft.pkce ? 'pkce' : '', draft.requireConsent ? 'consent' : ''].filter(Boolean)}
                    onChange={(values) =>
                      patch({ pkce: values.includes('pkce'), requireConsent: values.includes('consent') })
                    }
                    options={[
                      { label: '启用 PKCE', value: 'pkce' },
                      { label: '要求授权同意', value: 'consent' },
                    ]}
                  />
                </div>

                <div className="iam-scope-panel">
                  <button
                    type="button"
                    className={'iam-scope-head' + (scopeOpen ? ' open' : '')}
                    aria-expanded={scopeOpen}
                    onClick={() => setScopeOpen((v) => !v)}
                  >
                    <CaretDownOutlined />
                    授权范围与令牌设置
                  </button>
                  {scopeOpen && (
                    <div className="iam-scope-body">
                      <div className="iam-scope-row">
                        <span>授权范围</span>
                        <Checkbox.Group
                          className="iam-check-row"
                          value={draft.scopes}
                          options={scopeOptions}
                          onChange={(values) => patch({ scopes: values as string[] })}
                        />
                      </div>
                      <div className="iam-ttl-grid">
                        <label>
                          <span>访问令牌有效期（秒）</span>
                          <Input
                            inputMode="numeric"
                            value={String(draft.accessTokenTtl || '')}
                            onChange={(e) => {
                              const digits = e.target.value.replace(/\D/g, '')
                              patch({ accessTokenTtl: digits ? Number(digits) : 0 })
                            }}
                          />
                        </label>
                        <label>
                          <span>刷新令牌有效期（秒）</span>
                          <Input
                            inputMode="numeric"
                            value={String(draft.refreshTokenTtl || '')}
                            onChange={(e) => {
                              const digits = e.target.value.replace(/\D/g, '')
                              patch({ refreshTokenTtl: digits ? Number(digits) : 0 })
                            }}
                          />
                        </label>
                      </div>
                      <p className="iam-scope-hint">刷新令牌按平台策略自动轮换</p>
                    </div>
                  )}
                </div>
                {error && <div className="iam-form-error">{error}</div>}
              </div>
            ) : (
              <div className="iam-app-tabpanel">
                <h4 className="iam-section-title">登录回调域名</h4>
                <p className="iam-field-hint">
                  {draft.clientType === 'public'
                    ? '公共客户端必须登记至少一个登录回调域名，回调地址按 https://域名/auth/callback 生成。'
                    : '机密客户端使用客户端凭证模式，不需要登记登录回调域名。'}
                </p>
                <div className="iam-callback-list">
                  {draft.callbacks.map((host, index) => (
                    <div className="iam-callback-row" key={index}>
                      <Input
                        value={host}
                        placeholder="app.hahasakura.tech"
                        onChange={(e) =>
                          patch({ callbacks: draft.callbacks.map((h, i) => (i === index ? e.target.value : h)) })
                        }
                      />
                      <Button
                        type="text"
                        danger
                        aria-label="删除回调域名"
                        icon={<MinusCircleOutlined />}
                        onClick={() => patch({ callbacks: draft.callbacks.filter((_, i) => i !== index) })}
                      />
                    </div>
                  ))}
                  <Button
                    type="link"
                    icon={<PlusOutlined />}
                    onClick={() => patch({ callbacks: [...draft.callbacks, ''] })}
                  >
                    添加回调域名
                  </Button>
                </div>
                {!draft.callbacks.length && draft.clientType === 'public' && (
                  <p className="iam-field-hint">尚未登记登录回调域名。</p>
                )}

                <h4 className="iam-section-title iam-mt">令牌与退出</h4>
                <dl className="iam-ov-dl">
                  <dt>令牌签名算法</dt>
                  <dd>RS256</dd>
                  <dt>ID Token 有效期</dt>
                  <dd>{draft.protocol === 'OIDC' ? ttlText(draft.accessTokenTtl) : '不适用（OAuth 2.0）'}</dd>
                  <dt>刷新令牌轮换</dt>
                  <dd>{draft.grants.includes('refresh_token') ? '按平台策略自动轮换' : '未启用刷新令牌'}</dd>
                  <dt>退出回调域名</dt>
                  <dd>{draft.callbacks.length ? draft.callbacks.map((h) => 'https://' + h + '/auth/logout').join('、') : '—'}</dd>
                  <dt>跨域允许来源</dt>
                  <dd>{draft.callbacks.length ? draft.callbacks.map((h) => 'https://' + h).join('、') : '—'}</dd>
                  <dt>客户端凭证</dt>
                  <dd>{draft.clientType === 'confidential' ? '已签发（Secret 仅创建时可见）' : '公共客户端不使用 Secret'}</dd>
                </dl>
                {error && <div className="iam-form-error">{error}</div>}
              </div>
            )}
          </div>
        )}
      </Drawer>
    </div>
  )
}