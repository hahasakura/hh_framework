import { useState } from 'react'
import { Button, Card, InputNumber, Select, Switch } from 'antd'
import { Heading, GridList, Field, Diff, useHH, useDraft } from '../../shell/context'
import { options } from '../../config/mockData'

export function Settings() {
  const { w, commit } = useHH()
  const [key, select] = useState('单页条数')
  const [level, choose] = useState('租户')
  const [value, edit] = useState('')
  const [visible, show] = useState(false)
  const history = w.revisions.filter((r) => r.key === key && r.level === level)
  const base = w.revisions.filter((r) => r.key === key && r.level === '租户').at(-1)!
  const current = history.at(-1) || base
  const numeric = key === '单页条数'
  useDraft(!!value && value !== current.value)
  return (
    <div className="hh-single">
      <Heading desc="产品未配置时继承租户值，恢复历史设置会生成新修订" />
      <Card variant="borderless">
        <div className="hh-stack">
          <Field name="设置层级">
            <Select
              options={options(['租户', '接入方 A', '接入方 B'])}
              value={level}
              onChange={(v) => {
                choose(v)
                edit('')
              }}
            />
          </Field>
          <Field name="参数">
            <Select
              options={options(['单页条数', '允许导出'])}
              value={key}
              onChange={(v) => {
                select(v)
                edit('')
              }}
            />
          </Field>
          <p>
            {numeric ? '整数' : '开关'} · 来源 {current.level} · 当前值 {current.value} · V{current.version}
          </p>
          {numeric ? (
            <InputNumber
              min={1}
              max={100}
              precision={0}
              value={Number(value || current.value)}
              onChange={(v) => edit(String(v || 1))}
            />
          ) : (
            <div>
              <Switch
                checkedChildren="开启"
                unCheckedChildren="关闭"
                checked={(value || current.value) === '开启'}
                onChange={(v) => edit(v ? '开启' : '关闭')}
              />
            </div>
          )}
          <Button type="primary" disabled={!value || value === current.value} onClick={() => show(true)}>
            预览变更
          </Button>
          <GridList
            rows={history}
            filter={false}
            columns={[
              { title: '修订', dataIndex: 'version' },
              { title: '值', dataIndex: 'value' },
              {
                title: '操作',
                render: (_, r) => (
                  <Button
                    type="link"
                    disabled={current === r}
                    onClick={() => {
                      edit(r.value)
                      show(true)
                    }}
                  >
                    恢复此版本
                  </Button>
                ),
              },
            ]}
          />
        </div>
      </Card>
      {visible && (
        <Diff
          title="设置差异"
          close={() => show(false)}
          save={(why) => {
            const ok = commit('参数修订', key + ' ' + current.value + ' → ' + value + ' · ' + why, (_, x) => {
              x.revisions.push({ level, key, value, version: history.length + 1 })
            })
            if (ok) edit('')
            return ok
          }}
        >
          <p>
            {level} · {key} · {current.value} → {value} · 新版本 V{history.length + 1}
          </p>
        </Diff>
      )}
    </div>
  )
}
