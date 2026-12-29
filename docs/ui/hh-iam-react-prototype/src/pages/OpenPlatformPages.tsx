import { useState, type ReactElement } from 'react'
import {
  Button,
  Card,
  Input,
  Select,
  Tag,
  Empty,
} from 'antd'
import { DownloadOutlined, InboxOutlined } from '@ant-design/icons'
import { Heading, useHH } from '../shell/context'
import { now } from '../config/mockData'
import { ConsolePage, type ConsoleSpec } from './consoleKit'
import {
  OpenBills,
  OpenCatalog,
  OpenMetering,
  OpenProviders,
  OpenOverview,
  OpenSettlements,
  OpenServiceAssurance,
  OpenAnnouncements,
  OpenPartnerTickets,
  OpenEcology,
  OpenReleases,
  OpenReconciliation,
  OpenOpsAlerts,
  OpenTraffic,
} from './open-directory'

/* ------------------------------ 运营 · 审批中心 ------------------------------ */

const approvalsSpec: ConsoleSpec = {
  desc: '处理能力开通、应用接入和套餐变更等开放平台申请',
  fields: ['申请编号', '申请类型', '申请人', '对象', '提交时间', '状态'],
  filterField: '状态',
  initial: [
    { 申请编号: 'OA-1008', 申请类型: '能力开通', 申请人: '陈序', 对象: '车辆状态查询 v1', 提交时间: '12-28 10:20', 状态: '待审批' },
    { 申请编号: 'OA-1007', 申请类型: '应用接入', 申请人: '周宁', 对象: '接入方 A', 提交时间: '12-28 09:45', 状态: '待审批' },
    { 申请编号: 'OA-1006', 申请类型: '套餐变更', 申请人: '沈禾', 对象: '商业套餐 · 标准版', 提交时间: '12-27 16:20', 状态: '已通过' },
    { 申请编号: 'OA-1005', 申请类型: '能力下线', 申请人: '顾清', 对象: '旧版位置接口', 提交时间: '12-27 14:05', 状态: '已驳回' },
  ],
  stats: (rows) => [
    ['待审批', rows.filter((r) => r.状态 === '待审批').length],
    ['已通过', rows.filter((r) => r.状态 === '已通过').length],
    ['已驳回', rows.filter((r) => r.状态 === '已驳回').length],
    ['今日提交', rows.filter((r) => r.提交时间.startsWith('12-28')).length],
  ],
  actions: [
    {
      label: '通过',
      when: (r) => r.状态 === '待审批',
      apply: (r) => {
        r.状态 = '已通过'
      },
    },
    {
      label: '驳回',
      danger: true,
      when: (r) => r.状态 === '待审批',
      apply: (r) => {
        r.状态 = '已驳回'
      },
    },
  ],
  note: '审批结论会立即生效并通知申请人；同一申请驳回后需重新提交。',
}
export function OpenApprovals() {
  return <ConsolePage spec={approvalsSpec} />
}

/* ------------------------------ 运营 · 企业 ------------------------------ */

const enterpriseTabs = [
  ['全部', 0],
  ['已入驻', 0],
  ['待审核', 0],
  ['待激活', 0],
  ['已驳回', 0],
  ['已冻结', 0],
] as const

