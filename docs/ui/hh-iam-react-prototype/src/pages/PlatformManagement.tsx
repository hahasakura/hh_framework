import { useMemo, useState, type ReactNode } from 'react'
import { Button, Card, Drawer, Dropdown, Input, Modal, Select, Space, Switch, Table, Tag, Tooltip } from 'antd'
import {
  AppstoreOutlined,
  AuditOutlined,
  BankOutlined,
  ColumnHeightOutlined,
  CopyOutlined,
  DesktopOutlined,
  DeploymentUnitOutlined,
  EditOutlined,
  ExportOutlined,
  GlobalOutlined,
  LinkOutlined,
  MailOutlined,
  PlusOutlined,
  ReloadOutlined,
  RobotOutlined,
  SafetyCertificateOutlined,
  ScheduleOutlined,
  SettingOutlined,
  ShopOutlined,
  ThunderboltOutlined,
  VideoCameraOutlined,
} from '@ant-design/icons'
import { Heading, useHH } from '../shell/context'

type PlatformRow = {
  id: string
  name: string
  code: string
  entry: string
  resources: number
  apis: number
  systems: number
  appDirectory: boolean
  catalogOrder: number
  enabled: boolean
  created: string
  updated: string
  desc: string
  icon: ReactNode
  tone: string
}

/** 仅允许 http(s) 绝对地址作为外链，防止 javascript: 等危险协议进入 href */
function toSafeExternalUrl(value: string): string | undefined {
  try {
    const url = new URL(value)
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.toString() : undefined
  } catch {
    return undefined
  }
}

