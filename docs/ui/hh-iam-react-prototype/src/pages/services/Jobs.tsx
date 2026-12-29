import { useState } from 'react'
import { Button, Checkbox, Input, Space } from 'antd'
import { Heading, GridList, Add, StateTag, Diff, useHH } from '../../shell/context'
import { now } from '../../config/mockData'

export function Jobs() {
  const { w, commit } = useHH()
  const [mode, open] = useState('')
  const [index, pick] = useState(0)
  const [name, type] = useState('')
  const [plan, edit] = useState('')
  const [stale, toggle] = useState(false)
  const j = w.jobs[index]
  const creating = mode === '新建计划'
  return (
    <>
      <Heading
        desc="按执行代次操作，回执未知时先核实 · UTC+8"
        extra={
          <Add
            onClick={() => {
              type('')
              edit('每天 09:00')
              open('新建计划')
            }}
          >
            新建计划
          </Add>
        }
      />
      <GridList
        rows={w.jobs}
        columns={[
          {
            title: '作业与计划',
            render: (_, r) => (
              <>
                {r.name}
                <small className="subline">{r.schedule}</small>
              </>
            ),
          },
          { title: '持有者', dataIndex: 'owner' },
          { title: '代次', dataIndex: 'gen' },
          { title: '最后续租', dataIndex: 'time' },
          { title: '重试', dataIndex: 'retry' },
          { title: '状态', render: (_, r) => <StateTag value={r.paused ? '暂停' : r.status} /> },
          {
            title: '操作',
            render: (_, r) => (
              <Space wrap>
                {[
                  r.paused ? '恢复' : '暂停',
                  ...(r.unknown ? ['查回执'] : r.running ? ['取消执行', '模拟接管', '完成'] : ['触发']),
                ].map((a) => (
                  <Button
                    type="link"
                    key={a}
                    disabled={r.paused && a === '触发'}
                    onClick={() => {
                      pick(w.jobs.indexOf(r))
                      toggle(false)
                      open(a)
                    }}
                  >
                    {a}
                  </Button>
                ))}
              </Space>
            ),
          },
        ]}
      />
      {mode && (
        <Diff
          title={mode}
          close={() => open('')}
          reason={mode !== '查回执'}
          blocked={
            creating && (!name.trim() || !plan.trim())
              ? '名称与计划必填'
              : mode === '取消执行' && stale
                ? '代次过期，禁止取消'
                : ''
          }
          save={(why) =>
            commit(mode, why, (_, x) => {
              if (creating) {
                x.jobs.push({
                  ...j,
                  name,
                  schedule: plan,
                  owner: '—',
                  time: '—',
                  gen: 0,
                  unknown: false,
                  retry: 0,
                  paused: false,
                  running: false,
                  status: '等待触发',
                })
                return
              }
              const row = x.jobs[index]
              if (row.gen !== j.gen) throw Error('代次过期')
              if (mode === '查回执') {
                row.unknown = false
                row.status = '已完成'
              } else if (mode === '暂停' || mode === '恢复') row.paused = mode === '暂停'
              else if (mode === '触发' || mode === '模拟接管') {
                if (row.unknown) throw Error('回执未知')
                row.running = true
                row.status = '运行中'
                row.gen++
                row.time = now()
                row.owner = 'worker-0' + ((row.gen % 2) + 1)
                if (mode === '模拟接管') row.retry++
              } else {
                row.running = false
                row.status = mode === '完成' ? '已完成' : '已取消'
              }
            })
          }
        >
          {creating ? (
            <>
              <Input placeholder="作业名称" value={name} onChange={(e) => type(e.target.value)} />
              <Input value={plan} onChange={(e) => edit(e.target.value)} />
            </>
          ) : (
            <p>
              {j.name} · 第 {j.gen} 代 · {j.unknown ? '回执链路中断，模拟核对到完成记录' : j.status}
            </p>
          )}
          {mode === '取消执行' && (
            <Checkbox onChange={(e) => toggle(e.target.checked)}>模拟陈旧代次</Checkbox>
          )}
        </Diff>
      )}
    </>
  )
}