export function OpenEnterprises() {
  const { go, message } = useHH()
  const [tab, pick] = useState<string>('全部')
  const [industry, setIndustry] = useState('全部行业')
  const [query, search] = useState('')
  const [appliedQuery, applyQuery] = useState('')
  const clear = () => {
    pick('全部')
    setIndustry('全部行业')
    search('')
    applyQuery('')
  }
  return (
    <>
      <Heading
        extra={
          <>
            <Button onClick={() => go('/open/accounts')}>企业账号</Button>
            <Button icon={<DownloadOutlined />} onClick={() => message.success('已导出当前筛选结果（0 条）')}>
              导出
            </Button>
          </>
        }
      />
      <Card variant="borderless" className="open-enterprise-filter">
        <div className="open-ent-tabs">
          {enterpriseTabs.map(([label, count]) => (
            <button
              key={label}
              type="button"
              className={tab === label ? 'active' : ''}
              onClick={() => pick(label)}
            >
              {label} <span>{count}</span>
            </button>
          ))}
        </div>
        <Select
          value={industry}
          onChange={setIndustry}
          options={['全部行业', '车路协同', '智慧食堂', '视频监控', '其他'].map((v) => ({ label: v, value: v }))}
        />
        <Input.Search
          allowClear
          value={query}
          onChange={(e) => search(e.target.value)}
          onSearch={(v) => applyQuery(v)}
          placeholder="企业名称、邮箱域名、信用代码"
        />
      </Card>
      <Card variant="borderless" className="open-empty-card">
        <Empty
          image={<InboxOutlined className="open-empty-icon" />}
          description={
            <span className="open-empty-copy">
              <b>没有符合条件的企业</b>
              <small>
                {tab !== '全部' || industry !== '全部行业' || appliedQuery
                  ? '当前筛选条件下暂无企业，请调整筛选条件后重试。'
                  : '暂未入驻企业，收到入驻申请后会展示在这里。'}
              </small>
            </span>
          }
        >
          <Button onClick={clear}>清除筛选</Button>
        </Empty>
      </Card>
    </>
  )
}

/* ------------------------------ 运营 · 企业账号 ------------------------------ */

const accountsSpec: ConsoleSpec = {
  desc: '查看各企业下的开放平台账号，支持锁定与解锁',
  fields: ['账号', '姓名', '所属企业', '角色', '状态', '最近登录'],
  filterField: '状态',
  initial: [
    { 账号: 'chen.xu', 姓名: '陈序', 所属企业: '亦庄车路协同云控平台', 角色: '企业管理员', 状态: '启用', 最近登录: '12-28 14:05' },
    { 账号: 'lin.xiao', 姓名: '林晓', 所属企业: '禾味智慧食堂', 角色: '企业管理员', 状态: '启用', 最近登录: '12-28 13:50' },
    { 账号: 'zhou.ning', 姓名: '周宁', 所属企业: '云枢视频监控平台', 角色: '普通成员', 状态: '启用', 最近登录: '12-28 11:20' },
    { 账号: 'su.hang', 姓名: '苏杭', 所属企业: '测试企业丙', 角色: '企业管理员', 状态: '已锁定', 最近登录: '12-26 09:10' },
  ],
  stats: (rows) => [
    ['账号总数', rows.length],
    ['启用', rows.filter((r) => r.状态 === '启用').length],
    ['已锁定', rows.filter((r) => r.状态 === '已锁定').length],
    ['所属企业', new Set(rows.map((r) => r.所属企业)).size],
  ],
  actions: [
    {
      label: '锁定',
      danger: true,
      when: (r) => r.状态 === '启用',
      apply: (r) => {
        r.状态 = '已锁定'
      },
    },
    {
      label: '解锁',
      when: (r) => r.状态 === '已锁定',
      apply: (r) => {
        r.状态 = '启用'
      },
    },
  ],
  renders: {
    状态: (r) => <Tag color={r.状态 === '启用' ? 'success' : r.状态 === '已锁定' ? 'warning' : 'default'}>{r.状态}</Tag>,
  },
}
export function OpenAccounts() {
  return <ConsolePage spec={accountsSpec} />
}

/* ------------------------------ 运营 · 合作伙伴 ------------------------------ */

