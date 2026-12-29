import { useState } from 'react'
import {
  Input,
  Select,
  Space,
  Button,
  Card,
  Tree,
  Drawer,
  Steps,
  Alert,
  Descriptions,
  InputNumber,
  Checkbox,
  Empty,
} from 'antd'
import { Heading, GridList, Add, Diff, useHH, Field, StateTag, Split, useDraft } from '../shell/context'
import {
  tenant,
  workspace,
  person,
  Person,
  Dept,
  options,
  inOrg,
  now,
  type Audit as AuditRecord,
} from '../config/mockData'
export function Tenants() {
  const { s, commit, compact, path } = useHH()
  const [selected, pick] = useState(path === '/identity.tenants.detail' ? s.tenants[0].name : '')
  const [mode, open] = useState('')
  const [name, type] = useState('')
  const [fail, toggle] = useState(false)
  const row = s.tenants.find((t) => t.name === selected)
  const exists = s.tenants.some((t) => t.name === name.trim())
  const create = mode === '新建企业'
  const recover = mode === '模拟最后管理员失效'
  useDraft(!!mode)
  return (
    <>
      <Heading
        desc="管理企业生命周期、初始化与管理员绑定"
        extra={
          <Add
            onClick={() => {
              pick('')
              type('')
              toggle(false)
              open('新建企业')
            }}
          >
            新建企业
          </Add>
        }
      />
      <div className="hh-stats">
        {['全部企业', '已激活', '暂停', '初始化失败'].map((v, i) => {
          const count = s.tenants.filter((t) => !i || t.status === v).length
          const share = s.tenants.length ? Math.round((100 * count) / s.tenants.length) : 0
          return (
            <Card key={v} title={v} variant="borderless">
              <div className="stat-label">企业数</div>
              <strong>{count}</strong>
              <div className="stat-bar" aria-hidden="true">
                <div className="stat-rail">
                  <i style={{ width: share + '%' }} />
                </div>
              </div>
              <div className="stat-foot">
                占全部企业<span>{share}%</span>
              </div>
            </Card>
          )
        })}
      </div>
      <GridList
        rows={s.tenants}
        placeholder="搜索企业或状态"
        columns={[
          { title: '企业名称', dataIndex: 'name' },
          { title: '开通进度', render: (_, r) => r.step + ' / 3' },
          { title: '状态', render: (_, r) => <StateTag value={r.status} /> },
          { title: '版本', dataIndex: 'version' },
          {
            title: '操作',
            render: (_, r) => (
              <Space wrap>
                <Button type="link" onClick={() => pick(r.name)}>
                  详情
                </Button>
                <Button
                  type="link"
                  onClick={() => {
                    pick(r.name)
                    open(r.status === '已激活' ? '暂停' : r.status === '暂停' ? '恢复' : '从失败步骤重试')
                  }}
                >
                  {r.status === '已激活' ? '暂停' : r.status === '暂停' ? '恢复' : '重试'}
                </Button>
              </Space>
            ),
          },
        ]}
      />
      <Drawer title={selected} size={compact ? '100%' : 560} open={!!row && !mode} onClose={() => pick('')}>
        {row && (
          <div className="hh-stack">
            <Steps
              orientation="vertical"
              current={row.step}
              status={row.step < 3 ? 'error' : 'finish'}
              items={['创建默认组织 · 总部', '绑定管理员 · ' + row.admin, '激活并开通产品'].map((title) => ({
                title,
              }))}
            />
            {row.step < 3 && <Alert title="管理员绑定回执中断，重试将复用原组织。" type="error" />}
            {row.recovery ? (
              <Alert
                type="warning"
                title="最后一位管理员已撤权，恢复受限"
                description="接替人须独立核验，不能自动提升其他成员。"
              />
            ) : (
              row.status === '已激活' && (
                <Button danger onClick={() => open('模拟最后管理员失效')}>
                  模拟最后管理员失效
                </Button>
              )
            )}
            <Alert
              title="归档预检"
              description={
                row.status === '暂停'
                  ? '已暂停，仍需独立核验留存和引用。本次未删除任何数据。'
                  : '需要先暂停企业。此入口只提供检查。'
              }
              showIcon
            />
            <Button
              onClick={() =>
                open(row.status === '已激活' ? '暂停' : row.status === '暂停' ? '恢复' : '从失败步骤重试')
              }
            >
              {row.status === '已激活' ? '暂停' : row.status === '暂停' ? '恢复' : '从失败步骤重试'}
            </Button>
          </div>
        )}
      </Drawer>
      {mode && (
        <Diff
          title={mode}
          close={() => open('')}
          blocked={create ? (!name.trim() ? '请输入企业名称' : exists ? '企业已存在' : '') : ''}
          save={(why) =>
            commit(
              mode,
              (create ? name : selected) + ' · ' + why,
              (d) => {
                if (create) {
                  const n = name.trim()
                  if (d.spaces[n]) throw Error('企业名称不可用')
                  d.tenants.push(tenant(n, fail ? '初始化失败' : '已激活'))
                  d.spaces[n] = workspace(n)
                } else {
                  const t = d.tenants.find((x) => x.name === selected)!
                  if (t.version !== row?.version) throw Error('版本过期')
                  if (recover) {
                    t.recovery = true
                    d.spaces[selected].people.find((p) => p.name === t.admin)!.active = false
                    d.spaces[selected].version++
                  } else {
                    t.status = mode === '暂停' ? '暂停' : '已激活'
                    t.step = 3
                  }
                  t.version++
                }
              },
              '平台',
            )
          }
        >
          {create ? (
            <>
              <Field name="企业名称">
                <Input value={name} maxLength={36} onChange={(e) => type(e.target.value)} />
              </Field>
              <p>默认组织为总部，首位管理员绑定到合成成员林晓。</p>
              <Checkbox checked={fail} onChange={(e) => toggle(e.target.checked)}>
                模拟管理员绑定中断
              </Checkbox>
            </>
          ) : (
            <p>
              {selected} · V{row?.version} →{' '}
              {recover
                ? '立即撤回管理员访问资格，当前样本无法自行恢复。'
                : mode === '暂停'
                  ? '暂停后受限入口立即不可用'
                  : '完成初始化并恢复入口'}
            </p>
          )}
        </Diff>
      )}
    </>
  )
}
type Branch = { key: string; title: string; children: Branch[] }
function tree(orgs: Dept[], parent = ''): Branch[] {
  return orgs
    .filter((d) => d.parent === parent)
    .map((d) => ({ key: d.name, title: d.name, children: tree(orgs, d.name) }))
}
export function Directory() {
  const { w, commit, compact, go, path } = useHH()
  const [dept, select] = useState('总部')
  const [mode, open] = useState('')
  const [draft, edit] = useState<Person>(person(''))
  const [detail, show] = useState(path === '/identity.members.detail' ? w.people[0]?.name || '' : '')
  const [name, type] = useState('')
  const [parent, move] = useState('')
  const [q, search] = useState('')
  const orgs = w.orgs.map((x) => x.name)
  const selected = w.people.find((x) => x.name === detail)
  const org = mode.endsWith('部门')
  const adding = mode.startsWith('新增')
  const begin = (mode: string, p = person('', dept)) => {
    type('')
    move(dept)
    open(mode)
    edit({ ...p })
  }
  const block = org
    ? adding
      ? !name.trim() || orgs.includes(name.trim())
        ? '请使用新的部门名称'
        : ''
      : inOrg(w, parent, dept)
        ? '不能将部门移动到自身或其下级'
        : ''
    : !draft.name.trim() || !draft.post.trim()
      ? '姓名与岗位必填'
      : adding && w.people.some((x) => x.name === draft.name.trim())
        ? '成员已存在'
        : draft.extra.includes(draft.dept)
          ? '主职不能重复兼职'
          : draft.start && draft.end && draft.start >= draft.end
            ? '结束时间必须晚于开始时间'
            : ''
  useDraft(!!mode)
  return (
    <>
      <Heading
        desc="组织架构、主兼职和任职记录 · 北京时间 UTC+8"
        extra={
          <>
            <Button onClick={() => begin('新增部门')}>新增部门</Button>
            <Add onClick={() => begin('新增成员')}>新增成员</Add>
          </>
        }
      />
      <Split
        label="选择部门"
        side={
          <Card title="组织架构" variant="borderless">
            <Input.Search placeholder="查找部门" allowClear onChange={(e) => search(e.target.value)} />
            {q ? (
              orgs
                .filter((x) => x.includes(q))
                .map((x) => (
                  <button className="hh-choice" key={x} onClick={() => select(x)}>
                    {x}
                  </button>
                ))
            ) : (
              <Tree
                blockNode
                defaultExpandAll
                selectedKeys={[dept]}
                treeData={tree(w.orgs)}
                onSelect={(k) => k.length && select(String(k[0]))}
              />
            )}
          </Card>
        }
      >
        <GridList
          rows={w.people.filter((m) => [m.dept, ...m.extra].some((d) => inOrg(w, d, dept)))}
          tools={
            <>
              <b>{dept} · 含下级</b>
              {dept !== '总部' && (
                <Button
                  onClick={() => {
                    begin('移动部门')
                    move(w.orgs.find((x) => x.name === dept)!.parent)
                  }}
                >
                  移动部门
                </Button>
              )}
            </>
          }
          columns={[
            { title: '成员', dataIndex: 'name' },
            { title: '主职', render: (_, m) => m.dept + ' · ' + m.post },
            { title: '兼职', render: (_, m) => m.extra.join('、') || '—' },
            { title: '状态', render: (_, m) => <StateTag value={m.active ? '启用' : '停用'} /> },
            {
              title: '操作',
              render: (_, m) => (
                <Space wrap>
                  <Button type="link" onClick={() => show(m.name)}>
                    详情
                  </Button>
                  <Button type="link" onClick={() => begin('调岗与任职', m)}>
                    调岗
                  </Button>
                  <Button
                    type="link"
                    disabled={m.name === '林晓'}
                    onClick={() => begin(m.active ? '停用成员' : '启用成员', { ...m, active: !m.active })}
                  >
                    {m.active ? '停用' : '启用'}
                  </Button>
                </Space>
              ),
            },
          ]}
        />
      </Split>
      <Drawer
        title={detail + ' · 成员详情'}
        size={compact ? '100%' : 560}
        open={!!selected}
        onClose={() => show('')}
      >
        {selected && (
          <div className="hh-stack">
            <p>
              用户池 {selected.pool} · {selected.dept} / {selected.post}
            </p>
            <p>
              任职 {selected.start || '即时'} 至 {selected.end || '长期'}（UTC+8）
            </p>
            <p>
              角色{' '}
              {w.roles
                .filter((r) => r.members.includes(detail))
                .map((r) => r.name)
                .join('、') || '无'}
            </p>
            <Button onClick={() => go('/manage/roles')}>管理授权</Button>
            <b>任职历史</b>
            {selected.history.map((x, i) => (
              <p key={i}>{x}</p>
            ))}
            {!selected.history.length && <Empty description="无历史调岗" />}
          </div>
        )}
      </Drawer>
      {mode && (
        <Diff
          title={mode}
          blocked={block}
          close={() => open('')}
          save={(why) =>
            commit(mode, (org ? name || dept : draft.name) + ' · ' + why, (_, x) => {
              if (org) {
                if (adding) x.orgs.push({ name: name.trim(), parent })
                else x.orgs.find((d) => d.name === dept)!.parent = parent
              } else if (adding) x.people.push({ ...draft, name: draft.name.trim() })
              else {
                const m = x.people.find((p) => p.name === draft.name)!
                Object.assign(m, {
                  ...draft,
                  history: [
                    now() +
                      ' · ' +
                      m.dept +
                      '/' +
                      m.post +
                      ' → ' +
                      draft.dept +
                      '/' +
                      draft.post +
                      ' · ' +
                      mode,
                    ...m.history,
                  ],
                })
              }
              x.version++
            })
          }
        >
          {org ? (
            <>
              {adding ? (
                <Field name="部门名称">
                  <Input value={name} onChange={(e) => type(e.target.value)} />
                </Field>
              ) : (
                <b>移动 {dept}</b>
              )}
              <Field name="上级部门">
                <Select options={options(orgs)} value={parent} onChange={move} />
              </Field>
            </>
          ) : mode.endsWith('成员') && !adding ? (
            <p>{draft.name} · 变更只影响当前企业。</p>
          ) : (
            <>
              <Field name="成员姓名">
                <Input
                  disabled={!adding}
                  value={draft.name}
                  onChange={(e) => edit({ ...draft, name: e.target.value })}
                />
              </Field>
              {adding && (
                <Field name="所属用户池">
                  <Select
                    value={draft.pool}
                    onChange={(pool) => edit({ ...draft, pool })}
                    options={options(['P', 'Q'])}
                  />
                </Field>
              )}
              <Field name="主职部门">
                <Select
                  value={draft.dept}
                  options={options(orgs)}
                  onChange={(dept) => edit({ ...draft, dept })}
                />
              </Field>
              <Field name="岗位">
                <Input value={draft.post} onChange={(e) => edit({ ...draft, post: e.target.value })} />
              </Field>
              <Field name="兼职部门">
                <Select
                  mode="multiple"
                  value={draft.extra}
                  options={options(orgs.filter((x) => x !== draft.dept))}
                  onChange={(extra) => edit({ ...draft, extra })}
                />
              </Field>
              <Times value={draft} set={(v) => edit({ ...draft, ...v })} />
            </>
          )}
        </Diff>
      )}
    </>
  )
}
export function Times({
  value,
  set,
}: {
  value: { start: string; end: string }
  set: (x: { start: string; end: string }) => void
}) {
  return (
    <div className="hh-stack">
      <small>北京时间 UTC+8，含开始、不含结束。留空表示不限。</small>
      {(['start', 'end'] as const).map((k) => (
        <Field key={k} name={k === 'start' ? '开始时间' : '结束时间'}>
          <Input
            type="datetime-local"
            value={value[k].replace(' ', 'T')}
            onChange={(e) =>
              set({ start: value.start, end: value.end, [k]: e.target.value.replace('T', ' ') })
            }
          />
        </Field>
      ))}
    </div>
  )
}
export function Audit() {
  const { s, w, commit, compact } = useHH()
  const [detail, show] = useState<AuditRecord>()
  const [days, change] = useState(w.retention)
  const [visible, open] = useState(false)
  const [filter, choose] = useState('全部结果')
  const platform = s.persona === 'platform'
  const rows = s.audits.filter((a) => a.tenant === (platform ? '平台' : s.tenant))
  return (
    <>
      <Heading
        desc="按请求号、产品、操作人或日期查找脱敏记录 · UTC+8"
        extra={
          !platform && (
            <Button
              onClick={() => {
                change(w.retention)
                open(true)
              }}
            >
              留存预览
            </Button>
          )
        }
      />
      <GridList
        rows={rows.filter((r) => filter === '全部结果' || r.result === filter)}
        placeholder="搜索请求号、动作或日期"
        tools={<Select value={filter} options={options(['全部结果', '成功', '拒绝'])} onChange={choose} />}
        columns={[
          { title: '请求号', dataIndex: 'id' },
          { title: '时间', dataIndex: 'time' },
          { title: '操作人', dataIndex: 'actor' },
          { title: '产品', dataIndex: 'product' },
          { title: '操作', dataIndex: 'action' },
          { title: '结果', render: (_, r) => <StateTag value={r.result} /> },
          {
            title: '详情',
            render: (_, r) => (
              <Button type="link" onClick={() => show(r)}>
                查看详情
              </Button>
            ),
          },
        ]}
      />
      <Drawer title="审计详情" size={compact ? '100%' : 560} open={!!detail} onClose={() => show(undefined)}>
        {detail && (
          <Descriptions
            column={1}
            items={[
              { label: '请求号', children: detail.id },
              { label: '动作', children: detail.action },
              { label: '企业', children: detail.tenant },
              { label: '变更摘要', children: detail.detail },
              { label: '时间', children: detail.time },
            ]}
          />
        )}
      </Drawer>
      {visible && (
        <Diff
          title="留存策略预览"
          close={() => open(false)}
          blocked={days === w.retention || days < 1 ? '调整天数后可提交策略' : ''}
          save={(why) =>
            commit('留存策略', w.retention + ' → ' + days + ' 天 · ' + why, (_, x) => {
              x.retention = days
            })
          }
        >
          <p>
            原策略 {w.retention} 天 →{' '}
            <InputNumber min={1} max={3650} value={days} onChange={(v) => change(v || 0)} /> 天
          </p>
          <Alert title="当前合成记录均在留存期内。预览和保存均不会删除数据。" type="info" />
        </Diff>
      )}
    </>
  )
}
