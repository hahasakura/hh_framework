import { useEffect, useState } from 'react'
import { Button, Input, Segmented, Select } from 'antd'
import {
  CaretDownFilled,
  CaretRightFilled,
  LeftOutlined,
  PauseOutlined,
  RedoOutlined,
  RightOutlined,
  SearchOutlined,
  UndoOutlined,
} from '@ant-design/icons'

type Field = {
  id: string
  name: string
  value?: string | number
  unit?: string
  child?: boolean
  source?: string
  detail?: string
}

const fields: Field[] = [
  { id: 'msgSeq', name: '消息编号', value: 1, source: '系统值', detail: '序号 1–65535' },
  { id: 'timestampGNSS', name: 'GNSS 时间戳', value: 1798123830203, source: '系统值', detail: '当前时间' },
  { id: 'velocityGNSS', name: 'GNSS 速度', value: 12.71, unit: 'm/s', detail: '车速' },
  { id: 'position', name: '位置' },
  { id: 'longitude', name: '经度', value: 116.4995683, unit: '°', child: true, detail: '经度（含定位噪声）' },
  { id: 'latitude', name: '纬度', value: 39.7972694, unit: '°', child: true, detail: '纬度（含定位噪声）' },
  { id: 'elevation', name: '高程', value: 32.5, unit: 'm', child: true },
  { id: 'heading', name: '航向角', value: 148.4419, unit: '°' },
  { id: 'tapPos', name: '挡位', value: 'D' },
  { id: 'steeringAngle', name: '方向盘转角', value: -0.0013, unit: '°' },
  { id: 'velocity', name: 'CAN 车速', value: 12.83, unit: 'm/s' },
  { id: 'accelerationLon', name: '纵向加速度', value: -0.05, unit: 'm/s²' },
  { id: 'accelerationLat', name: '横向加速度', value: 0, unit: 'm/s²' },
  { id: 'accelerationVer', name: '垂向加速度', value: 0.04, unit: 'm/s²' },
  { id: 'yawRate', name: '横摆角速度', value: 0, unit: '°/s' },
  { id: 'accelPos', name: '油门开度', value: 2.3, unit: '%' },
  { id: 'driveMode', name: '驾驶模式', value: 'auto' },
  { id: 'brakeFlag', name: '制动踏板开关', value: 'off' },
  { id: 'brakePos', name: '制动踏板开度', value: 0, unit: '%' },
  { id: 'brakePressure', name: '制动主缸压力', value: 0, unit: 'MPa' },
  { id: 'motorSpeed', name: '驱动电机转速', value: 3558, unit: 'r/min' },
  { id: 'motorTorque', name: '驱动电机转矩', value: 5.73, unit: 'N·m' },
]

function FieldList({ field, select }: { field: Field; select: (next: Field) => void }) {
  const [search, setSearch] = useState('')
  const [filter, setFilter] = useState('全部')
  const [expanded, setExpanded] = useState(true)
  const query = search.trim().toLowerCase()
  const visible = fields.filter(
    (f) =>
      filter !== '有问题' &&
      (expanded || query || !f.child) &&
      (f.name + ' ' + f.id).toLowerCase().includes(query),
  )
  return (
    <section className="surface fields" aria-label="消息字段">
      <div className="filters">
        <Input
          id="field-search"
          prefix={<SearchOutlined />}
          placeholder="字段名称或路径"
          aria-label="字段名称或路径"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          allowClear
        />
        <Segmented block options={['全部', '必填', '有问题']} value={filter} onChange={setFilter} />
      </div>
      <div className="field-list">
        {visible.map((f) => (
          <button
            key={f.id}
            className={'field-row' + (f.child ? ' nested' : '')}
            aria-pressed={f === field}
            aria-expanded={f.id === 'position' ? expanded : undefined}
            onClick={() => (f.id === 'position' ? setExpanded(!expanded) : select(f))}
          >
            {f.id === 'position' && (expanded ? <CaretDownFilled /> : <CaretRightFilled />)}
            <span>
              {f.name} <em>*</em>
              <code>{f.id}</code>
            </span>
            {f.value !== undefined && (
              <span className="source">
                {f.source ?? '状态引用'}
                <small>{f.detail ?? f.name}</small>
              </span>
            )}
          </button>
        ))}
        {!visible.length && <p>{filter === '有问题' ? '暂无问题字段' : '未找到字段'}</p>}
      </div>
    </section>
  )
}

const methods = [
  '状态引用',
  '随机游走',
  '随机',
  '时间函数',
  '常量',
  '系统值',
  '表达式',
  '序列回放',
  '枚举抽取',
  '对象属性',
  '脚本',
]
const choices = ['递增序号', '时间戳', 'UUID'].map((value) => ({ value, label: value }))