const partnersSpec: ConsoleSpec = {
  desc: '管理渠道、技术与数据合作伙伴及对接的能力范围',
  fields: ['合作伙伴', '类型', '对接能力', '状态', '合作开始'],
  filterField: '状态',
  initial: [
    { 合作伙伴: '车路协同生态联盟', 类型: '渠道伙伴', 对接能力: '车辆状态查询等 4 项', 状态: '合作中', 合作开始: '2026-09-01' },
    { 合作伙伴: '禾味科技', 类型: '技术伙伴', 对接能力: '身份核验', 状态: '合作中', 合作开始: '2026-10-15' },
    { 合作伙伴: '云枢数据', 类型: '数据伙伴', 对接能力: '位置数据推送', 状态: '已暂停', 合作开始: '2026-12-01' },
  ],
  stats: (rows) => [
    ['合作伙伴', rows.length],
    ['合作中', rows.filter((r) => r.状态 === '合作中').length],
    ['已暂停', rows.filter((r) => r.状态 === '已暂停').length],
    ['对接能力', '6 项'],
  ],
  actions: [
    {
      label: (r) => (r.状态 === '合作中' ? '暂停合作' : '恢复合作'),
      apply: (r) => {
        r.状态 = r.状态 === '合作中' ? '已暂停' : '合作中'
      },
    },
  ],
  renders: {
    状态: (r) => <Tag color={r.状态 === '合作中' ? 'success' : 'warning'}>{r.状态}</Tag>,
  },
}
export function OpenPartners() {
  return <ConsolePage spec={partnersSpec} />
}

/* ------------------------------ 运营 · 应用 ------------------------------ */

const appsSpec: ConsoleSpec = {
  desc: '管理企业接入开放平台的应用及开通的能力',
  fields: ['应用名称', '客户端标识', '所属企业', '开通能力', '状态', '创建时间'],
  filterField: '状态',
  initial: [
    { 应用名称: '亦庄云控工作台', 客户端标识: 'yz-console', 所属企业: '亦庄车路协同云控平台', 开通能力: '4', 状态: '启用', 创建时间: '2026-11-20' },
    { 应用名称: '禾味食堂收银台', 客户端标识: 'canteen-pos', 所属企业: '禾味智慧食堂', 开通能力: '2', 状态: '启用', 创建时间: '2026-12-03' },
    { 应用名称: '云枢视频管理端', 客户端标识: 'traffic-video', 所属企业: '云枢视频监控平台', 开通能力: '1', 状态: '启用', 创建时间: '2026-12-12' },
    { 应用名称: '测试应用', 客户端标识: 'sandbox-app', 所属企业: '测试企业丙', 开通能力: '0', 状态: '停用', 创建时间: '2026-12-20' },
  ],
  stats: (rows) => [
    ['应用总数', rows.length],
    ['启用', rows.filter((r) => r.状态 === '启用').length],
    ['已停用', rows.filter((r) => r.状态 !== '启用').length],
    ['已开通能力', rows.reduce((n, r) => n + Number(r.开通能力 || 0), 0)],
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
    label: '新增应用',
    fields: ['应用名称', '客户端标识', '所属企业', '开通能力', '状态'],
    choices: {
      所属企业: ['亦庄车路协同云控平台', '禾味智慧食堂', '云枢视频监控平台', '测试企业丙'],
      状态: ['启用', '停用'],
    },
    defaults: { 应用名称: '', 客户端标识: '', 所属企业: '亦庄车路协同云控平台', 开通能力: '0', 状态: '启用' },
  },
}
export function OpenApps() {
  return <ConsolePage spec={appsSpec} />
}

/* ------------------------------ 能力与监控 · 流控与安全 ------------------------------ */

