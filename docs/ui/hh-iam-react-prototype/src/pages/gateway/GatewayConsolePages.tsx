import { Tag } from 'antd'
import { now } from '../../config/mockData'
import { ConsolePage, type ConsoleSpec } from '../consoleKit'

/* ------------------------------ 告警中心 ------------------------------ */

const alertsSpec: ConsoleSpec = {
  desc: '查看并处理实时网关的告警事件',
  fields: ['告警编号', '级别', '对象', '内容', '状态', '触发时间'],
  filterField: '状态',
  initial: [
    { 告警编号: 'AL-301', 级别: '严重', 对象: 'edge-02', 内容: '节点心跳超时', 状态: '触发中', 触发时间: '12-28 14:05' },
    { 告警编号: 'AL-300', 级别: '警告', 对象: '消息服务', 内容: '投递延迟超过 500 ms', 状态: '已确认', 触发时间: '12-28 13:42' },
    { 告警编号: 'AL-299', 级别: '提示', 对象: 'gateway-node-1', 内容: '堆内存超过 20%', 状态: '已恢复', 触发时间: '12-28 12:18' },
    { 告警编号: 'AL-298', 级别: '警告', 对象: 'edge-03', 内容: '灰度实例连接数偏高', 状态: '已恢复', 触发时间: '12-28 11:05' },
  ],
  renders: {
    级别: (r) => (
      <Tag color={r.级别 === '严重' ? 'error' : r.级别 === '警告' ? 'warning' : 'default'}>
        {r.级别}
      </Tag>
    ),
  },
  stats: (rows) => [
    ['触发中', rows.filter((r) => r.状态 === '触发中').length],
    ['已确认', rows.filter((r) => r.状态 === '已确认').length],
    ['已恢复', rows.filter((r) => r.状态 === '已恢复').length],
    ['今日告警', rows.length],
  ],
  actions: [
    {
      label: '确认',
      when: (r) => r.状态 === '触发中',
      apply: (r) => {
        r.状态 = '已确认'
      },
    },
    {
      label: '恢复',
      when: (r) => r.状态 !== '已恢复',
      apply: (r) => {
        r.状态 = '已恢复'
      },
    },
  ],
}

export function GatewayAlerts() {
  return <ConsolePage spec={alertsSpec} />
}

/* ------------------------------ 在线连接 ------------------------------ */

const connectionsSpec: ConsoleSpec = {
  desc: '查看当前接入实时网关的客户端连接，可主动断开异常连接',
  fields: ['连接编号', '客户端', '节点', '协议', '已订阅主题', '建立时间', '状态'],
  filterField: '状态',
  initial: [
    { 连接编号: 'C-8001', 客户端: '接入方 A', 节点: 'gateway-node-1', 协议: 'MQTT 5.0', 已订阅主题: 'vehicle/state/#', 建立时间: '12-28 14:02', 状态: '在线' },
    { 连接编号: 'C-8002', 客户端: '接入方 B', 节点: 'gateway-node-1', 协议: 'MQTT 5.0', 已订阅主题: 'notice/events', 建立时间: '12-28 13:55', 状态: '在线' },
    { 连接编号: 'C-8003', 客户端: '审批平台', 节点: 'gateway-node-2', 协议: 'WebSocket', 已订阅主题: 'workflow/todo', 建立时间: '12-28 13:40', 状态: '在线' },
    { 连接编号: 'C-8004', 客户端: '任务中心', 节点: 'gateway-node-2', 协议: 'WebSocket', 已订阅主题: 'jobs/status', 建立时间: '12-28 13:20', 状态: '在线' },
    { 连接编号: 'C-8005', 客户端: '接入方 A', 节点: 'gateway-node-2', 协议: 'MQTT 5.0', 已订阅主题: 'vehicle/state/#', 建立时间: '12-28 11:08', 状态: '已断开' },
  ],
  stats: (rows) => {
    const online = rows.filter((r) => r.状态 === '在线')
    return [
      ['在线连接', online.length],
      ['已断开', rows.filter((r) => r.状态 === '已断开').length],
      ['在线节点', new Set(online.map((r) => r.节点)).size],
      ['最大连接容量', '50,000'],
    ]
  },
  actions: [
    {
      label: '断开',
      danger: true,
      when: (r) => r.状态 === '在线',
      apply: (r) => {
        r.状态 = '已断开'
      },
    },
  ],
  note: '在线连接断开后客户端会按重连策略重新接入，重连期间的投递会进入重试队列。',
}

export function GatewayConnections() {
  return <ConsolePage spec={connectionsSpec} />
}

/* ------------------------------ 消息观测 ------------------------------ */

