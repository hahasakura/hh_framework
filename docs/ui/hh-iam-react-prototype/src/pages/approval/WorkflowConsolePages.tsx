import { ConsolePage, type ConsoleSpec } from '../consoleKit'
import { now } from '../../config/mockData'

export function WorkflowChannels() {
  const spec: ConsoleSpec = {
    desc: '管理审批通知与回调通道，保障待办及时送达',
    fields: ['通道名称', '通道类型', '回调地址', '适用应用', '成功率', '状态', '更新时间'],
    initial: [
      {
        通道名称: '待办 Webhook',
        通道类型: 'Webhook',
        回调地址: 'https://app-a.example.test/hooks/approval',
        适用应用: '接入方 A',
        成功率: '99.6%',
        状态: '启用',
        更新时间: '12-28 09:10',
      },
      {
        通道名称: '审批结果消息队列',
        通道类型: '消息队列',
        回调地址: 'topic://approval.result',
        适用应用: '审批平台',
        成功率: '99.9%',
        状态: '启用',
        更新时间: '12-27 15:40',
      },
      {
        通道名称: '站内信通知',
        通道类型: '站内信',
        回调地址: 'internal://message-center/notice',
        适用应用: '全部应用',
        成功率: '100%',
        状态: '启用',
        更新时间: '12-26 11:20',
      },
      {
        通道名称: '旧版邮件通道',
        通道类型: 'Webhook',
        回调地址: 'https://legacy.example.test/mail-hook',
        适用应用: '接入方 B',
        成功率: '—',
        状态: '停用',
        更新时间: '12-18 10:00',
      },
    ],
    filterField: '状态',
    add: {
      label: '新增通道',
      fields: ['通道名称', '通道类型', '回调地址', '适用应用'],
      choices: {
        通道类型: ['Webhook', '消息队列', '站内信'],
        适用应用: ['接入方 A', '接入方 B', '审批平台', '全部应用'],
      },
      defaults: { 成功率: '—', 状态: '启用', 更新时间: now().slice(5, 16) },
    },
    actions: [
      {
        label: '停用',
        when: (row) => row.状态 === '启用',
        apply: (row) => {
          row.状态 = '停用'
          row.更新时间 = now().slice(5, 16)
        },
      },
      {
        label: '启用',
        when: (row) => row.状态 === '停用',
        apply: (row) => {
          row.状态 = '启用'
          row.更新时间 = now().slice(5, 16)
        },
      },
    ],
  }
  return <ConsolePage spec={spec} />
}

export function WorkflowBindings() {
  const spec: ConsoleSpec = {
    desc: '维护业务账号与审批平台账号的绑定关系',
    fields: ['业务账号', '审批平台账号', '所属应用', '绑定角色', '绑定时间', '状态'],
    initial: [
      {
        业务账号: 'zhang.wei',
        审批平台账号: '周宁',
        所属应用: '接入方 A',
        绑定角色: '申请人',
        绑定时间: '12-28 09:20',
        状态: '已绑定',
      },
      {
        业务账号: 'su.hang',
        审批平台账号: '苏杭',
        所属应用: '接入方 A',
        绑定角色: '审批人',
        绑定时间: '12-27 14:10',
        状态: '已绑定',
      },
      {
        业务账号: 'lin.xiao',
        审批平台账号: '林晓',
        所属应用: '接入方 A',
        绑定角色: '管理员',
        绑定时间: '12-26 10:05',
        状态: '已绑定',
      },
      {
        业务账号: 'shen.he',
        审批平台账号: '沈禾',
        所属应用: '接入方 B',
        绑定角色: '申请人',
        绑定时间: '12-20 16:30',
        状态: '已解绑',
      },
    ],
    filterField: '状态',
    add: {
      label: '新增绑定',
      fields: ['业务账号', '审批平台账号', '所属应用', '绑定角色'],
      choices: {
        所属应用: ['接入方 A', '接入方 B'],
        绑定角色: ['申请人', '审批人', '管理员'],
      },
      defaults: { 绑定时间: now().slice(5, 16), 状态: '已绑定' },
    },
    actions: [
      {
        label: '解绑',
        when: (row) => row.状态 === '已绑定',
        apply: (row) => {
          row.状态 = '已解绑'
        },
      },
      {
        label: '重新绑定',
        when: (row) => row.状态 === '已解绑',
        apply: (row) => {
          row.状态 = '已绑定'
          row.绑定时间 = now().slice(5, 16)
        },
      },
    ],
    note: '解绑后该业务账号无法发起或处理审批，重新绑定后恢复。',
  }
  return <ConsolePage spec={spec} />
}