const securitySpec: ConsoleSpec = {
  desc: '配置开放能力的限流、熔断阈值与签名校验要求',
  fields: ['策略名称', '适用范围', '限流阈值', '熔断条件', '签名校验', '状态'],
  filterField: '状态',
  initial: [
    { 策略名称: '默认访问策略', 适用范围: '全部能力', 限流阈值: '1000 次/分', 熔断条件: '错误率 20%', 签名校验: '开启', 状态: '启用' },
    { 策略名称: '核心能力保障', 适用范围: '审批中心', 限流阈值: '500 次/分', 熔断条件: '错误率 10%', 签名校验: '开启', 状态: '启用' },
    { 策略名称: '开放体验策略', 适用范围: '测试企业丙', 限流阈值: '100 次/分', 熔断条件: '错误率 30%', 签名校验: '关闭', 状态: '停用' },
  ],
  stats: (rows) => [
    ['策略总数', rows.length],
    ['启用', rows.filter((r) => r.状态 === '启用').length],
    ['停用', rows.filter((r) => r.状态 === '停用').length],
    ['受保护能力', '84'],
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
    fields: ['策略名称', '适用范围', '限流阈值', '熔断条件', '签名校验', '状态'],
    choices: {
      限流阈值: ['100 次/分', '500 次/分', '1000 次/分'],
      熔断条件: ['错误率 10%', '错误率 20%', '错误率 30%'],
      签名校验: ['开启', '关闭'],
      状态: ['启用', '停用'],
    },
    defaults: { 策略名称: '', 适用范围: '全部能力', 限流阈值: '500 次/分', 熔断条件: '错误率 20%', 签名校验: '开启', 状态: '启用' },
  },
}
export function OpenSecurity() {
  return <ConsolePage spec={securitySpec} />
}

/* ------------------------------ 能力与监控 · 调用日志 ------------------------------ */

const callsSpec: ConsoleSpec = {
  desc: '查询开放能力的调用明细，用于排查限流、超时与失败请求',
  fields: ['调用编号', 'API', '调用方应用', '企业', '耗时', '结果', '调用时间'],
  filterField: '结果',
  initial: [
    { 调用编号: 'CALL-9001', API: '查询本人在线状态 v1', 调用方应用: 'yz-console', 企业: '亦庄车路协同云控平台', 耗时: '32 ms', 结果: '成功', 调用时间: '12-28 14:05' },
    { 调用编号: 'CALL-9000', API: '解析企业身份 v1', 调用方应用: 'canteen-pos', 企业: '禾味智慧食堂', 耗时: '48 ms', 结果: '成功', 调用时间: '12-28 14:01' },
    { 调用编号: 'CALL-8999', API: '发送站内通知 v1', 调用方应用: 'yz-console', 企业: '亦庄车路协同云控平台', 耗时: '15 ms', 结果: '限流', 调用时间: '12-28 13:58' },
    { 调用编号: 'CALL-8998', API: '查询设备状态 v1', 调用方应用: 'traffic-video', 企业: '云枢视频监控平台', 耗时: '2,340 ms', 结果: '超时', 调用时间: '12-28 13:40' },
  ],
  renders: {
    结果: (r) => (
      <Tag color={r.结果 === '成功' ? 'success' : r.结果 === '限流' ? 'warning' : 'error'}>{r.结果}</Tag>
    ),
  },
  stats: (rows) => [
    ['今日调用', '1,284'],
    ['成功率', '98.9%'],
    ['平均耗时', '42 ms'],
    ['异常调用', rows.filter((r) => r.结果 !== '成功').length],
  ],
}
export function OpenCalls() {
  return <ConsolePage spec={callsSpec} />
}

/* ------------------------------ 能力与监控 · 推送监控 ------------------------------ */

const pushSpec: ConsoleSpec = {
  desc: '监控事件能力的订阅推送成功率、延迟与积压',
  fields: ['事件', '订阅方', '推送成功率', '平均延迟', '积压', '状态'],
  filterField: '状态',
  initial: [
    { 事件: '审批待办到达', 订阅方: '消息中心', 推送成功率: '99.6%', 平均延迟: '120 ms', 积压: '0', 状态: '正常' },
    { 事件: '车辆状态变更', 订阅方: '实时网关', 推送成功率: '98.2%', 平均延迟: '85 ms', 积压: '6', 状态: '正常' },
    { 事件: '订单支付完成', 订阅方: '通用交易平台', 推送成功率: '91.4%', 平均延迟: '2.4 s', 积压: '42', 状态: '延迟偏高' },
  ],
  stats: (rows) => [
    ['事件订阅', rows.length],
    ['平均成功率', '96.4%'],
    ['平均延迟', '0.9 s'],
    ['积压消息', rows.reduce((n, r) => n + Number(r.积压 || 0), 0)],
  ],
  actions: [
    {
      label: '重试积压',
      when: (r) => r.积压 !== '0',
      apply: (r) => {
        r.积压 = '0'
        r.状态 = '正常'
      },
    },
  ],
  renders: {
    状态: (r) => <Tag color={r.状态 === '正常' ? 'success' : 'warning'}>{r.状态}</Tag>,
  },
}
export function OpenPush() {
  return <ConsolePage spec={pushSpec} />
}

