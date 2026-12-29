import { Button, Card, Alert } from 'antd'
import { Heading, useHH } from '../../shell/context'
import { ConsolePage, type ConsoleSpec } from '../consoleKit'

export function WorkflowTickets() {
  const spec: ConsoleSpec = {
    desc: '集中管理审批单，支持检索、详情查看与归档',
    fields: ['审批单号', '标题', '类型', '申请人', '所属部门', '当前处理人', '状态', '提交时间', '最近动作'],
    initial: [
      {
        审批单号: 'WF-001',
        标题: '企业甲 · 合成资料查阅',
        类型: '资料使用申请',
        申请人: '周宁',
        所属部门: '运营组',
        当前处理人: '林晓',
        状态: '审批中',
        提交时间: '12-28 10:12',
        最近动作: '等待部门负责人审批',
      },
      {
        审批单号: 'WF-002',
        标题: '研发测试设备采购',
        类型: '采购申请',
        申请人: '徐乐',
        所属部门: '研发组',
        当前处理人: '苏杭',
        状态: '审批中',
        提交时间: '12-28 09:40',
        最近动作: '已到达财务复核',
      },
      {
        审批单号: 'WF-003',
        标题: '记录维护员权限续期',
        类型: '权限申请',
        申请人: '苏杭',
        所属部门: '研发组',
        当前处理人: '林晓',
        状态: '审批中',
        提交时间: '12-27 17:25',
        最近动作: '已通知审批人',
      },
      {
        审批单号: 'WF-004',
        标题: '华南客户现场支持',
        类型: '出差申请',
        申请人: '周宁',
        所属部门: '运营组',
        当前处理人: '已结束',
        状态: '已通过',
        提交时间: '12-27 14:08',
        最近动作: '业务结果已核验',
      },
      {
        审批单号: 'WF-005',
        标题: '版本发布值守加班',
        类型: '加班申请',
        申请人: '沈禾',
        所属部门: '运营组',
        当前处理人: '已结束',
        状态: '已驳回',
        提交时间: '12-26 18:30',
        最近动作: '已通知申请人',
      },
    ],
    filterField: '状态',
    stats: (rows) => [
      ['全部审批单', rows.length],
      ['审批中', rows.filter((r) => r.状态 === '审批中').length],
      ['已通过', rows.filter((r) => r.状态 === '已通过').length],
      ['已驳回', rows.filter((r) => r.状态 === '已驳回').length],
    ],
    actions: [
      {
        label: '撤回',
        when: (row) => row.状态 === '审批中',
        apply: (row) => {
          row.状态 = '已撤回'
          row.当前处理人 = '已结束'
          row.最近动作 = '申请人撤回申请'
        },
      },
      {
        label: '归档',
        when: (row) => row.状态 === '已通过' || row.状态 === '已驳回',
        apply: (row) => {
          row.状态 = '已归档'
          row.最近动作 = '已归入历史审批单'
        },
      },
    ],
  }
  return <ConsolePage spec={spec} />
}

export function WorkflowGuide() {
  const { go } = useHH()
  const steps = [
    { title: '创建接入应用', desc: '登记业务应用并获取应用标识与回调地址。', to: '/workflow/apps', action: '去应用接入' },
    { title: '配置审批通道', desc: '选择 Webhook、消息队列或站内信作为审批通知通道。', to: '/workflow/channels', action: '配置审批通道' },
    { title: '绑定审批账号', desc: '将业务账号与审批平台账号建立映射关系。', to: '/workflow/bindings', action: '管理账号绑定' },
    { title: '订阅平台事件', desc: '启用待办到达、审批通过、审批驳回等事件推送。', to: '/workflow/events', action: '查看事件中心' },
  ]
  return (
    <>
      <Heading desc="四步完成业务系统与审批平台的对接" />
      <Alert
        type="info"
        showIcon
        title="原型演示：接入配置保存在当前标签页内存中，刷新后恢复初始数据。"
        style={{ marginBottom: 'var(--gap)' }}
      />
      <div className="approval-guide">
        <Card variant="borderless" title="接入步骤">
          <div className="approval-guide-steps">
            {steps.map((step, i) => (
              <div className="approval-guide-step" key={step.title}>
                <span className="approval-step-no">{i + 1}</span>
                <div>
                  <b>{step.title}</b>
                  <p>{step.desc}</p>
                  <Button type="link" className="approval-guide-link" onClick={() => go(step.to)}>
                    {step.action}
                  </Button>
                </div>
              </div>
            ))}
          </div>
        </Card>
        <Card variant="borderless" title="回调示例">
          <pre className="console-code">{`POST /api/approval/callback
Content-Type: application/json
X-Approval-Signature: t=1766...,v1=...

{
  "event": "workflow.todo.created",
  "instanceId": "WF-20261228-0012",
  "title": "资料使用申请 · 合成资料查阅",
  "applicant": "周宁",
  "assignee": "林晓",
  "occurredAt": "2026-12-28 10:15:00"
}`}</pre>
        </Card>
      </div>
    </>
  )
}