const platformSeed: PlatformRow[] = [
  { id: 'canteen', name: '禾味智慧食堂', code: 'canteen', entry: 'https://canteen-admin.hahasakura.tech', resources: 65, apis: 39, systems: 0, appDirectory: false, catalogOrder: 0, enabled: true, created: '2026/12/19 09:02', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <ShopOutlined />, tone: 'orange' },
  { id: 'traffic', name: '云枢视频监控平台', code: 'traffic_video', entry: 'https://traffic-video.hahasakura.tech', resources: 31, apis: 24, systems: 0, appDirectory: true, catalogOrder: 1, enabled: true, created: '2026/12/18 17:52', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <VideoCameraOutlined />, tone: 'blue' },
  { id: 'simulation', name: '物联网仿真平台', code: 'simulation_platform', entry: 'https://simulation.hahasakura.tech', resources: 31, apis: 42, systems: 0, appDirectory: true, catalogOrder: 2, enabled: true, created: '2026/12/18 12:17', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <DeploymentUnitOutlined />, tone: 'teal' },
  { id: 'open-enterprise', name: '统一能力开放平台', code: 'iot_open_enterprise', entry: 'https://iot-open.hahasakura.tech', resources: 81, apis: 57, systems: 0, appDirectory: true, catalogOrder: 3, enabled: true, created: '2026/12/18 12:17', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <AppstoreOutlined />, tone: 'blue' },
  { id: 'open-admin', name: '统一能力开放管理台', code: 'iot_open_admin', entry: 'https://iot-open-admin.hahasakura.tech', resources: 106, apis: 91, systems: 0, appDirectory: true, catalogOrder: 4, enabled: true, created: '2026/12/18 12:16', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <SettingOutlined />, tone: 'purple' },
  { id: 'device', name: '设备管理平台', code: 'iot_device_platform', entry: 'https://device.hahasakura.tech', resources: 35, apis: 50, systems: 0, appDirectory: true, catalogOrder: 5, enabled: true, created: '2026/12/18 12:15', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <DesktopOutlined />, tone: 'green' },
  { id: 'agent', name: 'Agent管理后台', code: 'agent_platform', entry: 'https://agent.hahasakura.tech', resources: 41, apis: 128, systems: 0, appDirectory: true, catalogOrder: 6, enabled: true, created: '2026/12/18 12:14', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <RobotOutlined />, tone: 'violet' },
  { id: 'approval', name: '审批平台', code: 'approval_platform', entry: 'https://approval.hahasakura.tech', resources: 28, apis: 34, systems: 0, appDirectory: true, catalogOrder: 7, enabled: true, created: '2026/12/17 18:20', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <AuditOutlined />, tone: 'blue' },
  { id: 'gateway', name: '实时网关监控平台', code: 'gateway_platform', entry: 'https://gateway.hahasakura.tech', resources: 24, apis: 18, systems: 0, appDirectory: false, catalogOrder: 8, enabled: true, created: '2026/12/17 16:40', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <ThunderboltOutlined />, tone: 'amber' },
  { id: 'messages', name: '消息中心', code: 'message_platform', entry: 'https://message.hahasakura.tech', resources: 19, apis: 22, systems: 0, appDirectory: true, catalogOrder: 9, enabled: true, created: '2026/12/17 11:25', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <MailOutlined />, tone: 'green' },
  { id: 'tasks', name: '任务中心', code: 'task_platform', entry: 'https://task.hahasakura.tech', resources: 15, apis: 16, systems: 0, appDirectory: true, catalogOrder: 10, enabled: true, created: '2026/12/16 15:12', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <ScheduleOutlined />, tone: 'indigo' },
  { id: 'iam', name: '统一身份认证平台', code: 'iam_platform', entry: 'https://iam.hahasakura.tech', resources: 112, apis: 96, systems: 0, appDirectory: true, catalogOrder: 11, enabled: true, created: '2026/12/15 10:00', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <SafetyCertificateOutlined />, tone: 'blue' },
  { id: 'crm', name: 'CRM 客户运营平台', code: 'crm_platform', entry: 'https://crm.hahasakura.tech', resources: 38, apis: 44, systems: 0, appDirectory: true, catalogOrder: 12, enabled: true, created: '2026/12/14 14:30', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <BankOutlined />, tone: 'teal' },
  { id: 'hr', name: '智慧人力平台', code: 'hr_platform', entry: 'https://hr.hahasakura.tech', resources: 27, apis: 31, systems: 0, appDirectory: false, catalogOrder: 13, enabled: true, created: '2026/12/13 09:45', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <AppstoreOutlined />, tone: 'purple' },
  { id: 'finance', name: '业财一体化平台', code: 'finance_platform', entry: 'https://finance.hahasakura.tech', resources: 46, apis: 52, systems: 0, appDirectory: true, catalogOrder: 14, enabled: true, created: '2026/12/12 17:05', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <BankOutlined />, tone: 'orange' },
  { id: 'iot-gateway', name: 'IoT 接入网关', code: 'iot_gateway_platform', entry: 'https://iot-gateway.hahasakura.tech', resources: 22, apis: 26, systems: 0, appDirectory: true, catalogOrder: 15, enabled: true, created: '2026/12/11 13:20', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <LinkOutlined />, tone: 'teal' },
  { id: 'trade', name: '通用交易平台', code: 'trade_platform', entry: 'https://trade.hahasakura.tech', resources: 33, apis: 40, systems: 0, appDirectory: true, catalogOrder: 16, enabled: true, created: '2026/12/10 11:10', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <ShopOutlined />, tone: 'blue' },
  { id: 'openweb', name: '开放平台门户', code: 'open_web', entry: 'https://open.hahasakura.tech', resources: 18, apis: 12, systems: 0, appDirectory: false, catalogOrder: 17, enabled: true, created: '2026/12/09 16:00', updated: '2026/12/24 10:50', desc: 'AUTO_SYNC platform from resource manifest', icon: <GlobalOutlined />, tone: 'indigo' },
]

const PAGE_SIZE = 10