const messagesSpec: ConsoleSpec = {
  desc: '按主题观察消息速率、投递延迟与积压情况',
  fields: ['主题', '生产者', '订阅者', '消息速率', '投递延迟', '积压', '状态'],
  filterField: '状态',
  initial: [
    { 主题: 'vehicle/state', 生产者: '接入方 A', 订阅者: '接入方 B', 消息速率: '120 条/秒', 投递延迟: '32 ms', 积压: '0', 状态: '正常' },
    { 主题: 'notice/events', 生产者: '审批平台', 订阅者: '消息中心', 消息速率: '85 条/秒', 投递延迟: '48 ms', 积压: '2', 状态: '正常' },
    { 主题: 'workflow/todo', 生产者: '审批平台', 订阅者: '审批平台', 消息速率: '64 条/秒', 投递延迟: '26 ms', 积压: '0', 状态: '正常' },
    { 主题: 'jobs/status', 生产者: '任务中心', 订阅者: '任务中心', 消息速率: '58 条/秒', 投递延迟: '92 ms', 积压: '14', 状态: '延迟偏高' },
  ],
  stats: (rows) => [
    ['主题数', rows.length],
    ['总速率', '327 条/秒'],
    ['平均延迟', '49 ms'],
    ['积压消息', rows.reduce((n, r) => n + Number(r.积压 || 0), 0)],
  ],
  actions: [
    {
      label: '清理积压',
      when: (r) => r.积压 !== '0',
      apply: (r) => {
        r.积压 = '0'
        r.状态 = '正常'
      },
    },
  ],
}

export function GatewayMessages() {
  return <ConsolePage spec={messagesSpec} />
}

/* ------------------------------ 连接历史 ------------------------------ */

const historySpec: ConsoleSpec = {
  desc: '查询客户端历史连接记录，保留最近 30 天',
  fields: ['连接编号', '客户端', '节点', '建立时间', '断开时间', '时长', '断开原因'],
  filterField: '断开原因',
  initial: [
    { 连接编号: 'C-8005', 客户端: '接入方 A', 节点: 'gateway-node-2', 建立时间: '12-28 11:08', 断开时间: '12-28 13:20', 时长: '2 小时 12 分', 断开原因: '客户端主动断开' },
    { 连接编号: 'C-7998', 客户端: '任务中心', 节点: 'gateway-node-1', 建立时间: '12-28 09:15', 断开时间: '12-28 10:02', 时长: '47 分', 断开原因: '心跳超时' },
    { 连接编号: 'C-7990', 客户端: '接入方 B', 节点: 'gateway-node-2', 建立时间: '12-27 22:10', 断开时间: '12-28 08:30', 时长: '10 小时 20 分', 断开原因: '服务重启' },
  ],
  stats: (rows) => [
    ['历史连接', rows.length],
    ['今日连接', rows.filter((r) => r.建立时间.startsWith('12-28')).length],
    ['异常断开', rows.filter((r) => r.断开原因 !== '客户端主动断开').length],
    ['最长时长', '10 小时 20 分'],
  ],
  actions: [],
}

export function GatewayConnectionHistory() {
  return <ConsolePage spec={historySpec} />
}

/* ------------------------------ 异常投递 ------------------------------ */

const gatewayDeadSpec: ConsoleSpec = {
  desc: '投递失败的消息进入异常队列，可重新投递或忽略',
  fields: ['消息编号', '客户端', '主题', '失败原因', '重试次数', '状态', '时间'],
  filterField: '状态',
  initial: [
    { 消息编号: 'MSG-20261228-0008', 客户端: '接入方 A', 主题: 'vehicle/state', 失败原因: '客户端连接已断开', 重试次数: '2', 状态: '待处理', 时间: '12-28 14:10' },
    { 消息编号: 'MSG-20261228-0006', 客户端: '任务中心', 主题: 'jobs/status', 失败原因: '订阅队列已满', 重试次数: '1', 状态: '待处理', 时间: '12-28 13:48' },
    { 消息编号: 'MSG-20261228-0003', 客户端: '接入方 B', 主题: 'notice/events', 失败原因: '主题无订阅者', 重试次数: '0', 状态: '已处理', 时间: '12-28 12:30' },
  ],
  stats: (rows) => [
    ['待处理', rows.filter((r) => r.状态 === '待处理').length],
    ['已处理', rows.filter((r) => r.状态 === '已处理').length],
    ['已忽略', rows.filter((r) => r.状态 === '已忽略').length],
    ['异常总数', rows.length],
  ],
  actions: [
    {
      label: '重新投递',
      when: (r) => r.状态 === '待处理',
      apply: (r) => {
        r.状态 = '已处理'
        r.重试次数 = String(Number(r.重试次数) + 1)
        r.时间 = now().slice(5, 16)
      },
    },
    {
      label: '忽略',
      danger: true,
      when: (r) => r.状态 === '待处理',
      apply: (r) => {
        r.状态 = '已忽略'
      },
    },
  ],
  note: '重新投递会按原服务质量重新下发一次；超过 3 次仍失败的消息将保留在此处等待人工处理。',
}

