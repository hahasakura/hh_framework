import { useState } from 'react'
import { Select, Button, Space, Checkbox } from 'antd'
import { useHH, Field, Diff, GridList } from '../shell/context'
import { Admin, options } from '../config/mockData'
import { IdentityCheck } from '../components/IdentityCheck'
export function AdminScopePage({ section = 'both' }: { section?: 'both' | 'sod' | 'admins' } = {}) {
  const { w, user, commit } = useHH()
  const [mode, open] = useState('')
  const [admin, edit] = useState<Admin>({ member: '', org: '', roles: [], delegate: false })
  const [ids, choose] = useState<string[]>([])
  const [ok, verify] = useState(false)
  const roles = w.roles.map((r) => ({ value: r.id, label: r.product + ' · ' + r.name }))
  const name = (id: string) => roles.find((r) => r.value === id)?.label
  const rules = mode === '新增互斥规则'
  const count = w.people.filter((p) =>
    ids.every((id) => w.roles.find((r) => r.id === id)?.members.includes(p.name)),
  ).length
  return (
    <div className="hh-stack tab-content">
      <Space wrap>
        {section !== 'admins' && (
          <Button
            onClick={() => {
              choose([])
              open('新增互斥规则')
            }}
          >
            新增互斥规则
          </Button>
        )}
        {section !== 'sod' && (
          <Button
            onClick={() => {
              verify(false)
              edit({ member: '', org: '', roles: [], delegate: false })
              open('设置分级管理员')
            }}
          >
            设置分级管理员
          </Button>
        )}
      </Space>
      {section !== 'admins' && (
        <GridList
          filter={section === 'sod'}
          rows={w.rules}
          columns={[
            { title: '职责一', render: (_, r) => name(r.a) },
            { title: '职责二', render: (_, r) => name(r.b) },
            {
              title: '操作',
              render: (_, r) => (
                <Button
                  danger
                  type="link"
                  onClick={() => {
                    choose([r.a, r.b])
                    open('删除互斥规则')
                  }}
                >
                  删除
                </Button>
              ),
            },
          ]}
        />
      )}
      {section !== 'sod' && (
        <GridList
          rows={w.admins}
          filter={section === 'admins'}
          columns={[
            { title: '分级管理员', dataIndex: 'member' },
            {
              title: '管理的应用',
              render: (_, r) =>
                [
                  ...new Set(w.roles.filter((role) => r.roles.includes(role.id)).map((role) => role.product)),
                ].join('、'),
            },
            { title: '范围', dataIndex: 'org' },
            { title: '可授角色', render: (_, r) => r.roles.map(name).join('、') },
            { title: '转授', render: (_, r) => (r.delegate ? '允许' : '禁止') },
            {
              title: '操作',
              render: (_, r) => (
                <Space>
                  <Button
                    type="link"
                    onClick={() => {
                      edit(r)
                      verify(false)
                      open('设置分级管理员')
                    }}
                  >
                    编辑
                  </Button>
                  <Button
                    type="link"
                    onClick={() => {
                      edit(r)
                      verify(false)
                      open('移除管理员')
                    }}
                  >
                    移除
                  </Button>
                </Space>
              ),
            },
          ]}
        />
      )}
      {mode && (
        <Diff
          title={mode}
          close={() => open('')}
          blocked={
            rules
              ? ids.length !== 2
                ? '请选择两个角色'
                : w.rules.some((r) => ids.includes(r.a) && ids.includes(r.b))
                  ? '重复规则'
                  : count
                    ? '存在 ' + count + ' 位冲突成员，先撤回冲突授予'
                    : ''
              : mode.includes('管理员') && (!ok || !admin.member || !admin.org || !admin.roles.length)
                ? '请完成范围和身份核验'
                : ''
          }
          save={(why) =>
            commit(mode, why, (_, x) => {
              if (rules) x.rules.push({ a: ids[0], b: ids[1] })
              else if (mode.includes('规则'))
                x.rules = x.rules.filter((r) => r.a !== ids[0] || r.b !== ids[1])
              else {
                x.admins = x.admins.filter((a) => a.member !== admin.member)
                if (mode.startsWith('设置')) x.admins.push(admin)
              }
              x.version++
            })
          }
        >
          {rules ? (
            <Select mode="multiple" maxCount={2} value={ids} onChange={choose} options={roles} />
          ) : mode.includes('规则') ? (
            <p>{ids.map(name).join(' × ')}</p>
          ) : (
            <>
              {mode.startsWith('设置') ? (
                <>
                  <Field name="成员">
                    <Select
                      value={admin.member || undefined}
                      options={options(
                        w.people.filter((m) => m.active && m.name !== user).map((m) => m.name),
                      )}
                      onChange={(member) => edit({ ...admin, member })}
                    />
                  </Field>
                  <Field name="管理组织">
                    <Select
                      value={admin.org || undefined}
                      options={options(w.orgs.map((d) => d.name))}
                      onChange={(org) => edit({ ...admin, org })}
                    />
                  </Field>
                  <Field name="可授角色（限定产品，不含平台治理）">
                    <Select
                      mode="multiple"
                      options={roles}
                      value={admin.roles}
                      onChange={(roles) => edit({ ...admin, roles })}
                    />
                  </Field>
                  <Checkbox
                    checked={admin.delegate}
                    onChange={(e) => edit({ ...admin, delegate: e.target.checked })}
                  >
                    允许在范围内转授
                  </Checkbox>
                </>
              ) : (
                admin.member
              )}
              <IdentityCheck ok={ok} onReady={verify} />
            </>
          )}
        </Diff>
      )}
    </div>
  )
}
