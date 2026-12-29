import { useState } from 'react'
import { Button, Drawer, Space, Select, Input, Tag, Descriptions, Checkbox, Alert } from 'antd'
import { ScanOutlined } from '@ant-design/icons'
import { Heading, GridList, Field, Add, useHH, Diff, StateTag } from '../shell/context'
import sample from '../config/iamSamples.json'
import { now, uid, options } from '../config/mockData'
import { IdentityCheck } from '../components/IdentityCheck'
export function ApiList() {
  const { s, commit } = useHH()
  type API = (typeof s.apiCatalog)[number]
  const [view, pick] = useState<API>()
  const [draft, edit] = useState<API>()
  const [mode, open] = useState('')
  const [ids, choose] = useState<string[]>([])
  const [ok, verify] = useState(false)
  const [platform, filter] = useState('全部平台')
  const [status, select] = useState('全部状态')
  const platforms = [...new Set(s.apiCatalog.map((a) => a.platform))]
  const scan = sample.scan.filter((a) => !s.apiCatalog.some((x) => x.code === a.code))
  const blocked =
    mode === '扫描注册'
      ? !ids.length
        ? '请选择待登记的接口'
        : !ok
          ? '请先核验身份'
          : ''
      : !draft
        ? ''
        : mode === '删除接口'
          ? draft.boundRoles.length
            ? '接口仍有关联角色，禁止删除'
            : ''
          : !draft.name.trim() || !draft.code.trim() || !draft.path.startsWith('/')
            ? '请填写名称、编码与路径'
            : s.apiCatalog.some(
                  (a) =>
                    a.key !== draft.key &&
                    (a.code === draft.code ||
                      (a.platform === draft.platform && a.method === draft.method && a.path === draft.path)),
                )
              ? '接口编码或方法路径重复'
              : ''
  return (
    <>
      <Heading
        desc="维护平台接口、动作与角色绑定"
        extra={
          <>
            <Button
              icon={<ScanOutlined />}
              onClick={() => {
                verify(false)
                choose([])
                open('扫描注册')
              }}
            >
              扫描注册
            </Button>
            <Add
              onClick={() => {
                edit({
                  key: uid(),
                  name: '',
                  code: '',
                  platform: platforms[0] || '统一身份认证平台',
                  method: 'GET',
                  path: '/',
                  source: '手工登记',
                  action: '读取',
                  status: '待核实',
                  boundRoles: [],
                  updated: now(),
                  desc: '',
                })
                open('新增接口')
              }}
            >
              新增接口
            </Add>
          </>
        }
      />
      <GridList
        rows={s.apiCatalog.filter(
          (a) =>
            (platform === '全部平台' || a.platform === platform) &&
            (status === '全部状态' || a.status === status),
        )}
        placeholder="搜索名称、编码或路径"
        tools={
          <>
            <Select value={platform} options={options(['全部平台', ...platforms])} onChange={filter} />
            <Select
              value={status}
              options={options(['全部状态', '启用', '停用', '待核实'])}
              onChange={select}
            />
          </>
        }
        columns={[
          {
            title: '接口',
            render: (_, a) => (
              <>
                {a.name}
                <small className="subline">{a.code}</small>
              </>
            ),
          },
          {
            title: '路径',
            render: (_, a) => (
              <>
                <Tag color="blue">{a.method}</Tag>
                {a.path}
              </>
            ),
          },
          { title: '动作', dataIndex: 'action' },
          { title: '绑定', render: (_, a) => a.boundRoles.length },
          { title: '状态', render: (_, a) => <StateTag value={a.status} /> },
          {
            title: '操作',
            render: (_, a) => (
              <Space wrap>
                <Button type="link" onClick={() => pick(a)}>
                  查看
                </Button>
                {['编辑', '删除'].map((v) => (
                  <Button
                    key={v}
                    danger={v === '删除'}
                    type="link"
                    onClick={() => {
                      edit(a)
                      open(v + '接口')
                    }}
                  >
                    {v}
                  </Button>
                ))}
              </Space>
            ),
          },
        ]}
      />
      <Drawer title="接口详情" open={!!view} onClose={() => pick(undefined)}>
        {view && (
          <Descriptions
            column={1}
            items={[
              { label: '平台', children: view.platform },
              { label: '名称', children: view.name },
              { label: '编码', children: view.code },
              { label: '路径', children: view.method + ' ' + view.path },
              { label: '来源', children: view.source },
              { label: '绑定角色', children: view.boundRoles.join('、') || '无' },
              { label: '说明', children: view.desc },
              { label: '更新时间', children: view.updated },
            ]}
          />
        )}
      </Drawer>
      {mode && (
        <Diff
          title={mode}
          close={() => {
            open('')
            edit(undefined)
          }}
          blocked={blocked}
          save={(why) =>
            commit(mode, why, (d) => {
              if (mode === '扫描注册') {
                d.apiCatalog.unshift(...scan.filter((a) => ids.includes(a.key)))
                return
              }
              if (!draft) return
              d.apiCatalog = d.apiCatalog.filter((a) => a.key !== draft.key)
              if (mode !== '删除接口') d.apiCatalog.unshift({ ...draft, updated: now() })
            })
          }
        >
          {mode === '扫描注册' ? (
            <>
              <Alert type="info" title={'发现 ' + scan.length + ' 项待注册的模拟声明，新增不授权'} />
              <Checkbox.Group
                value={ids}
                onChange={choose}
                options={scan.map((a) => ({ label: a.name + ' · ' + a.path, value: a.key }))}
              />
              <IdentityCheck ok={ok} onReady={verify} />
            </>
          ) : draft && mode === '删除接口' ? (
            <p>删除 {draft.name}？</p>
          ) : (
            draft && (
              <>
                {(['name', 'code', 'path', 'desc'] as const).map((k, i) => (
                  <Field key={k} name={['接口名称', '接口编码', '路径', '说明'][i]}>
                    <Input value={draft[k]} onChange={(e) => edit({ ...draft, [k]: e.target.value })} />
                  </Field>
                ))}
                {(['platform', 'method', 'action', 'status'] as const).map((k, i) => (
                  <Field key={k} name={['平台', '方法', '动作', '状态'][i]}>
                    <Select
                      value={draft[k]}
                      onChange={(v) => edit({ ...draft, [k]: v })}
                      options={options(
                        [
                          platforms,
                          ['GET', 'POST', 'PUT', 'PATCH', 'DELETE'],
                          ['列表', '读取', '写入', '删除'],
                          ['启用', '停用', '待核实'],
                        ][i],
                      )}
                    />
                  </Field>
                ))}
              </>
            )
          )}
        </Diff>
      )}
    </>
  )
}
