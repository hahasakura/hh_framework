import { ConsolePage, type ConsoleSpec } from '../consoleKit'
import { ccSeeds } from './shared'

export function WorkflowCc() {
  const spec: ConsoleSpec = {
    desc: '查看抄送给我的审批单，及时了解流程进展',
    fields: ['抄送编号', '审批单', '发起人', '当前节点', '抄送时间', '状态'],
    initial: ccSeeds,
    filterField: '状态',
    stats: (rows) => [
      ['全部抄送', rows.length],
      ['未读', rows.filter((r) => r.状态 === '未读').length],
      ['已读', rows.filter((r) => r.状态 === '已读').length],
    ],
    actions: [
      {
        label: '标记已读',
        when: (row) => row.状态 === '未读',
        apply: (row) => {
          row.状态 = '已读'
        },
      },
    ],
    note: '抄送内容仅用于知会，不参与审批流转。',
  }
  return <ConsolePage spec={spec} />
}
