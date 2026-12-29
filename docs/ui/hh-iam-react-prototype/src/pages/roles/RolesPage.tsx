import { useState } from 'react'
import { Input, Button, Card, Tag, Space, Tabs, Checkbox, Select, Empty, Alert } from 'antd'
import { SafetyCertificateOutlined, SearchOutlined, PlusOutlined, HistoryOutlined, DownOutlined, EditOutlined, StopOutlined, RightOutlined } from '@ant-design/icons'
import { DesignIcon } from '../../components/DesignIcon'
import { Role, newRole, options, fields, forMember, entitled, deliver, stamp } from '../../config/mockData'
import { Heading, useHH, useDraft, Split, Diff, Field } from '../../shell/context'
import { Times } from '../DirectoryPages'
import { AdminScopePage } from '../AdminScopePage'
import { Typography } from 'antd'
import { selectRoleGroups, conflicts } from './roleUtils'
import { RoleListPanel } from './RoleListPanel'

const { Text } = Typography

export function RolesPage() {
  const { s, w, go, guard, user, commit, path } = useHH()
  const roles =
    path === '/access.roles'
      ? [...w.roles].sort(
          (a, b) => Number(a.product.startsWith('接入方')) - Number(b.product.startsWith('接入方')),
        )
      : w.roles
  const [role, edit] = useState(roles[0])
  const activeRole = role.id
  const initial = roles.find((r) => r.id === activeRole)!
  const [tab, setTab] = useState('permissions')
  const [subject, focus] = useState('')
  const [preview, show] = useState(false)
  const [stale, setStale] = useState(false)
  const [fresh, create] = useState<Role>()
  const [searchRole, setSearchRole] = useState('')
  const [searchPerm, setSearchPerm] = useState('')
  const [onlyChanged, setOnlyChanged] = useState(false)
  const [filter, select] = useState('全部权限')
  const resources = s.resources.filter((r) => r.product === role.product)
  const permissionModules = [...new Set(resources.map((r) => r.module))].map((id) => ({
    id,
    name: id,
    actions: resources.filter((r) => r.module === id).map((r) => r.action),
  }))
  const [expanded, setExpanded] = useState(permissionModules.map((x) => x.id))
  const getRoleMembers = (id: string) => roles.find((r) => r.id === id)?.members || []
  const members = role.members
  const current = role.actions,
    baseline = initial.actions
  const changed = JSON.stringify(role) !== JSON.stringify(initial) ? 1 : 0
  const update = (part: Partial<Role>) => edit((prev) => ({ ...prev, ...part }))
  const scope = forMember(role, subject)
  const policy = (v: Partial<Pick<Role, 'scope' | 'org' | 'fields' | 'start' | 'end'>>) => {
    if (!subject) {
      update(v)
      return
    }
    const { scope: range, org, fields, start, end } = scope
    update({ overrides: { ...role.overrides, [subject]: { scope: range, org, fields, start, end, ...v } } })
  }
  const target = (
    <Field name="授权对象">
      <Select
        value={subject}
        onChange={focus}
        options={[
          { label: '默认策略（未单独指定的成员）', value: '' },
          ...members.map((m) => ({ value: m, label: m + (role.overrides[m] ? ' · 独立策略' : '') })),
        ]}
      />
    </Field>
  )
  const changeMembers = (next: string[]) => {
    if (!next.includes(subject)) focus('')
    update({
      members: next,
      overrides: Object.fromEntries(Object.entries(role.overrides).filter(([k]) => next.includes(k))),
    })
  }

  const changeRole = (id: string) => {
    if (id !== activeRole)
      guard(() => {
        const next = roles.find((r) => r.id === id)!
        edit(next)
        focus('')
        setOnlyChanged(false)
        setSearchPerm('')
        select('全部权限')
        setExpanded(s.resources.filter((r) => r.product === next.product).map((r) => r.module))
      })
  }
  useDraft(!!changed || !!fresh)
  const [roleStatus, setRoleStatus] = useState<'all' | 'enabled' | 'disabled'>('all')
  const [closedGroups, setClosedGroups] = useState<string[]>([])
  const roleGroups = selectRoleGroups(roles, searchRole, roleStatus)
  const filteredRoleCount = roleGroups.reduce((n, g) => n + g.items.length, 0)
  const isRoleFiltered = !!searchRole.trim() || roleStatus !== 'all'
  const added = current.filter((x) => !baseline.includes(x))
  const removed = baseline.filter((x) => !current.includes(x))

  const modules = permissionModules
    .map((m) => ({
      ...m,
      actions: m.actions.filter((a) => {
        const key = m.id + ':' + a
        return (
          (a + m.id).includes(searchPerm) &&
          (!onlyChanged || added.includes(key) || removed.includes(key)) &&
          (filter === '全部权限' || current.includes(key) === (filter === '已勾选'))
        )
      }),
    }))
    .filter((m) => m.actions.length)
  const toggleModule = (id: string, items: string[], checked: boolean) => {
    const keys = items.map((a) => id + ':' + a)
    update({
      actions: checked ? [...new Set([...current, ...keys])] : current.filter((x) => !keys.includes(x)),
    })
  }
  const toggle = (key: string, checked: boolean) =>
    update({ actions: checked ? [...current, key] : current.filter((k) => k !== key) })
  const rejected = members.filter((m) => m === user || !entitled(s, m, role.product) || conflicts(w, role, m))
  const before = initial.enabled ? initial.members : [],
    after = role.enabled ? members : []
  const plus = after.filter((x) => !before.includes(x) || added.length)
  const minus = before.filter((x) => !after.includes(x) || removed.length)
  const people = [...new Set([...before, ...after])]
  const summary =
    '新增 ' +
    added.length +
    ' 项 / ' +
    plus.length +
    ' 人，撤回 ' +
    removed.length +
    ' 项 / ' +
    minus.length +
    ' 人，共 ' +
    people.length +
    ' 人'
  const invalid = members.some((m) => {
    const v = forMember(role, m)
    return v.end && (v.end <= stamp() || v.start >= v.end)
  })
    ? '成员的起止时间无效或已过期'
    : !role.name.trim()
      ? '角色名不能为空'
      : role.start && role.end && role.start >= role.end
        ? '起止时间无效'
        : role.end && role.end <= stamp()
          ? '授权结束时间已过'
          : rejected.length
            ? '受阻 ' + rejected.join('、') + ' · 职责互斥、无有效任职或超出可授范围，整批未写入'
            : stale
              ? '授权版本已变化，请关闭后重新预览'
              : ''
  return (
    <>
      <Heading
        desc="按产品管理功能、成员、记录范围与字段授权"
        extra={
          <>
            <Button icon={<HistoryOutlined />} onClick={() => go('/audit')}>
              授权记录
            </Button>
            <Button
              type="primary"
              icon={<PlusOutlined />}
              onClick={() =>
                guard(() => {
                  edit(initial)
                  create(newRole('', '', role.product))
                })
              }
            >
              新建角色
            </Button>
          </>
        }
      />
      <div className="role-workspace">
        <Split
          label="选择角色"
          side={
            <RoleListPanel
              roles={roles}
              roleGroups={roleGroups}
              closedGroups={closedGroups}
              setClosedGroups={setClosedGroups}
              searchRole={searchRole}
              setSearchRole={setSearchRole}
              roleStatus={roleStatus}
              setRoleStatus={setRoleStatus}
              isRoleFiltered={isRoleFiltered}
              filteredRoleCount={filteredRoleCount}
              activeRole={activeRole}
              changed={changed}
              getRoleMembers={getRoleMembers}
              changeRole={changeRole}
            />
          }
        >
          <Card className="role-main" variant="borderless">
            <div className="role-info">
              <div className="role-emblem">
                <SafetyCertificateOutlined />
              </div>
              <div className="role-info-copy">
                <div className="role-name-line">
                  <b>{role.name}</b>
                  <Tag color={role.enabled ? 'success' : 'default'}>{role.enabled ? '已启用' : '已停用'}</Tag>
                  <Text type="secondary">{role.code}</Text>
                </div>
                <Text type="secondary">{role.product}</Text>
              </div>

              <Space wrap>
                <Button icon={<EditOutlined />} onClick={() => setTab('info')}>
                  编辑角色
                </Button>
                <Button
                  danger={role.enabled}
                  icon={<StopOutlined />}
                  onClick={() => update({ enabled: !role.enabled })}
                >
                  {role.enabled ? '停用' : '启用'}
                </Button>
              </Space>
            </div>
            <div className="role-summary">
              <span>
                关联成员 <b>{members.length}</b>
              </span>
              <span>
                已保存权限 <b>{baseline.length}</b>
              </span>
              <span>
                所属产品 <b>{role.product}</b>
              </span>
              <Tag color={changed ? 'warning' : 'default'}>{changed ? '有未保存变更' : '无待保存变更'}</Tag>
            </div>
            {isRoleFiltered && !roleGroups.some((g) => g.items.some((r) => r.id === activeRole)) && (
              <Alert
                className="role-filter-notice"
                type="info"
                showIcon
                title="当前角色不在筛选结果中，详情仍保留。可清除筛选或选择其他角色。"
              />
            )}
            <Tabs
              activeKey={tab}
              onChange={setTab}
              items={[
                { key: 'permissions', label: '功能权限' },
                {
                  key: 'members',
                  label: (
                    <>
                      角色成员 <Tag>{members.length}</Tag>
                    </>
                  ),
                },

                { key: 'info', label: '角色信息' },
                { key: 'data', label: '数据范围' },
                { key: 'fields', label: '字段权限' },
                { key: 'limits', label: '分级管理与互斥' },
              ]}
            />
            {tab === 'permissions' && (
              <>
                <div className="perm-toolbar">
                  <Tag color="blue">{role.product}</Tag>
                  <Input
                    prefix={<SearchOutlined />}
                    placeholder="搜索权限名称或标识"
                    value={searchPerm}
                    onChange={(e) => setSearchPerm(e.target.value)}
                    allowClear
                  />

                  <Select
                    aria-label="权限筛选"
                    value={filter}
                    style={{ width: 128 }}
                    options={options(['全部权限', '已勾选', '未勾选'])}
                    onChange={select}
                  />
                  <Checkbox checked={onlyChanged} onChange={(e) => setOnlyChanged(e.target.checked)}>
                    仅看变更
                  </Checkbox>
                  <Button
                    type="link"
                    onClick={() => setExpanded(expanded.length ? [] : permissionModules.map((x) => x.id))}
                  >
                    {expanded.length ? '收起全部' : '展开全部'}
                  </Button>
                </div>
                <div className="permission-grid">
                  <div className="permission-head">
                    <div>功能模块</div>
                    <div>功能权限</div>
                  </div>
                  {modules.map((m) => {
                    const keys = m.actions.map((a) => `${m.id}:${a}`),
                      count = keys.filter((k) => current.includes(k)).length,
                      isOpen = expanded.includes(m.id)
                    return (
                      <div className="permission-row" key={m.id}>
                        <div className="permission-module-cell">
                          <Button
                            aria-label={'展开或收起' + m.name}
                            type="text"
                            size="small"
                            icon={isOpen ? <DownOutlined /> : <RightOutlined />}
                            onClick={() =>
                              setExpanded((p) => (isOpen ? p.filter((x) => x !== m.id) : [...p, m.id]))
                            }
                          />
                          <Checkbox
                            aria-label={'选择' + m.name}
                            checked={count === keys.length && keys.length > 0}
                            indeterminate={count > 0 && count < keys.length}
                            onChange={(e) => toggleModule(m.id, m.actions, e.target.checked)}
                          />
                          <div>
                            <b>{m.name}</b>
                            <small>
                              {count} / {keys.length} 已选
                            </small>
                          </div>
                        </div>
                        <div className="permission-actions">
                          {isOpen ? (
                            m.actions.map((a) => {
                              const key = `${m.id}:${a}`
                              const val = current.includes(key)
                              const diff = val !== baseline.includes(key)
                              return (
                                <div className="permission-check" key={key}>
                                  <Checkbox checked={val} onChange={(e) => toggle(key, e.target.checked)}>
                                    {a}
                                  </Checkbox>
                                  {diff && <i className={val ? 'diff-add' : 'diff-remove'} />}
                                </div>
                              )
                            })
                          ) : (
                            <Text type="secondary">已折叠 · {count} 项已选</Text>
                          )}
                        </div>
                      </div>
                    )
                  })}
                  {!modules.length && <Empty description="没有匹配的权限" />}
                </div>
              </>
            )}
            {tab === 'members' && (
              <div className="tab-content hh-stack">
                <Field name="角色成员 · 多选授予，取消选择即撤回">
                  <Select
                    mode="multiple"
                    value={members}
                    options={w.people.map((p) => ({
                      value: p.name,
                      label: p.name + ' · ' + p.dept,
                      disabled: user === p.name,
                    }))}
                    onChange={changeMembers}
                  />
                </Field>
                <Space wrap>
                  {w.orgs.map((o) => (
                    <Button
                      key={o.name}
                      onClick={() =>
                        update({
                          members: [
                            ...new Set([
                              ...members,
                              ...w.people
                                .filter((p) => p.dept === o.name && p.name !== user)
                                .map((p) => p.name),
                            ]),
                          ],
                        })
                      }
                    >
                      按组添加 · {o.name}
                    </Button>
                  ))}
                </Space>
                {target}
                <Times value={scope} set={policy} />
                {rejected.length > 0 && <Alert type="warning" title={'受阻成员 · ' + rejected.join('、')} />}
              </div>
            )}
            {tab === 'info' && (
              <div className="tab-content hh-stack">
                <Field name="角色名称">
                  <Input value={role.name} onChange={(e) => update({ name: e.target.value })} />
                </Field>
                <p>
                  {role.code} · {role.product} · V{role.version}
                </p>
              </div>
            )}
            {tab === 'data' && (
              <div className="tab-content hh-stack">
                {target}
                <Field name="任职组织起点">
                  <Select
                    value={scope.org}
                    options={options(w.orgs.map((x) => x.name))}
                    onChange={(org) => policy({ org })}
                  />
                </Field>
                <Field name="记录范围">
                  <Select
                    value={scope.scope}
                    options={options(['仅本人', '本部门', '本部门及下级'])}
                    onChange={(scope) => policy({ scope })}
                  />
                </Field>
                <small>按当前授予匹配记录，字段策略只作用于命中的记录。</small>
              </div>
            )}
            {tab === 'fields' && (
              <div className="tab-content">
                {target}
                <p>可读字段 · 未勾选的字段不对该角色返回</p>
                <Checkbox.Group
                  options={fields}
                  value={scope.fields}
                  onChange={(fields) => policy({ fields })}
                />
              </div>
            )}
            {tab === 'limits' && <AdminScopePage />}
            <div className="save-bar">
              <div>
                {changed ? (
                  <Space>
                    <b>待保存变更</b>
                    <Tag color="success">新增 {added.length}</Tag>
                    <Tag color="error">撤销 {removed.length}</Tag>
                    <Text type="secondary">保存后将更新授权版本</Text>
                  </Space>
                ) : (
                  <Text type="secondary">
                    <DesignIcon name="CheckCircle" className="saved-icon" />
                    已授权 {current.length} / {permissionModules.reduce((n, m) => n + m.actions.length, 0)} 项
                    · {permissionModules.length} 个模块
                  </Text>
                )}
              </div>
              <Space>
                <Button
                  disabled={!changed}
                  onClick={() => {
                    edit(initial)
                    focus('')
                  }}
                >
                  取消更改
                </Button>
                <Button
                  type="primary"
                  disabled={!changed}
                  onClick={() => {
                    setStale(false)
                    show(true)
                  }}
                >
                  保存更改
                </Button>
              </Space>
            </div>
          </Card>
        </Split>
      </div>
      {preview && (
        <Diff
          title="保存权限变更"
          close={() => show(false)}
          blocked={invalid}
          save={(why) => {
            const next = { ...role, name: role.name.trim(), version: role.version + 1 }
            const ok = commit(
              '授权变更',
              role.name + ' · ' + summary + ' · ' + why,
              (_, x) => {
                const i = x.roles.findIndex((r) => r.id === role.id)
                if (
                  stale ||
                  x.roles[i].version !== role.version ||
                  members.some((m) => conflicts(x, role, m))
                )
                  throw Error('版本或职责已变化，请重新预览')
                x.roles[i] = next
                x.version++
                people.forEach((m) => deliver(x, m, '角色权限变更', role.name + ' · V' + next.version))
              },
              role.product,
            )
            if (ok) edit(next)
            return ok
          }}
        >
          <b>
            {initial.name} → {role.name} · V{role.version} · {role.enabled ? '启用' : '停用'}
          </b>
          <p>
            {summary} · 未变动作 {baseline.length - removed.length} · 受阻 {rejected.length} 人
          </p>
          <p>
            新增 {added.join('、') || '无'}
            <br />
            撤回 {removed.join('、') || '无'}
          </p>
          <p>
            成员 {members.join('、') || '无'} · {role.org} / {role.scope} ·{' '}
            {role.fields.join('、') || '无可见字段'}
          </p>
          {Object.entries(role.overrides).map(([name, g]) => (
            <small key={name}>
              {name} · {g.org} / {g.scope} · {g.fields.join('、') || '无可见字段'} · {g.start || '即时'} 至{' '}
              {g.end || '长期'}
            </small>
          ))}
          <p>
            UTC+8 · {role.start || '即时'} 至 {role.end || '长期'}（不含结束）
          </p>
          {!!rejected.length && (
            <Button
              onClick={() => {
                changeMembers(members.filter((m) => !rejected.includes(m)))
                show(false)
              }}
            >
              剔除受阻成员并返回重审
            </Button>
          )}
          <Checkbox checked={stale} onChange={(e) => setStale(e.target.checked)}>
            模拟并发版本冲突
          </Checkbox>
        </Diff>
      )}
      {fresh && (
        <Diff
          title="新建角色"
          close={() => create(undefined)}
          blocked={
            !fresh.name.trim() || !/^[a-z][a-z0-9_]*$/.test(fresh.code)
              ? '请填写名称和小写英文编码'
              : roles.some((r) => r.code === fresh.code)
                ? '编码已存在'
                : ''
          }
          save={(why) => {
            const ok = commit(
              '新建角色',
              fresh.name + ' · ' + why,
              (_, x) => {
                x.roles.push(fresh)
                x.version++
              },
              fresh.product,
            )
            if (ok) {
              edit(fresh)
              focus('')
              setTab('permissions')
              setSearchRole('')
              setOnlyChanged(false)
              setSearchPerm('')
              setClosedGroups([])
              setRoleStatus('all')
            }
            return ok
          }}
        >
          <Field name="名称">
            <Input value={fresh.name} onChange={(e) => create({ ...fresh, name: e.target.value })} />
          </Field>
          <Field name="编码">
            <Input value={fresh.code} onChange={(e) => create({ ...fresh, code: e.target.value })} />
          </Field>
          <Field name="所属产品">
            <Select
              value={fresh.product}
              options={options(s.apps.filter((a) => !a.machine).map((a) => a.name))}
              onChange={(product) => create({ ...fresh, product })}
            />
          </Field>
          <Alert title="默认无成员、无权限" type="info" />
        </Diff>
      )}
    </>
  )
}
