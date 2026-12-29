import { useState } from 'react'
import { Button, Card, Select, Space, Alert, Tag } from 'antd'
import { AppstoreOutlined, RightOutlined } from '@ant-design/icons'
import { Heading, useHH, Field, home } from '../shell/context'
import { active, canUse, personas } from '../config/mockData'
export function Switcher() {
  const { s, user, go, switchApp } = useHH()
  const [org, choose] = useState(s.tenant)
  const global = ['release', 'platform'].includes(s.persona)
  const entries = s.apps.filter((a) => canUse({ ...s, tenant: org }, a.name))
  const tenants = s.tenants.filter(
    (t) =>
      t.status === '已激活' && s.spaces[t.name].people.some((p) => p.name === user && p.active && active(p)),
  )
  return (
    <div className="hh-single">
      <Heading desc="选择后仅更新当前标签页，其他窗口保持原来的身份和入口。" />
      <Card
        variant="borderless"
        title={user + ' · ' + personas[s.persona]}
        extra={<Tag>用户池 {s.pool}</Tag>}
      >
        <div className="hh-stack">
          {!global && (
            <Field name="企业与任职组织">
              <Select
                aria-label="选择企业"
                options={tenants.map((t) => ({
                  value: t.name,
                  label: t.name + ' · ' + s.spaces[t.name].people.find((p) => p.name === user)?.dept,
                }))}
                value={tenants.some((t) => t.name === org) ? org : undefined}
                placeholder="请选择可用企业"
                onChange={choose}
              />
            </Field>
          )}
          {(global || tenants.some((t) => t.name === org)) && (
            <button
              className="hh-choice"
              onClick={() =>
                switchApp(home(s.persona), (d) => {
                  d.tenant = org
                  d.offline = false
                  d.product = entries[0]?.name || d.product
                })
              }
            >
              <AppstoreOutlined />
              <b>{global ? personas[s.persona] : '管理与个人工作台'}</b>
              <small>{global ? '独立入口' : org}</small>
              <RightOutlined />
            </button>
          )}
          {!global &&
            entries.map((a) => (
              <button
                className="hh-choice"
                key={a.name}
                onClick={() =>
                  switchApp('/demo', (d) => {
                    d.tenant = org
                    d.product = a.name
                    d.offline = false
                  })
                }
              >
                <AppstoreOutlined />
                <b>{a.name}</b>
                <small>
                  {a.entry} · {a.env}
                </small>
                <RightOutlined />
              </button>
            ))}
          {!entries.length && !global && <Alert showIcon type="info" title="当前无可用的外部应用" />}
          <Space wrap>
            <Button onClick={() => go('/login')}>切换用户池</Button>
            <Button onClick={() => go('/')}>返回运行概览</Button>
          </Space>
        </div>
      </Card>
    </div>
  )
}