export function PlatformManagement() {
  const { message } = useHH()
  const [rows, setRows] = useState<PlatformRow[]>(platformSeed)
  const [keyword, search] = useState('')
  const [status, pickStatus] = useState('全部状态')
  const [applied, setApplied] = useState({ keyword: '', status: '全部状态' })
  const [page, setPage] = useState(1)
  const [detail, pickDetail] = useState<PlatformRow>()
  const [editing, editRow] = useState<PlatformRow>()
  const [editDraft, setEditDraft] = useState({ name: '', code: '', entry: '' })
  const [adding, setAdding] = useState(false)
  const [newRow, setNewRow] = useState({ name: '', code: '', entry: '' })

  const filtered = useMemo(
    () =>
      rows.filter(
        (r) =>
          (!applied.keyword ||
            (r.name + r.code).toLowerCase().includes(applied.keyword.trim().toLowerCase())) &&
          (applied.status === '全部状态' || (applied.status === '启用' ? r.enabled : !r.enabled)),
      ),
    [rows, applied],
  )
  const pageRows = filtered.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE)
  const detailView = detail ? rows.find((r) => r.id === detail.id) || detail : undefined
  // 外链地址先做协议白名单校验，非法地址降级为纯文本展示
  const detailEntryUrl = detailView ? toSafeExternalUrl(detailView.entry) : undefined
  const patch = (id: string, next: Partial<PlatformRow>) =>
    setRows((list) => list.map((r) => (r.id === id ? { ...r, ...next } : r)))
  const reset = () => {
    search('')
    pickStatus('全部状态')
    setApplied({ keyword: '', status: '全部状态' })
    setPage(1)
  }
  const openEdit = (row: PlatformRow) => {
    editRow(row)
    setEditDraft({ name: row.name, code: row.code, entry: row.entry })
  }
  const copyCode = async (code: string) => {
    try {
      await navigator.clipboard.writeText(code)
      message.success('已复制平台编码 ' + code)
    } catch {
      message.info('平台编码：' + code)
    }
  }
  return (
    <>
      <Heading
        extra={
          <>
            <Button icon={<SettingOutlined />} onClick={() => message.info('平台图标配置将在正式环境开放')}>
              配置平台图标
            </Button>
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={() => {
                setNewRow({ name: '', code: '', entry: '' })
                setAdding(true)
              }}
            >
              新增平台
            </Button>
          </>
        }
      />

      <Card variant="borderless" className="iam-pm-filter">
        <label>
          <span>关键词</span>
          <Input
            allowClear
            value={keyword}
            onChange={(e) => search(e.target.value)}
            onPressEnter={() => {
              setApplied({ keyword, status })
              setPage(1)
            }}
            placeholder="搜索平台编码或名称"
          />
        </label>
        <label>
          <span>平台状态</span>
          <Select
            value={status}
            onChange={pickStatus}
            options={['全部状态', '启用', '停用'].map((v) => ({ label: v, value: v }))}
          />
        </label>
        <div className="iam-pm-filter-actions">
          <Button
            type="primary"
            onClick={() => {
              setApplied({ keyword, status })
              setPage(1)
            }}
          >
            查询
          </Button>
          <Button onClick={reset}>重置</Button>
        </div>
      </Card>

      <Card
        variant="borderless"
        className="iam-pm-list"
        title={
          <span className="iam-list-title">
            平台列表 <Tag>{rows.length}</Tag>
          </span>
        }
        extra={
          <Space size={4}>
            <Tooltip title="刷新">
              <Button type="text" icon={<ReloadOutlined />} aria-label="刷新平台列表" onClick={() => message.success('平台列表已刷新')} />
            </Tooltip>
            <Tooltip title="列设置">
              <Button type="text" icon={<ColumnHeightOutlined />} aria-label="列设置" onClick={() => message.info('列设置将在正式环境开放')} />
            </Tooltip>
          </Space>
        }
      >
        <Table<PlatformRow>
          className="iam-pm-table"
          size="small"
          rowKey="id"
          pagination={{
            current: Math.min(page, Math.max(1, Math.ceil(filtered.length / PAGE_SIZE))),
            pageSize: PAGE_SIZE,
            total: filtered.length,
            showSizeChanger: true,
            pageSizeOptions: [10, 20],
            showTotal: (total) => '共 ' + total + ' 条',
            onChange: (p) => setPage(p),
          }}
          scroll={{ x: 920 }}
          dataSource={pageRows}
          locale={{ emptyText: '没有符合条件的平台' }}
          columns={[
            {
              title: '平台',
              width: 176,
              render: (_, r) => (
                <div className="iam-pm-platform">
                  <span className={'iam-pm-logo tone-' + r.tone}>{r.icon}</span>
                  <span>
                    <b>{r.name}</b>
                    <small>{r.code}</small>
                  </span>
                </div>
              ),
            },
            {
              title: '生产入口',
              render: (_, r) => (
                <a href={r.entry} target="_blank" rel="noreferrer" className="iam-pm-entry" title={r.entry}>
                  <LinkOutlined />
                  {r.entry.replace('https://', '')}
                </a>
              ),
            },
            { title: '资源', dataIndex: 'resources', width: 52, align: 'center' },
            { title: '接口', dataIndex: 'apis', width: 52, align: 'center' },
            { title: '系统', dataIndex: 'systems', width: 52, align: 'center' },
            {
              title: '应用目录',
              width: 92,
              render: (_, r) => (
                <span className="iam-pm-switch-cell">
                  <Switch
                    size="small"
                    aria-label={r.name + ' 应用目录'}
                    checked={r.appDirectory}
                    onChange={(v) => {
                      patch(r.id, { appDirectory: v })
                      message.success(v ? '已加入应用目录 ' + r.name : '已从应用目录移除 ' + r.name)
                    }}
                  />
                  {r.appDirectory && <span>#{r.catalogOrder}</span>}
                </span>
              ),
            },
            {
              title: '状态',
              width: 68,
              render: (_, r) => (
                <span className={'iam-pm-status ' + (r.enabled ? 'on' : 'off')}>
                  <i />
                  {r.enabled ? '启用' : '停用'}
                </span>
              ),
            },
            { title: '创建时间', dataIndex: 'created', width: 128 },
            {
              title: '操作',
              fixed: 'right',
              width: 132,
              render: (_, r) => (
                <span className="iam-pm-actions">
                  <Button type="link" className="open-link" onClick={() => pickDetail(r)}>
                    查看
                  </Button>
                  <Button type="link" className="open-link" onClick={() => openEdit(r)}>
                    编辑
                  </Button>
                  <Dropdown
                    trigger={['click']}
                    menu={{
                      items: [
                        { key: 'toggle', label: r.enabled ? '停用平台' : '启用平台' },
                        { key: 'copy', label: '复制平台编码' },
                        { key: 'catalog', label: r.appDirectory ? '移出应用目录' : '加入应用目录' },
                      ],
                      onClick: ({ key }) => {
                        if (key === 'toggle') {
                          patch(r.id, { enabled: !r.enabled })
                          message.success(r.enabled ? '平台已停用' : '平台已启用')
                        } else if (key === 'copy') copyCode(r.code)
                        else if (key === 'catalog') patch(r.id, { appDirectory: !r.appDirectory })
                      },
                    }}
                  >
                    <Button type="link" className="open-link">
                      更多 <span aria-hidden="true" className="iam-pm-more-caret">⌄</span>
                    </Button>
                  </Dropdown>
                </span>
              ),
            },
          ]}
        />
      </Card>

      <Drawer
        rootClassName="iam-drawer iam-pm-drawer"
        title="平台详情"
        size={432}
        open={!!detail}
        onClose={() => pickDetail(undefined)}
        closable={{ placement: 'end', 'aria-label': '关闭' }}
        footer={
          detailView ? (
            <div className="iam-drawer-foot">
              <div className="iam-drawer-foot-actions">
                <Button type="primary" icon={<EditOutlined />} onClick={() => openEdit(detailView)}>
                  编辑平台
                </Button>
              </div>
            </div>
          ) : null
        }
      >
        {detailView && (
          <div className="iam-pm-detail">
            <div className="iam-pm-detail-head">
              <span className={'iam-pm-logo tone-' + detailView.tone}>{detailView.icon}</span>
              <div>
                <b>{detailView.name}</b>
                <small>{detailView.code}</small>
              </div>
              <span className={'iam-pm-status ' + (detailView.enabled ? 'on' : 'off')}>
                <i />
                {detailView.enabled ? '启用' : '停用'}
              </span>
            </div>
            <dl className="iam-pm-dl">
              <dt>平台名称</dt><dd>{detailView.name}</dd>
              <dt>平台编码</dt>
              <dd>
                {detailView.code}
                <button type="button" className="iam-copy-btn" aria-label="复制编码" onClick={() => copyCode(detailView.code)}>
                  <CopyOutlined />
                </button>
              </dd>
              <dt>生产入口</dt><dd>已配置</dd>
              <dt>资源数量</dt><dd>{detailView.resources}</dd>
              <dt>接口数量</dt><dd>{detailView.apis}</dd>
              <dt>绑定系统</dt><dd>{detailView.systems}</dd>
              <dt>应用目录</dt><dd>{detailView.appDirectory ? `展示（#${detailView.catalogOrder}）` : '不展示'}</dd>
              <dt>目录顺序</dt><dd>{detailView.catalogOrder}</dd>
              <dt>创建时间</dt><dd>{detailView.created}</dd>
              <dt>更新时间</dt><dd>{detailView.updated}</dd>
              <dt>描述</dt><dd>{detailView.desc}</dd>
            </dl>
            <div className="iam-pm-detail-section">
              <b>生产访问地址</b>
              {detailEntryUrl ? (
                <a href={detailEntryUrl} target="_blank" rel="noreferrer">
                  <ExportOutlined /> {detailView.entry}
                </a>
              ) : (
                <span>
                  <ExportOutlined /> {detailView.entry}
                </span>
              )}
            </div>
            <div className="iam-pm-detail-section">
              <b>绑定系统</b>
              <small>未绑定系统，不能作为审计平台候选</small>
            </div>
          </div>
        )}
      </Drawer>

      <Modal
        title="编辑平台"
        open={!!editing}
        okText="保存平台"
        cancelText="取消"
        okButtonProps={{ disabled: !editDraft.name.trim() || !editDraft.code.trim() }}
        onCancel={() => editRow(undefined)}
        onOk={() => {
          if (!editing) return
          patch(editing.id, { ...editDraft, updated: '2026/12/28 14:30' })
          message.success('平台配置已保存')
          editRow(undefined)
        }}
      >
        <div className="hh-stack console-form">
          <label>
            平台名称
            <Input value={editDraft.name} onChange={(e) => setEditDraft({ ...editDraft, name: e.target.value })} />
          </label>
          <label>
            平台编码
            <Input value={editDraft.code} onChange={(e) => setEditDraft({ ...editDraft, code: e.target.value })} />
          </label>
          <label>
            生产入口
            <Input value={editDraft.entry} onChange={(e) => setEditDraft({ ...editDraft, entry: e.target.value })} />
          </label>
        </div>
      </Modal>

      <Modal
        title="新增平台"
        open={adding}
        okText="确认新增"
        cancelText="取消"
        okButtonProps={{ disabled: !newRow.name.trim() || !newRow.code.trim() || !newRow.entry.trim() }}
        onCancel={() => setAdding(false)}
        onOk={() => {
          const row: PlatformRow = {
            id: 'platform-' + (rows.length + 1),
            name: newRow.name.trim(),
            code: newRow.code.trim(),
            entry: newRow.entry.trim(),
            resources: 0,
            apis: 0,
            systems: 0,
            appDirectory: false,
            catalogOrder: rows.length,
            enabled: true,
            created: '2026/12/28 14:30',
            updated: '2026/12/28 14:30',
            desc: 'MANUAL platform created from console',
            icon: <AppstoreOutlined />,
            tone: 'blue',
          }
          setRows((list) => [row, ...list])
          setAdding(false)
          setPage(1)
          message.success('平台已新增')
        }}
      >
        <div className="hh-stack console-form">
          <label>
            平台名称
            <Input placeholder="请输入平台名称" value={newRow.name} onChange={(e) => setNewRow({ ...newRow, name: e.target.value })} />
          </label>
          <label>
            平台编码
            <Input placeholder="请输入平台编码" value={newRow.code} onChange={(e) => setNewRow({ ...newRow, code: e.target.value })} />
          </label>
          <label>
            生产入口
            <Input placeholder="https://" value={newRow.entry} onChange={(e) => setNewRow({ ...newRow, entry: e.target.value })} />
          </label>
        </div>
      </Modal>
    </>
  )
}