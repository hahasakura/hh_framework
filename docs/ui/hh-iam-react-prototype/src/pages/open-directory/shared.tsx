import { Alert, Button, Descriptions, Drawer, Tag } from 'antd'
import { useHH } from '../../shell/context'

export type Capability = {
  id: string
  code: string
  name: string
  version: string
  method: string
  path: string
  provider: string
  group: string
  backend: string
  approval: string
  status: string
  apps: string
  updated: string
  desc: string
  delivery?: string
}

const publishedApiSeeds: [string, string, string, string, string, string][] = [
  ['realtime.presence', '查询本人在线状态', 'POST', '/v1/realtime/me/presence', '实时网关', '连接状态'],
  ['message.receipts', '查询本人告警回执', 'POST', '/v1/message/me/receipts', '消息中心', '告警通知'],
  ['message.unread', '查询本人未读告警数', 'POST', '/v1/message/me/unread', '消息中心', '告警通知'],
  ['message.policy', '查询告警通知策略', 'GET', '/v1/message/policy', '消息中心', '告警通知'],
  ['identity.verification', '查询本人联系方式核验状态', 'POST', '/v1/identity/me/verification', '企业身份服务', '企业账号'],
  ['identity.status', '查询本人账号状态', 'POST', '/v1/identity/me/status', '企业身份服务', '企业账号'],
  [
    'approval.timeline',
    '查询申请流转记录',
    'GET',
    '/v1/approval/requests/{reviewId}/timeline',
    '审批中心',
    '申请进度',
  ],
  [
    'approval.progress',
    '查询申请审批进度',
    'GET',
    '/v1/approval/requests/{reviewId}/status',
    '审批中心',
    '申请进度',
  ],
  ['approval.availability', '查询可用审批业务', 'GET', '/v1/approval/availability', '审批中心', '申请进度'],
  ['iot.device.status', '查询设备状态', 'GET', '/v1/iot/devices/{id}', '物联网平台', '设备接入'],
]

const publishedApis: Capability[] = publishedApiSeeds.map(([code, name, method, path, provider, group], i) => ({
  id: 'api-p-' + i,
  code,
  name,
  version: 'v1',
  method,
  path,
  provider,
  group,
  backend: '已接入',
  approval: '需审批',
  status: '已发布',
  apps: '0',
  updated: '2026-12-19',
  desc: provider + '提供的' + name + '能力，调用方申请开通后可按契约接入。',
}))

const iotDraftSeeds: [string, string, string, string, string][] = [
  ['iot.device.register', '设备批量注册', 'POST', '/v1/iot/devices/batch-register', '设备接入'],
  ['iot.shadow.sync', '设备影子同步', 'POST', '/v1/iot/shadow', '设备影子'],
  ['iot.property.report', '设备属性上报', 'POST', '/v1/iot/properties/report', '设备接入'],
  ['iot.command.dispatch', '设备指令下发', 'POST', '/v1/iot/commands', '设备接入'],
  ['iot.device.diagnose', '设备在线诊断', 'GET', '/v1/iot/devices/{id}/diagnose', '设备接入'],
  ['iot.firmware.upgrade', '设备固件升级', 'POST', '/v1/iot/firmware/upgrade', '设备影子'],
  ['iot.group.list', '设备分组查询', 'GET', '/v1/iot/groups', '设备影子'],
]

const tradeDraftSeeds: [string, string, string, string, string][] = [
  ['trade.reconcile.batch', '批量订单对账', 'POST', '/v1/trade/reconcile', '对账结算'],
  ['trade.payment.query', '订单支付查询', 'GET', '/v1/trade/payments/{orderId}', '交易订单'],
  ['trade.refund.apply', '订单退款申请', 'POST', '/v1/trade/refunds', '交易订单'],
  ['trade.refund.status', '退款进度查询', 'GET', '/v1/trade/refunds/{refundId}', '交易订单'],
  ['trade.settlement.query', '结算单查询', 'GET', '/v1/trade/settlements/{id}', '对账结算'],
  ['trade.settlement.export', '结算明细导出', 'POST', '/v1/trade/settlements/export', '对账结算'],
  ['trade.transaction.list', '交易流水查询', 'GET', '/v1/trade/transactions', '交易订单'],
  ['trade.order.cancel', '订单取消', 'POST', '/v1/trade/orders/{orderId}/cancel', '交易订单'],
  ['trade.billing.query', '账单出账查询', 'GET', '/v1/trade/bills', '对账结算'],
  ['trade.invoice.query', '发票信息查询', 'GET', '/v1/trade/invoices/{id}', '对账结算'],
  ['trade.merchant.balance', '商户余额查询', 'GET', '/v1/trade/merchants/balance', '对账结算'],
  ['trade.risk.check', '交易风控校验', 'POST', '/v1/trade/risk/check', '交易订单'],
  ['trade.reconcile.confirm', '对账差异确认', 'POST', '/v1/trade/reconcile/confirm', '对账结算'],
]

