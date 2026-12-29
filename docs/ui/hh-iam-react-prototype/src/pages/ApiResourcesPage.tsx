import { useState } from 'react'
import { Card, Select, Input, Tree, Button, Descriptions, Tag, Alert } from 'antd'
import { GridList, Heading, Split, Diff, Field, useHH } from '../shell/context'
import { A, actionKey, options, Resource } from '../config/mockData'
import { IdentityCheck } from '../components/IdentityCheck'
export function Resources() {
  const { s, commit } = useHH()
  const [product, choose] = useState(A)
  const [key, pick] = useState('')
  const [q, search] = useState('')
  const [mode, open] = useState('')
  const [ok, verify] = useState(false)
  const rows = s.resources.filter((r) => r.product === product)
  const modules = [...new Set(rows.map((r) => r.module))]
  const filtered = rows.filter((r) => JSON.stringify(r).includes(q))
  const current = filtered.find((r) => actionKey(r) === key) || filtered[0]
  const begin = (m: string) => {
    open(m)
    verify(false)
    change({ product, module: '合成记录', action: '归档记录', method: 'POST', path: '/records/{id}/archive' })
  }
  const [draft, change] = useState<Resource>({ product, module: '', action: '', method: 'GET', path: '' })
  const removal = mode === '移除资源'
  const target = removal && current ? current : draft
  const same = rows.find((r) => actionKey(r) === actionKey(target))
  const affected = Object.values(s.spaces)
    .flatMap((w) => w.roles)
    .filter((r) => r.product === product && r.actions.includes(actionKey(target))).length
  const block = removal
    ? affected
      ? '仍有角色引用，请先撤销授权'
      : ''
    : !target.module.trim() || !target.action.trim() || !/^\/[\w{}\-/]+$/.test(target.path)
      ? '请补齐模块、动作和接口路径'
      : same && (same.path !== target.path || same.method !== target.method)
        ? '已有绑定与清单不一致，不能覆盖'
        : rows.some((r) => r !== same && r.method === target.method && r.path === target.path)
          ? '方法与路径重复'
          : ''
  return (
    <>
      <Heading
        desc="按产品核对菜单、功能与 API 绑定，新资源默认不授予任何角色"
        extra={
          <>
            <Select
              options={options(s.apps.filter((a) => !a.machine).map((x) => x.name))}
              value={product}
              onChange={(p) => {
                choose(p)
                pick('')
                search('')
              }}
            />
            <Button type="primary" onClick={() => begin('扫描注册')}>
              扫描注册
            </Button>
          </>
        }
      />
      <Split
        label="选择资源"
        side={
          <Card title="资源目录" variant="borderless">
            <Input.Search allowClear placeholder="搜索资源或接口" onChange={(e) => search(e.target.value)} />
            <Tree
              key={product + rows.length}
              blockNode
              defaultExpandAll
              selectedKeys={current ? [actionKey(current)] : []}
              onSelect={(k) => pick(String(k[0]))}
              treeData={modules
                .map((m) => ({
                  title: m,
                  key: m,
                  selectable: false,
                  children: filtered
                    .filter((r) => r.module === m)
                    .map((r) => ({ key: actionKey(r), title: r.action })),
                }))
                .filter((x) => x.children.length)}
            />
          </Card>
        }
      >
        <div className="hh-stack">
          <Card
            title="资源详情"
            variant="borderless"
            extra={<Button onClick={() => begin('同步资源清单')}>同步资源清单</Button>}
          >
            {current ? (
              <Descriptions
                column={1}
                items={[
                  { label: '资源标识', children: actionKey(current) },
                  { label: '所属产品', children: product },
                  { label: '接口绑定', children: current.method + ' ' + current.path },
                ]}
              />
            ) : (
              '无匹配的资源'
            )}
          </Card>
          <GridList
            rows={filtered}
            filter={false}
            tools={<b>已绑定接口</b>}
            columns={[
              {
                title: '动作',
                render: (_, r) => (
                  <Button type="link" onClick={() => pick(actionKey(r))}>
                    {r.action}
                  </Button>
                ),
              },
              { title: '方法', render: (_, r) => <Tag color="blue">{r.method}</Tag> },
              { title: '路径', dataIndex: 'path' },
              {
                title: '操作',
                render: (_, r) => (
                  <Button
                    type="link"
                    danger
                    onClick={() => {
                      pick(actionKey(r))
                      begin('移除资源')
                    }}
                  >
                    移除
                  </Button>
                ),
              },
            ]}
          />
        </div>
      </Split>
      {mode && (
        <Diff
          title={mode + ' · 差异预览'}
          close={() => open('')}
          blocked={block || (!ok ? '请先完成托管验证' : '')}
          save={(why) =>
            commit(
              mode,
              actionKey(target) + ' · ' + why,
              (d) => {
                if (removal)
                  d.resources = d.resources.filter(
                    (r) => !(r.product === product && actionKey(r) === actionKey(target)),
                  )
                else if (!same) d.resources.push(target)
              },
              product,
            )
          }
        >
          {!removal && (
            <>
              {(['module', 'action', 'path'] as const).map((k, i) => (
                <Field name={['模块', '功能动作', '接口路径'][i]} key={k}>
                  <Input value={draft[k]} onChange={(e) => change({ ...draft, [k]: e.target.value })} />
                </Field>
              ))}
              <Select
                value={draft.method}
                onChange={(method) => change({ ...draft, method })}
                options={options(['GET', 'POST', 'PATCH', 'DELETE'])}
              />
            </>
          )}
          <Alert
            title={
              (removal ? '移除 1 项' : same ? '已存在，重复同步不新增' : '新增 1 项，授权 0 人') +
              ' · 关联角色 ' +
              affected
            }
            description={actionKey(target) + ' · ' + target.method + ' ' + target.path}
            type="info"
          />
          <IdentityCheck ok={ok} onReady={verify} />
        </Diff>
      )}
    </>
  )
}