/* ------------------------------ 商业运营 · 开放产品 ------------------------------ */

const productsSpec: ConsoleSpec = {
  desc: '维护开放产品的能力范围、计费方式与上下架状态',
  fields: ['产品名称', '能力范围', '计费方式', '定价', '状态', '上架时间'],
  filterField: '状态',
  initial: [
    { 产品名称: '实时连接套件', 能力范围: '实时网关 4 项 API', 计费方式: '按调用量', 定价: '0.02 元/次', 状态: '已上架', 上架时间: '2026-11-01' },
    { 产品名称: '身份核验基础版', 能力范围: '企业身份服务 3 项 API', 计费方式: '按套餐', 定价: '990 元/月', 状态: '已上架', 上架时间: '2026-10-15' },
    { 产品名称: '设备数据服务', 能力范围: '物联网平台 6 项 API', 计费方式: '按调用量', 定价: '0.05 元/次', 状态: '草稿', 上架时间: '2026-12-18' },
    { 产品名称: '智能通知服务', 能力范围: '消息中心 2 项 API', 计费方式: '按套餐', 定价: '199 元/月', 状态: '已下架', 上架时间: '2026-09-01' },
  ],
  stats: (rows) => [
    ['开放产品', rows.length],
    ['已上架', rows.filter((r) => r.状态 === '已上架').length],
    ['草稿', rows.filter((r) => r.状态 === '草稿').length],
    ['已下架', rows.filter((r) => r.状态 === '已下架').length],
  ],
  actions: [
    {
      label: '上架',
      when: (r) => r.状态 !== '已上架',
      apply: (r) => {
        r.状态 = '已上架'
        r.上架时间 = now().slice(0, 10)
      },
    },
    {
      label: '下架',
      danger: true,
      when: (r) => r.状态 === '已上架',
      apply: (r) => {
        r.状态 = '已下架'
      },
    },
  ],
  add: {
    label: '新增产品',
    fields: ['产品名称', '能力范围', '计费方式', '定价', '状态'],
    choices: { 计费方式: ['按调用量', '按套餐', '免费'], 状态: ['草稿', '已上架', '已下架'] },
    defaults: { 产品名称: '', 能力范围: '', 计费方式: '按调用量', 定价: '', 状态: '草稿' },
  },
  renders: {
    状态: (r) => (
      <Tag color={r.状态 === '已上架' ? 'success' : r.状态 === '草稿' ? 'warning' : 'default'}>{r.状态}</Tag>
    ),
  },
}
export function OpenProducts() {
  return <ConsolePage spec={productsSpec} />
}

/* ------------------------------ 商业运营 · 商业套餐 ------------------------------ */

const plansSpec: ConsoleSpec = {
  desc: '组合开放产品形成商业套餐，并设置调用额度与月费',
  fields: ['套餐名称', '包含产品', '调用额度', '月费', '状态'],
  filterField: '状态',
  initial: [
    { 套餐名称: '标准版', 包含产品: '实时连接套件 + 智能通知服务', 调用额度: '100 万次/月', 月费: '1,980 元/月', 状态: '启用' },
    { 套餐名称: '企业版', 包含产品: '全部开放产品', 调用额度: '1,000 万次/月', 月费: '9,800 元/月', 状态: '启用' },
    { 套餐名称: '体验版', 包含产品: '身份核验基础版', 调用额度: '5 万次/月', 月费: '免费', 状态: '停用' },
  ],
  stats: (rows) => [
    ['商业套餐', rows.length],
    ['启用', rows.filter((r) => r.状态 === '启用').length],
    ['停用', rows.filter((r) => r.状态 === '停用').length],
    ['订购企业', '18'],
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
    label: '新增套餐',
    fields: ['套餐名称', '包含产品', '调用额度', '月费', '状态'],
    choices: { 状态: ['启用', '停用'] },
    defaults: { 套餐名称: '', 包含产品: '', 调用额度: '100 万次/月', 月费: '', 状态: '启用' },
  },
}
export function OpenPlans() {
  return <ConsolePage spec={plansSpec} />
}

