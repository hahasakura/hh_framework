import { useState, type ReactNode } from 'react'
import { Alert, Button, Card, Descriptions, Drawer, Input, Modal, Select, Space } from 'antd'
import { GridList, Heading, StateTag, useHH, Add, Field } from '../shell/context'
import type { Workspace } from '../config/mockData'
import { options } from '../config/mockData'

export type Row = Record<string, string>

export function StatCards({ entries }: { entries: [string, string | number][] }) {
  return (
    <div className="hh-stats">
      {entries.map(([title, value]) => (
        <Card variant="borderless" key={title}>
          <span className="stat-label">{title}</span>
          <strong>{value}</strong>
        </Card>
      ))}
    </div>
  )
}

export type ConsoleAction = {
  label: string | ((row: Row) => string)
  danger?: boolean
  when?: (row: Row) => boolean
  apply: (row: Row, workspace: Workspace) => void
}

export type ConsoleAdd = {
  label: string
  fields: string[]
  choices?: Record<string, string[]>
  defaults?: Row
}

export type ConsoleSpec = {
  desc: string
  fields: string[]
  initial: Row[]
  /** 用于下拉筛选的字段；字段名为「状态」时自动以状态标签渲染 */
  filterField?: string
  stats?: (rows: Row[]) => [string, string | number][]
  actions?: ConsoleAction[]
  renders?: Record<string, (row: Row) => ReactNode>
  detail?: boolean
  add?: ConsoleAdd
  extra?: ReactNode
  note?: ReactNode
  product?: string
}

/**
 * 配置驱动的可交互列表页：筛选、搜索、分页、详情抽屉、行内状态流转与新增。
 * 数据改动写入当前工作区的 configRows，并记录到审计事件中。
 */
export function ConsolePage({ spec }: { spec: ConsoleSpec }) {
  const { w, path, commit, compact } = useHH()
  const [mode, open] = useState('')
  const [picked, pick] = useState<Row | null>(null)
  const [draft, edit] = useState<Row>({})
  const [filter, set] = useState('全部')
  const rows: Row[] = w.configRows[path] || spec.initial
  const filterKey = spec.filterField
  const visible = rows.filter((r) => !filterKey || filter === '全部' || r[filterKey] === filter)
  const filterValues = filterKey ? [...new Set(rows.map((r) => r[filterKey]).filter(Boolean))] : []

  const run = (action: ConsoleAction, row: Row) => {
    const label = typeof action.label === 'function' ? action.label(row) : action.label
    commit(label, (row[spec.fields[0]] || '') + ' · ' + label, (_, x) => {
      const next = rows.map((r) => ({ ...r }))
      const index = next.findIndex((r) => r === row)
      if (index < 0) return
      action.apply(next[index], x)
      x.configRows[path] = next
    }, spec.product)
  }

  const beginAdd = () => {
    const add = spec.add!
    const base: Row = { ...(add.defaults || {}) }
    for (const name of add.fields) {
      if (base[name] === undefined)
        base[name] = add.choices?.[name]?.[0] || (name === '状态' ? '启用' : '')
    }
    edit(base)
    open('add')
  }

  const addBlocked = spec.add
    ? spec.add.fields.some((name) => !draft[name]?.trim())
      ? '请填写完整信息'
      : rows.some((r) => r[spec.fields[0]] === draft[spec.fields[0]]?.trim())
        ? spec.fields[0] + '已存在'
        : ''
    : ''

  const showOps = spec.detail !== false || !!spec.actions?.length
  const columns = [
    ...spec.fields.map((name) => ({
      title: name,
      dataIndex: name,
      render: (_: unknown, row: Row) =>
        spec.renders?.[name] ? (
          spec.renders[name](row)
        ) : name === '状态' ? (
          <StateTag value={row[name]} />
        ) : (
          row[name]
        ),
    })),
    ...(showOps
      ? [
          {
            title: '操作',
            render: (_: unknown, row: Row) => (
              <Space wrap>
                {spec.detail !== false && (
                  <Button
                    type="link"
                    onClick={() => {
                      pick(row)
                      open('detail')
                    }}
                  >
                    详情
                  </Button>
                )}
                {(spec.actions || [])
                  .filter((a) => !a.when || a.when(row))
                  .map((a, i) => (
                    <Button
                      key={i}
                      type="link"
                      danger={a.danger}
                      onClick={() => run(a, row)}
                    >
                      {typeof a.label === 'function' ? a.label(row) : a.label}
                    </Button>
                  ))}
              </Space>
            ),
          },
        ]
      : []),
  ]

  return (
    <>
      <Heading
        desc={spec.desc}
        extra={
          <Space wrap>
            {spec.extra}
            {spec.add && <Add onClick={beginAdd}>{spec.add.label}</Add>}
          </Space>
        }
      />
      {spec.note && (
        <Alert type="info" showIcon title={spec.note} style={{ marginBottom: 'var(--gap)' }} />
      )}
      {spec.stats && <StatCards entries={spec.stats(rows)} />}
      <GridList
        rows={visible}
        columns={columns}
        placeholder={'搜索' + spec.fields[0]}
        tools={
          filterKey && filterValues.length > 1 ? (
            <Select
              aria-label={filterKey + '筛选'}
              value={filter}
              onChange={set}
              options={options(['全部', ...filterValues])}
            />
          ) : undefined
        }
      />
      <Drawer
        title={spec.fields[0] + '详情'}
        open={mode === 'detail'}
        size={compact ? '100%' : 520}
        onClose={() => open('')}
      >
        {picked && (
          <Descriptions
            column={1}
            items={spec.fields.map((label) => ({ label, children: picked[label] }))}
          />
        )}
      </Drawer>
      {spec.add && (
        <Modal
          title={spec.add.label}
          open={mode === 'add'}
          okText="确认新增"
          cancelText="取消"
          okButtonProps={{ disabled: !!addBlocked }}
          onCancel={() => open('')}
          onOk={() => {
            if (addBlocked) return
            const row = { ...draft }
            const ok = commit(
              '新增' + spec.fields[0],
              (row[spec.fields[0]] || '') + ' · 新增',
              (_, x) => {
                x.configRows[path] = [row, ...(x.configRows[path] || spec.initial)]
              },
              spec.product,
            )
            if (ok) open('')
          }}
        >
          <div className="hh-stack console-form">
            {spec.add.fields.map((name) => (
              <Field key={name} name={name}>
                {spec.add!.choices?.[name] || name === '状态' ? (
                  <Select
                    value={draft[name]}
                    options={options(spec.add!.choices?.[name] || ['启用', '停用'])}
                    onChange={(v) => edit({ ...draft, [name]: v })}
                  />
                ) : (
                  <Input
                    maxLength={100}
                    value={draft[name]}
                    placeholder={'请输入' + name}
                    onChange={(e) => edit({ ...draft, [name]: e.target.value })}
                  />
                )}
              </Field>
            ))}
            {addBlocked && <Alert type="error" showIcon title={addBlocked} />}
          </div>
        </Modal>
      )}
    </>
  )
}