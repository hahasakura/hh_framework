import { type Row } from '../consoleKit'
import { Ticket, Workspace, active } from '../../config/mockData'

export function candidate(w: Workspace, t: Ticket) {
  const step = t.steps[t.step]
  return (
    step &&
    w.people.find(
      (p) =>
        p.active && active(p) && p.name !== t.applicant && (p.name === step || '岗位 · ' + p.post === step),
    )?.name
  )
}

export const ccSeeds: Row[] = [
  {
    抄送编号: 'CC-2001',
    审批单: '资料使用申请 · 企业甲合成资料查阅',
    发起人: '周宁',
    当前节点: '部门负责人审批',
    抄送时间: '12-28 10:15',
    状态: '未读',
  },
  {
    抄送编号: 'CC-2002',
    审批单: '权限申请 · 记录维护员',
    发起人: '苏杭',
    当前节点: '租户管理员审批',
    抄送时间: '12-28 09:42',
    状态: '未读',
  },
  {
    抄送编号: 'CC-2003',
    审批单: '采购申请 · 研发测试设备',
    发起人: '徐乐',
    当前节点: '已归档',
    抄送时间: '12-27 16:20',
    状态: '已读',
  },
]

export type AppTemplate = { name: string; category: string; desc: string }

export const appCatalog: AppTemplate[] = [
  { name: '请假申请', category: '人事假勤', desc: '事假、年假、病假与调休申请' },
  { name: '加班申请', category: '人事假勤', desc: '工作日及节假日加班登记' },
  { name: '出差申请', category: '人事假勤', desc: '差旅计划与预算申请' },
  { name: '采购申请', category: '行政采购', desc: '办公用品与项目采购申请' },
  { name: '权限申请', category: '权限与账号', desc: '业务系统角色与数据权限申请' },
  { name: '资料使用申请', category: '数据资料', desc: '合成资料查阅与导出申请' },
]