/* ------------------------------ 商业运营 · 订购管理 ------------------------------ */

const ordersSpec: ConsoleSpec = {
  desc: '查看企业订购开放产品与套餐的订单，可取消未生效订单',
  fields: ['订单编号', '企业', '产品/套餐', '订购数量', '金额', '状态', '下单时间'],
  filterField: '状态',
  initial: [
    { 订单编号: 'ORD-5003', 企业: '禾味智慧食堂', '产品/套餐': '标准版', 订购数量: '1', 金额: '1,980 元/月', 状态: '生效中', 下单时间: '12-20 10:15' },
    { 订单编号: 'ORD-5002', 企业: '亦庄车路协同云控平台', '产品/套餐': '企业版', 订购数量: '1', 金额: '9,800 元/月', 状态: '生效中', 下单时间: '12-01 09:30' },
    { 订单编号: 'ORD-5001', 企业: '云枢视频监控平台', '产品/套餐': '实时连接套件', 订购数量: '50 万次', 金额: '10,000 元', 状态: '待生效', 下单时间: '12-27 16:40' },
    { 订单编号: 'ORD-5000', 企业: '测试企业丙', '产品/套餐': '体验版', 订购数量: '1', 金额: '免费', 状态: '已取消', 下单时间: '12-10 11:05' },
  ],
  stats: (rows) => [
    ['订单总数', rows.length],
    ['生效中', rows.filter((r) => r.状态 === '生效中').length],
    ['待生效', rows.filter((r) => r.状态 === '待生效').length],
    ['已取消', rows.filter((r) => r.状态 === '已取消').length],
  ],
  renders: {
    状态: (r) => (
      <Tag color={r.状态 === '生效中' ? 'success' : r.状态 === '待生效' ? 'warning' : 'default'}>{r.状态}</Tag>
    ),
  },
  actions: [
    {
      label: '取消订单',
      danger: true,
      when: (r) => r.状态 === '生效中' || r.状态 === '待生效',
      apply: (r) => {
        r.状态 = '已取消'
      },
    },
  ],
  note: '取消订单仅用于原型演示；正式环境需在审批中心走退订流程。',
}
export function OpenOrders() {
  return <ConsolePage spec={ordersSpec} />
}

/* ------------------------------ 站点入口 ------------------------------ */

const routes: Record<string, () => ReactElement> = {
  overview: OpenOverview,
  approvals: OpenApprovals,
  enterprises: OpenEnterprises,
  accounts: OpenAccounts,
  partners: OpenPartners,
  apps: OpenApps,
  providers: OpenProviders,
  catalog: OpenCatalog,
  metering: OpenMetering,
  bills: OpenBills,
  settlements: OpenSettlements,
  'service-assurance': OpenServiceAssurance,
  announcements: OpenAnnouncements,
  'partner-tickets': OpenPartnerTickets,
  ecology: OpenEcology,
  releases: OpenReleases,
  reconciliation: OpenReconciliation,
  'ops-alerts': OpenOpsAlerts,
  traffic: OpenTraffic,
  security: OpenSecurity,
  calls: OpenCalls,
  push: OpenPush,
  products: OpenProducts,
  plans: OpenPlans,
  orders: OpenOrders,
}

export function OpenPlatformPage() {
  const { path } = useHH()
  const key = path.split('/').pop() || 'overview'
  const Page = routes[key] || OpenOverview
  return <Page />
}