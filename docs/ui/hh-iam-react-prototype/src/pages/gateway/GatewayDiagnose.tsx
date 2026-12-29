import { useState } from 'react'
import { Alert, Button, Card, Select, Space, Steps } from 'antd'
import { Field, GridList, Heading } from '../../shell/context'
import { now, options } from '../../config/mockData'
import { type Row } from '../consoleKit'

/* ------------------------------ 通信诊断 ------------------------------ */

const diagnoseItems = ['连通性检测', '证书链检查', '路由规则匹配', '全量诊断']

export function GatewayDiagnose() {
  const [target, pickTarget] = useState('gateway-node-1')
  const [item, pickItem] = useState('连通性检测')
  const [running, setRunning] = useState(false)
  const [runs, setRuns] = useState<Row[]>([])
  const [latest, setLatest] = useState<{ target: string; item: string; steps: { title: string; content: string; status: 'finish' | 'error' }[]; conclusion: string; ok: boolean; time: string; cost: string } | null>(null)

  const run = () => {
    setRunning(true)
    setLatest(null)
    const degraded = target.includes('任务中心') && (item === '路由规则匹配' || item === '全量诊断')
    const steps: { title: string; content: string; status: 'finish' | 'error' }[] = []
    if (item === '连通性检测' || item === '全量诊断') {
      steps.push({ title: '解析节点地址', content: target + ' · 12 ms · 地址解析成功', status: 'finish' })
      steps.push({ title: '传输层握手', content: 'MQTT / WebSocket 握手完成，协议版本匹配 · 28 ms', status: 'finish' })
      steps.push({ title: '心跳往返', content: '心跳往返时延 16 ms，在阈值 60 秒内', status: 'finish' })
    }
    if (item === '证书链检查' || item === '全量诊断') {
      steps.push({ title: '证书链检查', content: '证书链完整，有效期至 2027-08-01，未命中吊销列表', status: 'finish' })
    }
    if (item === '路由规则匹配' || item === '全量诊断') {
      steps.push({
        title: '路由规则匹配',
        content: degraded ? '命中路由 jobs/ → 任务中心，但该接入业务当前为停用状态' : '命中路由规则，目标订阅者可达，规则版本 v3',
        status: degraded ? 'error' : 'finish',
      })
    }
    const ok = !degraded
    const conclusion = ok
      ? item === '连通性检测'
        ? '连通性正常，平均往返时延 18 ms。'
        : item === '证书链检查'
          ? '证书链完整有效，无需更新。'
          : item === '路由规则匹配'
            ? '路由规则匹配正常，目标订阅者可达。'
            : '全部诊断项通过，未发现通信异常。'
      : '路由规则匹配异常：任务中心接入业务已停用，请先在业务接入目录中启用。'
    const time = now().slice(5, 19)
    const cost = '186 ms'
    window.setTimeout(() => {
      setRunning(false)
      setLatest({ target, item, steps, conclusion, ok, time, cost })
      setRuns((list) => [
        { 时间: time, 诊断对象: target, 诊断项: item, 结论: conclusion, 耗时: cost },
        ...list,
      ])
    }, 350)
  }

  return (
    <>
      <Heading desc="选择节点或在线客户端，执行连通性、证书与路由规则诊断" />
      <Card variant="borderless" title="发起诊断" style={{ marginBottom: 'var(--gap)' }}>
        <div className="hh-stack">
          <div className="console-grid">
            <Field name="诊断对象">
              <Select
                value={target}
                onChange={pickTarget}
                options={options([
                  'gateway-node-1',
                  'gateway-node-2',
                  'C-8001 · 接入方 A',
                  'C-8004 · 任务中心',
                ])}
              />
            </Field>
            <Field name="诊断项">
              <Select value={item} onChange={pickItem} options={options(diagnoseItems)} />
            </Field>
          </div>
          <Space wrap>
            <Button type="primary" loading={running} onClick={run}>
              开始诊断
            </Button>
            <span className="subline">诊断在网关节点本地执行，不会中断在线连接。</span>
          </Space>
        </div>
      </Card>
      {latest && (
        <div className="console-two">
          <Card variant="borderless" title={'诊断结果 · ' + latest.target} style={{ marginBottom: 'var(--gap)' }}>
            <div className="hh-stack">
              <Alert
                type={latest.ok ? 'success' : 'warning'}
                showIcon
                title={latest.conclusion}
                description={'诊断项：' + latest.item + ' · 耗时 ' + latest.cost + ' · ' + latest.time}
              />
              <Steps
                orientation="vertical"
                current={latest.steps.length}
                items={latest.steps.map((s) => ({ title: s.title, content: s.content, status: s.status }))}
              />
            </div>
          </Card>
        </div>
      )}
      <GridList
        rows={runs}
        filter={false}
        columns={[
          { title: '时间', dataIndex: '时间' },
          { title: '诊断对象', dataIndex: '诊断对象' },
          { title: '诊断项', dataIndex: '诊断项' },
          { title: '结论', dataIndex: '结论' },
          { title: '耗时', dataIndex: '耗时' },
        ]}
      />
    </>
  )
}
