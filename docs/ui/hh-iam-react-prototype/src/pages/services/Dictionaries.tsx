import { useState } from 'react'
import { Button, Checkbox, Input, InputNumber, Select, Space } from 'antd'
import { Heading, GridList, Field, Add, StateTag, Diff, useHH } from '../../shell/context'
import { A, options } from '../../config/mockData'

export function Dictionaries() {
  const { s, w, commit } = useHH()
  const [product, choose] = useState(A)
  const [index, pick] = useState(-1)
  const [row, edit] = useState<(typeof w.dictionaries)[number]>()
  const list = w.dictionaries.filter((x) => x.product === product)
  return (
    <>
      <Heading
        desc="维护枚举顺序、可用状态与历史标签"
        extra={
          <Add
            onClick={() => {
              pick(-1)
              edit({ product, type: '', code: '', label: '', enabled: true, order: 1, history: [] })
            }}
          >
            新增字典项
          </Add>
        }
      />
      <GridList
        rows={list}
        tools={
          <Select
            value={product}
            options={options(s.apps.filter((a) => !a.machine).map((x) => x.name))}
            onChange={choose}
          />
        }
        columns={[
          { title: '类型', dataIndex: 'type' },
          { title: '编码', dataIndex: 'code' },
          { title: '标签', dataIndex: 'label' },
          {
            title: '排序',
            dataIndex: 'order',
            sorter: (a, b) => a.order - b.order,
            defaultSortOrder: 'ascend',
          },
          { title: '状态', render: (_, r) => <StateTag value={r.enabled ? '启用' : '停用'} /> },
          { title: '版本', render: (_, r) => 'V' + (r.history.length + 1) },
          {
            title: '操作',
            render: (_, r) => (
              <Button
                type="link"
                onClick={() => {
                  pick(w.dictionaries.indexOf(r))
                  edit(r)
                }}
              >
                编辑与历史
              </Button>
            ),
          },
        ]}
      />
      {row && (
        <Diff
          title="字典项"
          blocked={
            !row.type.trim() || !row.code.trim() || !row.label.trim()
              ? '必填字段不能为空'
              : index < 0 && list.some((x) => x.type === row.type && x.code === row.code)
                ? '同类型编码重复'
                : ''
          }
          close={() => edit(undefined)}
          save={(why) =>
            commit(
              '字典修订',
              row.code + ' · ' + why,
              (_, x) => {
                if (index < 0) x.dictionaries.push(row)
                else
                  x.dictionaries[index] = { ...row, history: [...row.history, x.dictionaries[index].label] }
              },
              product,
            )
          }
        >
          {(['type', 'code', 'label'] as const).map((k, i) => (
            <Field name={['类型', '编码', '标签'][i]} key={k}>
              <Input
                disabled={index >= 0 && i < 2}
                value={row[k]}
                onChange={(e) => edit({ ...row, [k]: e.target.value })}
              />
            </Field>
          ))}
          <Space>
            排序
            <InputNumber value={row.order} min={0} onChange={(n) => edit({ ...row, order: n || 0 })} />
            <Checkbox checked={row.enabled} onChange={(e) => edit({ ...row, enabled: e.target.checked })}>
              启用
            </Checkbox>
          </Space>
          <small>历史标签 {row.history.join(' → ') || '无'}</small>
        </Diff>
      )}
    </>
  )
}
