import { useState } from 'react'
import { Button, Card, Tag, Select, Empty, Alert } from 'antd'
import { options, assigned, actionKey, inOrg, canUse } from '../../config/mockData'
import { Heading, useHH, Field } from '../../shell/context'
import { pages, allowed } from '../../config/navigation'

export function Permissions() {
  const { s, w, user, go } = useHH()
  const [product, select] = useState('')
  const delegated = w.admins.find((a) => a.member === user)
  const entries = s.apps.filter((a) => canUse(s, a.name))
  const roles = assigned(s, user, product)
  return (
    <div className="hh-single">
      <Heading
        desc={'当前身份 ' + user + ' · 授权版本 V' + w.version}
        extra={<Button onClick={() => go('/switch')}>切换应用与租户</Button>}
      />
      <Card variant="borderless">
        <div className="my-permission-body">
          <div className="permission-products">
            {['', ...entries.map((e) => e.name)].map((v) => (
              <button
                key={v}
                className={'product-choice ' + (product === v ? 'active' : '')}
                onClick={() => select(v)}
              >
                {v || '当前工作台'}
              </button>
            ))}
          </div>
          <div className="permission-detail">
            <b>{product || '已授权入口'}</b>
            {!product ? (
              <>
                <p>
                  {pages
                    .filter((p) => p.access !== 'public' && allowed(s, p))
                    .map((p) => p.label)
                    .join('、')}
                </p>
                {delegated && (
                  <Alert
                    type="info"
                    title={'分级管理范围 · ' + delegated.org}
                    description={
                      '可授角色 ' +
                      w.roles
                        .filter((r) => delegated.roles.includes(r.id))
                        .map((r) => r.name)
                        .join('、') +
                      (delegated.delegate ? ' · 允许转授' : ' · 禁止转授')
                    }
                  />
                )}
              </>
            ) : roles.length ? (
              roles.map((r) => (
                <section key={r.id}>
                  <h4>{r.name}</h4>
                  <p>
                    {r.org} · {r.scope} · {r.fields.join('、')}
                  </p>
                  {r.actions.map((a) => (
                    <Tag key={a}>{a}</Tag>
                  ))}
                </section>
              ))
            ) : (
              <Empty description="仅允许进入，未授予业务动作" />
            )}
          </div>
        </div>
      </Card>
    </div>
  )
}

export function Diagnostics() {
  const { w, s } = useHH()
  const [name, select] = useState('周宁')
  const [product, pick] = useState(s.product)
  const items = s.resources.filter((r) => r.product === product).map(actionKey)
  const [key, choose] = useState(items[0])
  const [org, move] = useState('运营组')
  const [owner, setOwner] = useState('周宁')
  const [shown, show] = useState(false)
  const roles = assigned(s, name, product).filter(
    (r) =>
      r.actions.includes(key) &&
      (r.scope === '仅本人' ? owner === name : r.scope === '本部门' ? r.org === org : inOrg(w, org, r.org)),
  )
  return (
    <div className="hh-single">
      <Heading desc="核对受管成员的有效任职、对象归属与授权来源" />
      <Card variant="borderless">
        <div className="hh-stack">
          <Field name="受管成员">
            <Select
              value={name}
              options={options(w.people.map((m) => m.name))}
              onChange={(v) => {
                select(v)
                show(false)
              }}
            />
          </Field>
          <Field name="产品">
            <Select
              value={product}
              options={options(s.apps.filter((a) => !a.machine).map((a) => a.name))}
              onChange={(v) => {
                pick(v)
                choose('')
                show(false)
              }}
            />
          </Field>
          <Field name="资源动作">
            <Select
              value={key || undefined}
              options={options(items)}
              onChange={(v) => {
                choose(v)
                show(false)
              }}
            />
          </Field>
          <Field name="对象组织">
            <Select
              value={org}
              options={options(w.orgs.map((d) => d.name))}
              onChange={(v) => {
                move(v)
                show(false)
              }}
            />
          </Field>
          <Field name="对象所有人">
            <Select
              value={owner}
              options={options(w.people.map((m) => m.name))}
              onChange={(v) => {
                setOwner(v)
                show(false)
              }}
            />
          </Field>
          <Button type="primary" disabled={!key} onClick={() => show(true)}>
            查询判定
          </Button>
          {shown && (
            <Alert
              showIcon
              type={roles.length ? 'success' : 'warning'}
              title={(roles.length ? '允许' : '拒绝') + ' · V' + w.version}
              description={
                roles.length
                  ? roles
                      .map((r) => r.name + ' / ' + r.scope + ' / 可见字段 ' + (r.fields.join('、') || '无'))
                      .join('，')
                  : '无有效授予、身份已失效或对象不在授权范围'
              }
            />
          )}
        </div>
      </Card>
    </div>
  )
}
