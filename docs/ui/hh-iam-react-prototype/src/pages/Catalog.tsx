import { useState, type ReactNode } from 'react'
import { Alert, Button, Drawer, Input, Select, Space, Descriptions } from 'antd'
import { GridList, Heading, useHH, Field, Diff, Add, StateTag } from '../shell/context'
import { options } from '../config/mockData'

type Row = Record<string, string>
export type CatalogSpec = {
  subject: string
  desc: string
  fields: string[]
  rows: string[][]
  choices?: Record<string, string[]>
  readOnly?: boolean
  action?: string
}
export function Catalog({
  spec,
  storage,
  extra,
}: {
  spec: CatalogSpec
  storage?: string
  extra?: ReactNode
}) {
  const { w, path, commit, compact } = useHH()
  const { fields, rows, choices, subject, desc, readOnly } = spec
  const key = storage || path
  const original = rows.map((row) => Object.fromEntries(fields.map((name, i) => [name, row[i] || '—'])))
  const data = w.configRows[key] || original
  const [mode, open] = useState('')
  const [index, pick] = useState(-1)
  const [draft, edit] = useState<Row>({})
  const [filter, set] = useState('全部')
  const status = fields.find((k) => k === '状态')
  const begin = (next: string, row?: Row) => {
    pick(row ? data.indexOf(row) : -1)
    edit(row || Object.fromEntries(fields.map((k) => [k, choices?.[k]?.[0] || (k === '状态' ? '启用' : '')])))
    open(next)
  }
  const empty = fields.some((k) => !draft[k]?.trim())
  const keys =
    path === '/access.data'
      ? fields.slice(0, 3)
      : ['/access.fields', '/identity.attributes.values'].includes(path)
        ? fields.slice(0, 2)
        : fields.slice(0, 1)
  const duplicate = data.some((r, i) => i !== index && keys.every((k) => r[k] === draft[k]?.trim()))
  const change = mode === spec.action
  return (
    <>
      <Heading
        desc={desc}
        extra={
          <>
            {extra}
            {!readOnly && <Add onClick={() => begin('新增' + subject)}>新增{subject}</Add>}
          </>
        }
      />
      <GridList
        rows={data.filter((r) => !status || filter === '全部' || r[status] === filter)}
        placeholder={'搜索' + subject}
        tools={
          status && (
            <Select
              aria-label="状态筛选"
              value={filter}
              onChange={set}
              options={options(['全部', ...new Set(data.map((r) => r[status]))])}
            />
          )
        }
        columns={[
          ...fields.map((name) => ({
            title: name,
            render: (_: unknown, row: Row) => (name === '状态' ? <StateTag value={row[name]} /> : row[name]),
          })),
          {
            title: '操作',
            render: (_, row) => (
              <Space wrap>
                <Button type="link" onClick={() => begin('详情', row)}>
                  详情
                </Button>
                {!readOnly && (
                  <Button type="link" onClick={() => begin('编辑' + subject, row)}>
                    编辑
                  </Button>
                )}
                {spec.action && row['状态'] !== '已结束' && (
                  <Button type="link" danger onClick={() => begin(spec.action!, row)}>
                    {spec.action}
                  </Button>
                )}
              </Space>
            ),
          },
        ]}
      />
      <Drawer
        title={subject + '详情'}
        open={mode === '详情'}
        size={compact ? '100%' : 520}
        onClose={() => open('')}
      >
        <Descriptions column={1} items={fields.map((label) => ({ label, children: draft[label] }))} />
      </Drawer>
      {mode && mode !== '详情' && (
        <Diff
          title={mode}
          close={() => open('')}
          blocked={change ? '' : empty ? '请填写完整信息' : duplicate ? fields[0] + '已存在' : ''}
          save={(why) =>
            commit(
              mode,
              draft[fields[0]] + ' · ' + why,
              (_, x) => {
                const next = [...data]
                if (change) next[index] = { ...draft, 状态: '已结束' }
                else if (index === -1) next.unshift(draft)
                else next[index] = draft
                x.configRows[key] = next
              },
              path.startsWith('/gateway/') ? '实时网关' : undefined,
            )
          }
        >
          {change ? (
            <Alert type="warning" title={mode + ' · ' + draft[fields[0]]} />
          ) : (
            fields.map((name) => (
              <Field key={name} name={name}>
                {choices?.[name] || name === '状态' ? (
                  <Select
                    value={draft[name]}
                    options={options(choices?.[name] || ['启用', '停用'])}
                    onChange={(v) => edit({ ...draft, [name]: v })}
                  />
                ) : (
                  <Input
                    maxLength={100}
                    value={draft[name]}
                    onChange={(e) => edit({ ...draft, [name]: e.target.value })}
                  />
                )}
              </Field>
            ))
          )}
        </Diff>
      )}
    </>
  )
}
