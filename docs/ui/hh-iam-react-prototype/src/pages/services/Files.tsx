import { useState } from 'react'
import { Alert, Button, Card, Drawer, Input, Space, Tag, Upload, Progress } from 'antd'
import { UploadOutlined } from '@ant-design/icons'
import { Heading, GridList, Field, Diff, useHH } from '../../shell/context'
import { uid, assigned } from '../../config/mockData'
import { download } from './shared'

export function Files({ embedded = false }: { embedded?: boolean }) {
  const { s, w, commit, message, user } = useHH()
  const [id, select] = useState('')
  const [mode, open] = useState('')
  const [ref, type] = useState('')
  const [old, saveOld] = useState<{ id: string; ref: string }>()
  const used = w.files.reduce((n, f) => n + f.size, 0)
  const quota = 5242880
  const available = assigned(s, user, s.product).flatMap((r) => r.actions)
  const manage = s.persona === 'tenant' && !embedded
  const upload = manage || available.includes('附件:上传文件')
  const read = manage || available.includes('附件:下载文件')
  const visible = w.files.filter((f) => manage || ((read || upload) && f.owner === user))
  const file = visible.find((f) => f.id === id)
  const get = (id: string, ref: string) => {
    const f = visible.find((f) => f.id === id)
    if (!read || !f || !f.refs.includes(ref)) {
      message.error('无下载权限或原引用已解除')
      return
    }
    download(f.file || new Blob(['HH Framework sample file']), f.name)
  }
  const add = (f: File) => {
    if (!upload) return false
    if (f.size + used > quota || f.size === 0) {
      message.error('文件为空或超出 5 MB 配额')
      return false
    }
    commit('上传临时文件', f.size + ' B', (_, x) => {
      x.files.unshift({
        id: uid(),
        name: f.name,
        file: f,
        owner: user,
        size: f.size,
        refs: [],
        expired: false,
      })
    })
    return false
  }
  const tools = (
    <Space wrap>
      {upload && (
        <Upload showUploadList={false} beforeUpload={add}>
          <Button icon={<UploadOutlined />}>本地选择文件</Button>
        </Upload>
      )}
      {manage && <Button onClick={() => open('清理预览')}>清理预览</Button>}
      {old && <Button onClick={() => get(old.id, old.ref)}>重试原引用</Button>}
    </Space>
  )
  return (
    <div className="hh-stack">
      {!embedded && <Heading desc="文件仅保留在当前页面内存中，请使用合成样本" extra={tools} />}
      {embedded && tools}
      <Card
        variant="borderless"
        title={embedded ? '附件操作' : '租户配额'}
        extra={manage ? <Tag>{used} B / 5 MB</Tag> : undefined}
      >
        {manage ? (
          <Progress percent={Math.round((used / quota) * 100)} />
        ) : (
          <small>
            {read ? '允许下载' : '无下载授权'} · {upload ? '允许上传' : '无上传授权'}
          </small>
        )}
      </Card>
      <GridList
        rows={visible}
        columns={[
          { title: '文件', dataIndex: 'name' },
          { title: '大小', render: (_, f) => f.size + ' B' },
          { title: '类型', render: (_, f) => f.file?.type || 'text/plain' },
          { title: '引用数', render: (_, f) => f.refs.length },
          { title: '状态', render: (_, f) => (f.refs.length ? '已绑定' : f.expired ? '已过期' : '临时') },
          {
            title: '操作',
            render: (_, f) => (
              <Space wrap>
                <Button
                  type="link"
                  onClick={() => {
                    select(f.id)
                    open('查看引用')
                  }}
                >
                  查看引用
                </Button>
                {upload && !f.expired && (
                  <Button
                    type="link"
                    onClick={() => {
                      type('')
                      select(f.id)
                      open('绑定引用')
                    }}
                  >
                    绑定
                  </Button>
                )}
                {manage && !f.refs.length && !f.expired && (
                  <Button
                    type="link"
                    onClick={() =>
                      commit('模拟到期', f.id, (_, x) => {
                        x.files.find((v) => v.id === f.id)!.expired = true
                      })
                    }
                  >
                    模拟到期
                  </Button>
                )}
              </Space>
            ),
          },
        ]}
      />
      <Drawer open={mode === '查看引用'} title={file?.name} onClose={() => open('')}>
        {file?.refs.map((r) => (
          <div className="hh-toolbar" key={r}>
            {r}
            <Button disabled={!read} onClick={() => get(id, r)}>
              下载
            </Button>
            {upload && (
              <Button
                danger
                onClick={() => {
                  type(r)
                  open('解除引用')
                }}
              >
                解除引用
              </Button>
            )}
          </div>
        ))}
        {!file?.refs.length && '无有效引用，下载已禁用'}
      </Drawer>
      <Drawer open={mode === '清理预览'} title="过期且无引用" onClose={() => open('')}>
        <Alert type="info" title="仅预览，不删除文件" />
        {visible
          .filter((f) => f.expired && !f.refs.length)
          .map((f) => (
            <p key={f.id}>{f.name}</p>
          ))}
        <p>符合条件 {visible.filter((f) => f.expired && !f.refs.length).length} 件</p>
      </Drawer>
      {file && ['绑定引用', '解除引用'].includes(mode) && (
        <Diff
          title={mode}
          blocked={!ref.trim() ? '请填写对象与用途' : ''}
          close={() => open('')}
          save={(why) => {
            const ok = commit(mode, id + ' · ' + why, (_, x) => {
              const f = x.files.find((v) => v.id === id)!
              if (mode === '解除引用') f.refs = f.refs.filter((v) => v !== ref)
              else f.refs = [...new Set([...f.refs, ref.trim()])]
            })
            if (ok && mode === '解除引用') saveOld({ id, ref })
            return ok
          }}
        >
          <p>
            {file.name} · {file.refs.length} 个引用
          </p>
          <Field name="对象与用途">
            <Input disabled={mode === '解除引用'} value={ref} onChange={(e) => type(e.target.value)} />
          </Field>
        </Diff>
      )}
    </div>
  )
}