const draftApis: Capability[] = [
  ...iotDraftSeeds.map(([code, name, method, path, group], i) => ({
    id: 'api-d-iot-' + i,
    code,
    name,
    version: 'v1',
    method,
    path,
    provider: '物联网平台',
    group,
    backend: '未接入',
    approval: '需审批',
    status: '草稿',
    apps: '0',
    updated: '2026-12-20',
    desc: '物联网平台草稿能力，等待补充后端契约与样例数据。',
  })),
  ...tradeDraftSeeds.map(([code, name, method, path, group], i) => ({
    id: 'api-d-trade-' + i,
    code,
    name,
    version: 'v1',
    method,
    path,
    provider: '通用交易平台',
    group,
    backend: '未接入',
    approval: '需审批',
    status: '草稿',
    apps: '0',
    updated: '2026-12-20',
    desc: '通用交易平台草稿能力，等待补充后端契约与样例数据。',
  })),
]

export const apiRows: Capability[] = [...publishedApis, ...draftApis]

export const eventRows: Capability[] = [
  {
    id: 'ev-1',
    code: 'iot.vehicle.changed',
    name: '车辆状态变更',
    version: 'v1',
    method: '',
    path: '',
    delivery: '实时推送',
    provider: '物联网平台',
    group: '车辆事件',
    backend: '已接入',
    approval: '需审批',
    status: '已发布',
    apps: '1',
    updated: '2026-12-19',
    desc: '车辆状态字段发生变化时触发，包含车辆编号与变更摘要。',
  },
  {
    id: 'ev-2',
    code: 'iot.device.offline',
    name: '设备离线告警',
    version: 'v1',
    method: '',
    path: '',
    delivery: '实时推送',
    provider: '物联网平台',
    group: '设备事件',
    backend: '已接入',
    approval: '需审批',
    status: '已发布',
    apps: '1',
    updated: '2026-12-19',
    desc: '设备心跳中断超过阈值时触发，推送离线设备与最近在线时间。',
  },
  {
    id: 'ev-3',
    code: 'approval.todo.created',
    name: '审批待办到达',
    version: 'v1',
    method: '',
    path: '',
    delivery: '站内推送',
    provider: '审批中心',
    group: '流程事件',
    backend: '未接入',
    approval: '需审批',
    status: '草稿',
    apps: '0',
    updated: '2026-12-20',
    desc: '审批单产生新待办时触发，通知指定成员处理。',
  },
]

export const providerList = [
  '全部提供方',
  '审批中心',
  '企业身份服务',
  '物联网平台',
  '消息中心',
  '实时网关',
  '通用交易平台',
]

export const statusList = ['全部', '已发布', '已废弃', '草稿', '已下线']

export function stateClass(status: string) {
  if (status === '已发布') return 'ok'
  if (status === '草稿') return 'draft'
  if (status === '已废弃') return 'danger'
  return 'off'
}

export function ContractDrawer({
  picked,
  onClose,
}: {
  picked: Capability | null
  onClose: () => void
}) {
  const { compact, go } = useHH()
  const contract = picked
    ? JSON.stringify(
        {
          capability: picked.name,
          code: picked.code,
          version: picked.version,
          provider: picked.provider,
          endpoint: picked.method ? picked.method + ' ' + picked.path : picked.delivery || '事件订阅',
          request: { example: { enterprise: 'yizhuang-cloud', payload: {} } },
          response: { code: 0, message: 'ok', data: {} },
        },
        null,
        2,
      )
    : ''
  const items = picked
    ? [
        { label: '能力名称', children: picked.name + ' ' + picked.version },
        { label: '能力标识', children: picked.code },
        { label: '提供方', children: picked.provider },
        { label: '分组', children: picked.group },
        {
          label: picked.method ? '请求' : '投递方式',
          children: picked.method ? picked.method + ' ' + picked.path : picked.delivery || '事件订阅',
        },
        { label: '后端接入', children: <Tag>{picked.backend}</Tag> },
        { label: '审批要求', children: picked.approval },
        {
          label: '发布状态',
          children: <Tag color={picked.status === '已发布' ? 'success' : picked.status === '草稿' ? 'warning' : 'default'}>{picked.status}</Tag>,
        },
        { label: '更新日期', children: picked.updated },
        { label: '能力说明', children: picked.desc },
      ]
    : []
  return (
    <Drawer
      title={picked ? picked.name + ' ' + picked.version : '能力契约'}
      open={!!picked}
      size={compact ? '100%' : 600}
      onClose={onClose}
      extra={
        <Button type="primary" onClick={() => go('/open/approvals')}>
          去审批中心
        </Button>
      }
    >
      {picked && (
        <div className="hh-stack">
          <Descriptions column={1} items={items} />
          <pre className="console-code">{contract}</pre>
          <Alert
            type="info"
            showIcon
            title="契约示例为原型演示数据，提交审批后可查看后端接入方返回的真实字段。"
          />
        </div>
      )}
    </Drawer>
  )
}
