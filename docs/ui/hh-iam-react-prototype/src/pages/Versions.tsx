import { useState } from 'react'
import { Button, Tag, Card, Select, Alert, Collapse, Steps, Checkbox, Timeline } from 'antd'
import { Heading, GridList, Split, Field, StateTag, useHH } from '../shell/context'
import { A, B, options } from '../config/mockData'
const samples = [
  {
    app: A,
    env: '隔离测试',
    team: '接入组甲',
    capability: '认证、授权、附件',
    target: '1.2.0',
    build: '1.2.0',
    status: '灰度中',
    batches: ['a-01 · 1.2.0 · 60%', 'a-02 · 1.1.0 · 40%'],
    rule: '核心依赖 ≥ 1.2.0',
    reason: '仍有旧批次承接流量',
  },
  {
    app: B,
    env: '隔离测试',
    team: '接入组乙',
    capability: '认证、消息',
    target: '1.2.0',
    build: '1.1.0',
    status: '阻断',
    batches: ['b-01 · 1.1.0 · 100%'],
    rule: '到期强制项 ≥ 1.2.0',
    reason: '构建未满足最低版本',
  },
  {
    app: B,
    env: '本地开发',
    team: '接入组乙',
    capability: '认证',
    target: '缺失声明',
    build: '1.2.0',
    status: '待核实',
    batches: [],
    rule: '声明与回执完整',
    reason: '缺少声明和部署回执',
  },
]
export function Versions() {
  const { path, s, go } = useHH()
  const [env, select] = useState('全部环境')
  const [status, filter] = useState('全部状态')
  const selected = samples[s.selectedVersion]
  const detail = path === '/versions/detail'
  const list = path === '/versions'
  const data = samples.filter(
    (x) => (env === '全部环境' || x.env === env) && (status === '全部状态' || x.status === status),
  )
  const jump = (r: typeof selected) =>
    go('/versions/detail', (d) => {
      d.selectedVersion = samples.indexOf(r)
    })
  return (
    <>
      <Heading desc="发布治理 · 只读查询 · 合成回执快照" extra={<Tag color="blue">只读</Tag>} />
      {detail ? (
        <div className="hh-stack">
          <div className="hh-toolbar">
            <b>
              {selected.app} · {selected.env}
            </b>
            <StateTag value={selected.status} />
            <Button onClick={() => go('/versions')}>返回清单</Button>
            <Button type="primary" onClick={() => go('/versions/upgrades')}>
              升级跟踪
            </Button>
          </div>
          <div className="hh-thirds">
            {['目标声明', '实际构建', '在线批次'].map((title, i) => (
              <Card variant="borderless" title={title} key={title}>
                <h2>{[selected.target, selected.build, selected.batches.length + ' 个批次'][i]}</h2>
                <p>
                  {
                    [
                      selected.capability,
                      '解析组合 · SDK ' + selected.build + ' / 契约 ' + selected.build,
                      selected.batches.length ? '迁移已核验' : '回执缺失 · 待核实',
                    ][i]
                  }
                </p>
              </Card>
            ))}
          </div>
          <Alert showIcon type="warning" title={selected.reason} description={selected.rule} />
          {selected.batches.length > 0 && (
            <Collapse
              items={selected.batches.map((label, i) => ({
                key: i,
                label,
                children: (
                  <p>
                    合成批次摘要 {selected.app.slice(-1)}-pkg-{i + 1} · 迁移通过 · 观测时间 2026-12-28 10:00
                    UTC+8
                  </p>
                ),
              }))}
            />
          )}
        </div>
      ) : (
        <GridList
          rows={data}
          tools={
            <>
              <Select options={options(['全部环境', '隔离测试', '本地开发'])} value={env} onChange={select} />
              <Select
                options={options(['全部状态', '灰度中', '阻断', '待核实'])}
                value={status}
                onChange={filter}
              />
            </>
          }
          columns={[
            {
              title: '应用 / 环境',
              render: (_, r) => (
                <>
                  <b>{r.app}</b>
                  <small className="subline">{r.env}</small>
                </>
              ),
            },
            { title: '责任人', dataIndex: 'team' },
            { title: list ? '能力' : '命中规则', render: (_, r) => (list ? r.capability : r.rule) },
            { title: '目标', dataIndex: 'target' },
            { title: '状态', render: (_, r) => <StateTag value={r.status} /> },
            ...(list
              ? []
              : [
                  {
                    title: '期限 / 原因',
                    render: (_: unknown, r: typeof selected) => (
                      <>
                        2026-12-28 · UTC+8<small className="subline">{r.reason}</small>
                      </>
                    ),
                  },
                  { title: '验证 / 回退', render: () => '未完成 / 无回退回执' },
                ]),
            {
              title: '核对',
              render: (_, r) => (
                <Button type="link" onClick={() => jump(r)}>
                  查看详情
                </Button>
              ),
            },
          ]}
        />
      )}
    </>
  )
}
export function Studio() {
  const { path } = useHH()
  const [index, pick] = useState(0)
  const [drift, toggle] = useState(true)
  const [ref, type] = useState('')
  const app = samples[index].app
  return (
    <div className="hh-stack">
      <Heading desc="选做工具 · 仅在本次本地预览中显示" />
      <Alert type="info" showIcon title="当前为只读核验身份，不连接集群、证书库或发布工具。" />
      {path.endsWith('topology') ? (
        <Split
          label="选择入口"
          side={
            <Card title="计划快照" variant="borderless">
              {[A, B].map((x, i) => (
                <button
                  className={'hh-choice ' + (index === i ? 'selected' : '')}
                  key={x}
                  onClick={() => pick(i)}
                >
                  {x}
                </button>
              ))}
            </Card>
          }
        >
          <Card
            title={app + ' · 拓扑核验'}
            variant="borderless"
            extra={<StateTag value={index ? '一致' : '实例数漂移'} />}
          >
            <Steps
              orientation="vertical"
              current={2}
              items={[
                { title: '入口 /' + (index ? 'b' : 'a') },
                { title: '同源 BFF → 平台服务' },
                { title: '计划 1 实例 · 实测样本 ' + (index ? 1 : 2) + ' 实例' },
              ]}
            />
            <small>核验时间 2026-12-28 10:00 UTC+8</small>
          </Card>
        </Split>
      ) : path.endsWith('certificates') ? (
        <Card title="测试证书引用" variant="borderless">
          <div className="hh-stack">
            <p>引用 test-cert-a · a.example.test · 到期 2027-05-01 UTC+8</p>
            <Field name="替换预览">
              <Select
                placeholder="选择测试引用"
                value={ref || undefined}
                options={options(['test-cert-b', 'test-cert-a-next'])}
                onChange={type}
              />
            </Field>
            {ref && (
              <Alert
                type={ref.endsWith('next') ? 'success' : 'error'}
                title={ref.endsWith('next') ? '覆盖域名一致，预览到期日 2027-08-01' : '域名不匹配，禁止替换'}
              />
            )}
          </div>
        </Card>
      ) : (
        <Card title="发布计划" variant="borderless">
          <div className="hh-stack">
            <Timeline
              items={['计划摘要 plan-031', '构建 1.2.0 · 待启用', '运行 1.1.0 · 上一批核验通过'].map(
                (content) => ({ content }),
              )}
            />
            <Checkbox checked={drift} onChange={(e) => toggle(e.target.checked)}>
              模拟计划摘要漂移
            </Checkbox>
            <Alert type="warning" title={drift ? '计划摘要漂移，禁止执行' : '无发布身份，仅可查看历史'} />
          </div>
        </Card>
      )}
    </div>
  )
}