export function GatewayDeadLetters() {
  return <ConsolePage spec={gatewayDeadSpec} />
}

/* ------------------------------ 业务接入目录 ------------------------------ */

const directorySpec: ConsoleSpec = {
  desc: '维护业务系统的接入登记、接入节点、主题前缀与认证方式',
  fields: ['业务名称', '业务标识', '接入节点', '主题前缀', '认证方式', '状态'],
  filterField: '状态',
  initial: [
    { 业务名称: '接入方 A', 业务标识: 'app-a', 接入节点: 'gateway-node-1', 主题前缀: 'vehicle/', 认证方式: '签名密钥', 状态: '启用' },
    { 业务名称: '接入方 B', 业务标识: 'app-b', 接入节点: 'gateway-node-2', 主题前缀: 'notice/', 认证方式: '签名密钥', 状态: '启用' },
    { 业务名称: '审批平台', 业务标识: 'approval', 接入节点: 'gateway-node-1', 主题前缀: 'workflow/', 认证方式: '服务身份', 状态: '启用' },
    { 业务名称: '任务中心', 业务标识: 'task-worker', 接入节点: 'gateway-node-2', 主题前缀: 'jobs/', 认证方式: '服务身份', 状态: '停用' },
  ],
  stats: (rows) => [
    ['接入业务', rows.length],
    ['启用', rows.filter((r) => r.状态 === '启用').length],
    ['停用', rows.filter((r) => r.状态 === '停用').length],
    ['接入节点', new Set(rows.map((r) => r.接入节点)).size],
  ],
  actions: [
    {
      label: (r) => (r.状态 === '启用' ? '停用' : '启用'),
      apply: (r) => {
        r.状态 = r.状态 === '启用' ? '停用' : '启用'
      },
    },
  ],
  add: {
    label: '新增接入',
    fields: ['业务名称', '业务标识', '接入节点', '主题前缀', '认证方式', '状态'],
    choices: {
      接入节点: ['gateway-node-1', 'gateway-node-2'],
      认证方式: ['签名密钥', '服务身份'],
      状态: ['启用', '停用'],
    },
    defaults: {
      业务名称: '',
      业务标识: '',
      接入节点: 'gateway-node-1',
      主题前缀: '',
      认证方式: '签名密钥',
      状态: '启用',
    },
  },
}

export function GatewayDirectory() {
  return <ConsolePage spec={directorySpec} />
}

/* ------------------------------ 通信策略 ------------------------------ */

const policySpec: ConsoleSpec = {
  desc: '配置业务接入的心跳超时、最大连接数与默认服务质量',
  fields: ['策略', '对象', '心跳超时', '最大连接数', '默认 QoS', '状态'],
  filterField: '状态',
  initial: [
    { 策略: '默认通信策略', 对象: '全部业务', 心跳超时: '60 秒', 最大连接数: '500', '默认 QoS': 'QoS 1', 状态: '启用' },
    { 策略: '高可靠策略', 对象: '接入方 A', 心跳超时: '30 秒', 最大连接数: '200', '默认 QoS': 'QoS 2', 状态: '启用' },
    { 策略: '低频策略', 对象: '任务中心', 心跳超时: '120 秒', 最大连接数: '100', '默认 QoS': 'QoS 0', 状态: '停用' },
  ],
  stats: (rows) => [
    ['策略总数', rows.length],
    ['启用', rows.filter((r) => r.状态 === '启用').length],
    ['停用', rows.filter((r) => r.状态 === '停用').length],
    ['适用对象', rows.length],
  ],
  actions: [
    {
      label: (r) => (r.状态 === '启用' ? '停用' : '启用'),
      apply: (r) => {
        r.状态 = r.状态 === '启用' ? '停用' : '启用'
      },
    },
  ],
  add: {
    label: '新增策略',
    fields: ['策略', '对象', '心跳超时', '最大连接数', '默认 QoS', '状态'],
    choices: {
      心跳超时: ['30 秒', '60 秒', '120 秒'],
      '默认 QoS': ['QoS 0', 'QoS 1', 'QoS 2'],
      状态: ['启用', '停用'],
    },
    defaults: {
      策略: '',
      对象: '',
      心跳超时: '60 秒',
      最大连接数: '100',
      '默认 QoS': 'QoS 1',
      状态: '启用',
    },
  },
}

export function GatewayPolicy() {
  return <ConsolePage spec={policySpec} />
}