export function WorkflowApps() {
  const spec: ConsoleSpec = {
    desc: '管理接入审批平台的业务应用与调用凭据',
    fields: ['应用名称', '应用标识', '接入方式', '回调地址', '负责人', '状态', '接入时间'],
    initial: [
      {
        应用名称: '接入方 A 工作台',
        应用标识: 'app-a',
        接入方式: 'OAuth 2.0',
        回调地址: 'https://app-a.example.test/callback',
        负责人: '周宁',
        状态: '启用',
        接入时间: '12-20 10:00',
      },
      {
        应用名称: '接入方 B 工作台',
        应用标识: 'app-b',
        接入方式: 'OAuth 2.0',
        回调地址: 'https://app-b.example.test/callback',
        负责人: '沈禾',
        状态: '启用',
        接入时间: '12-21 14:30',
      },
      {
        应用名称: '消息中心',
        应用标识: 'message-center',
        接入方式: 'OpenAPI',
        回调地址: 'https://msg.example.test/approval/callback',
        负责人: '顾清',
        状态: '启用',
        接入时间: '12-22 09:15',
      },
      {
        应用名称: '旧版报表工具',
        应用标识: 'legacy-report',
        接入方式: 'Webhook',
        回调地址: 'https://report.example.test/hook',
        负责人: '许远',
        状态: '停用',
        接入时间: '12-05 16:40',
      },
    ],
    filterField: '状态',
    add: {
      label: '接入应用',
      fields: ['应用名称', '应用标识', '接入方式', '回调地址', '负责人'],
      choices: { 接入方式: ['OAuth 2.0', 'OpenAPI', 'Webhook'] },
      defaults: { 状态: '启用', 接入时间: now().slice(5, 16) },
    },
    actions: [
      {
        label: '停用',
        when: (row) => row.状态 === '启用',
        apply: (row) => {
          row.状态 = '停用'
        },
      },
      {
        label: '启用',
        when: (row) => row.状态 === '停用',
        apply: (row) => {
          row.状态 = '启用'
        },
      },
    ],
  }
  return <ConsolePage spec={spec} />
}

export function WorkflowEvents() {
  const spec: ConsoleSpec = {
    desc: '订阅和监控审批平台事件推送',
    fields: ['事件名称', '事件标识', '事件类型', '推送方式', '订阅应用', '成功率', '状态'],
    initial: [
      {
        事件名称: '审批待办到达',
        事件标识: 'workflow.todo.created',
        事件类型: '待办事件',
        推送方式: '实时推送',
        订阅应用: '消息中心',
        成功率: '99.8%',
        状态: '正常',
      },
      {
        事件名称: '审批通过',
        事件标识: 'workflow.instance.approved',
        事件类型: '结果事件',
        推送方式: 'Webhook',
        订阅应用: '接入方 A',
        成功率: '99.5%',
        状态: '正常',
      },
      {
        事件名称: '审批驳回',
        事件标识: 'workflow.instance.rejected',
        事件类型: '结果事件',
        推送方式: 'Webhook',
        订阅应用: '接入方 A',
        成功率: '99.2%',
        状态: '正常',
      },
      {
        事件名称: '审批单撤回',
        事件标识: 'workflow.instance.withdrawn',
        事件类型: '流程事件',
        推送方式: '消息队列',
        订阅应用: '审批平台',
        成功率: '—',
        状态: '正常',
      },
      {
        事件名称: '旧版审批通知',
        事件标识: 'workflow.legacy.notify',
        事件类型: '通知事件',
        推送方式: 'Webhook',
        订阅应用: '接入方 B',
        成功率: '86.4%',
        状态: '推送失败',
      },
    ],
    filterField: '状态',
    stats: (rows) => [
      ['事件订阅', rows.length],
      ['正常推送', rows.filter((r) => r.状态 === '正常').length],
      ['推送失败', rows.filter((r) => r.状态 === '推送失败').length],
      ['今日触发', '1,286'],
    ],
    actions: [
      {
        label: '重试',
        when: (row) => row.状态 === '推送失败',
        apply: (row) => {
          row.状态 = '正常'
          row.成功率 = '98.5%'
        },
      },
      {
        label: '停用',
        when: (row) => row.状态 === '正常',
        apply: (row) => {
          row.状态 = '已停用'
        },
      },
      {
        label: '启用',
        when: (row) => row.状态 === '已停用',
        apply: (row) => {
          row.状态 = '正常'
        },
      },
    ],
    note: '推送失败的事件会保留 24 小时，可在列表中手动重试。',
  }
  return <ConsolePage spec={spec} />
}