function Editor({ field }: { field: Field }) {
  const [method, setMethod] = useState(field.source ?? '状态引用')
  const [changed, setChanged] = useState(false)
  const [version, setVersion] = useState(0)
  const sequence = field.id === 'msgSeq'
  const reset = () => {
    setVersion((v) => v + 1)
    setMethod(field.source ?? '状态引用')
    setChanged(false)
  }
  return (
    <section className="surface editor" aria-label="字段配置">
      <div className="editor-title">
        <div>
          <h2>
            {field.name}
            <span className="chip required">必填</span>
          </h2>
          <code>{field.id}</code>
        </div>
        <Button size="small" disabled={!changed} onClick={reset} icon={<UndoOutlined />}>
          恢复默认
        </Button>
      </div>
      <div className="meta">
        <span>
          类型<strong>{sequence ? '整数' : typeof field.value === 'number' ? '数值' : '字符串'}</strong>
        </span>
        {sequence ? (
          <>
            <span>
              协议取值<strong>0 – 65535</strong>
            </span>
            <span>
              编码<code>WORD</code>
            </span>
          </>
        ) : (
          <span>
            示例值<code>{field.value}</code>
          </span>
        )}
      </div>
      <div key={version} className="form-grid" onChange={() => setChanged(true)}>
        <div>
          <h3>生成方式</h3>
          <div className="methods">
            {methods.map((name) => (
              <button
                key={name}
                aria-pressed={method === name}
                onClick={() => {
                  setMethod(name)
                  setChanged(true)
                }}
              >
                {name}
              </button>
            ))}
          </div>
          <small>{method === '系统值' ? '时间戳、递增序号、UUID' : method + ' · ' + field.name}</small>
        </div>
        <div>
          <h3>
            <label htmlFor="content">内容</label>
          </h3>
          {method === '系统值' ? (
            <Select
              id="content"
              defaultValue={sequence ? '递增序号' : '时间戳'}
              options={choices}
              onChange={() => setChanged(true)}
            />
          ) : (
            <Input id="content" defaultValue={field.detail ?? String(field.value)} />
          )}
        </div>
        {method === '系统值' && sequence && (
          <div className="pair">
            <div>
              <h3>
                <label htmlFor="start">起始值</label>
              </h3>
              <Input id="start" defaultValue="1" />
            </div>
            <div>
              <h3>
                <label htmlFor="limit">回绕上限</label>
              </h3>
              <Input id="limit" defaultValue="65535" />
              <small>超过后从 1 重新开始</small>
            </div>
          </div>
        )}
        <div>
          <h3>取值时机</h3>
          <Segmented
            block
            options={['每条消息', '会话级一次', '任务级一次']}
            onChange={() => setChanged(true)}
          />
          <small>发送时生成</small>
        </div>
      </div>
    </section>
  )
}

function Preview({ field }: { field: Field }) {
  const [format, setFormat] = useState('JSON')
  const [index, setIndex] = useState(0)
  const [playing, setPlaying] = useState(false)
  const [power, setPower] = useState('电动')
  useEffect(() => {
    if (!playing) return
    const timer = window.setInterval(() => setIndex((i) => (i + 1) % 10), 1000)
    return () => window.clearInterval(timer)
  }, [playing])
  const data = power === '电动' ? fields : fields.filter((f) => !f.id.startsWith('motor'))
  return (
    <section className="surface preview" aria-label="实时预览">
      <div className="preview-head">
        <div>
          <h2>实时预览</h2>
          <Segmented options={['电动', '燃油']} value={power} onChange={setPower} />
          <Segmented options={['JSON', 'HEX']} value={format} onChange={setFormat} />
        </div>
        <div className="transport">
          <button aria-label={playing ? '暂停' : '播放'} onClick={() => setPlaying(!playing)}>
            {playing ? <PauseOutlined /> : <CaretRightFilled />}
          </button>
          <button aria-label="上一条" onClick={() => setIndex((i) => (i + 9) % 10)}>
            <LeftOutlined />
          </button>
          第 {index + 1} / 10 条
          <button aria-label="下一条" onClick={() => setIndex((i) => (i + 1) % 10)}>
            <RightOutlined />
          </button>
          <time>22:50:30.20{(index + 3) % 10}</time>
          <button
            aria-label="重置预览"
            onClick={() => {
              setIndex(0)
              setPlaying(false)
            }}
          >
            <RedoOutlined />
          </button>
        </div>
      </div>
      <div className="json">
        {'{'}
        {data.map((f, i) => {
          const value = i === 0 ? index + 1 : f.value
          const endOfGroup = f.child && !data[i + 1]?.child
          const formatted =
            format === 'HEX' && typeof value === 'number'
              ? '0x' + value.toString(16).toUpperCase()
              : JSON.stringify(value)
          return (
            <div key={f.id}>
              <div className={'json-row' + (f === field ? ' current' : '')}>
                {f.child ? '    ' : '  '}
                {value === undefined && <CaretDownFilled />}
                <b>"{f.id}"</b>:{' '}
                {value === undefined ? (
                  '{'
                ) : (
                  <>
                    <span className={typeof value === 'string' ? 'string-value' : undefined}>
                      {formatted}
                    </span>
                    {i !== data.length - 1 && !endOfGroup && ','}
                  </>
                )}
                <small>
                  {f.name}
                  {f.unit && ' · ' + f.unit}
                </small>
              </div>
              {endOfGroup && <div>{'  },'}</div>}
            </div>
          )
        })}
        {'}'}
      </div>
    </section>
  )
}

export function Workspace() {
  const [field, select] = useState(fields[0])
  return (
    <div className="workspace">
      <FieldList field={field} select={select} />
      <Editor key={field.id} field={field} />
      <Preview field={field} />
    </div>
  )
}
