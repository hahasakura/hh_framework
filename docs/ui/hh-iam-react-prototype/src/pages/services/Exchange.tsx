import { useState } from 'react'
import { Alert, Button, Card, Checkbox, Input, Upload } from 'antd'
import { Heading, GridList, StateTag, useHH, useDraft } from '../../shell/context'
import { uid, Workspace, fields } from '../../config/mockData'
import { download } from './shared'

const csv = (v: string) => '"' + v.replace(/^[=+@-]/, "'$&").replaceAll('"', '""') + '"'

function exportState(w: Workspace, product: string) {
  const revisions = w.revisions.filter((r) => r.key === '允许导出')
  return (revisions.filter((r) => r.level === product).at(-1) ||
    revisions.filter((r) => r.level === '租户').at(-1))!
}

export function Exchange() {
  const { s, w, commit, path, message } = useHH()
  const [columns, choose] = useState(['编号', '名称'])
  const [source, input] = useState('编号,名称\n003,合成记录三')
  const [filename, file] = useState('示例.csv')
  const [preview, view] = useState('')
  const [stale, toggle] = useState(false)
  const [reason, text] = useState('')
  const [busy, loading] = useState(false)
  const key = s.tenant + '|' + w.version
  const exporting = path.endsWith('exports')
  const rule = exportState(w, s.product)
  const scope = key + '|' + rule.level + '|' + rule.version
  const allowed = rule.value === '开启'
  const rows = source.trim().split(/\r?\n/)
  const errors = rows[0]?.trim() !== '编号,名称' ? ['第 1 行 · 模板 V1 要求列名为 编号,名称'] : []
  if (rows.length < 2) errors.push('没有数据行')
  const seen = new Set(w.records.map((r) => r.id))
  const items = rows.slice(1).map((row, i) => {
    const [id, name, ...rest] = row.split(',').map((x) => x.trim())
    if (!id || !name || rest.length || !/^[\w-]+$/.test(id) || /^[=+@-]/.test(name))
      errors.push('第 ' + (i + 2) + ' 行 · 列数或格式错误')
    else if (seen.has(id)) errors.push('第 ' + (i + 2) + ' 行 · 编号重复')
    seen.add(id)
    return { id, name, contact: '—' }
  })
  const invalidate = () => {
    view('')
    toggle(false)
    text('')
  }
  useDraft(!!preview)
  const save = () => {
    if (errors.length || !preview || !reason.trim()) return
    const rollback = stale || preview !== key
    commit(rollback ? '导入回滚' : '批量导入', items.length + ' 行 · ' + reason, (_, x) => {
      if (!rollback) x.records.push(...items)
      x.imports.unshift({
        id: uid(),
        count: items.length,
        status: rollback ? '权限变化 · 整批回滚' : '已完成',
        errors: [],
      })
    })
    invalidate()
  }
  if (exporting)
    return (
      <div className="hh-single hh-stack">
        <Heading desc="合成记录 · 生成与下载时分别检查授权范围" />
        <Card variant="borderless" title={'导出 ' + w.records.length + ' 条记录'}>
          <div className="hh-stack">
            <Checkbox.Group value={columns} options={fields} onChange={choose} />
            {!allowed && <Alert type="warning" title="当前层级已关闭导出" />}
            <Button
              type="primary"
              disabled={!columns.length || !allowed}
              onClick={() =>
                commit('创建导出', columns.join('、'), (_, x) => {
                  const data = [
                    columns.map(csv).join(','),
                    ...x.records.map((r) =>
                      columns.map((c) => csv([r.id, r.name, r.contact][fields.indexOf(c)])).join(','),
                    ),
                  ].join('\r\n')
                  x.exports.unshift({ id: uid(), cols: columns, scope, status: '等待回执', data })
                })
              }
            >
              创建导出
            </Button>
          </div>
        </Card>
        <GridList
          rows={w.exports}
          columns={[
            { title: '任务', dataIndex: 'id' },
            { title: '字段', render: (_, r) => r.cols.join('、') },
            {
              title: '状态',
              render: (_, r) => (
                <StateTag value={r.scope !== scope || !allowed ? '已失效，请重建' : r.status} />
              ),
            },
            {
              title: '操作',
              render: (_, r) => (
                <Button
                  disabled={r.scope !== scope || !allowed}
                  onClick={() => {
                    if (r.status === '已完成')
                      download(new Blob(['\uFEFF', r.data], { type: 'text/csv' }), 'samples.csv')
                    else
                      commit('导出回执', r.id, (_, x) => {
                        x.exports.find((y) => y.id === r.id)!.status = '已完成'
                      })
                  }}
                >
                  {r.status === '已完成' ? '下载' : '查执行结果'}
                </Button>
              ),
            },
          ]}
        />
      </div>
    )
  return (
    <div className="hh-single hh-stack">
      <Heading desc="模板 V1 · UTF-8 两列 CSV，每行一条，不含嵌入逗号" />
      <Card
        title={filename}
        variant="borderless"
        extra={
          <Upload
            accept=".csv"
            showUploadList={false}
            beforeUpload={(f) => {
              if (f.size > 1048576) {
                message.error('上限 1 MB')
                return false
              }
              loading(true)
              invalidate()
              f.text()
                .then((content) => {
                  input(content)
                  file(f.name)
                })
                .catch(() => message.error('文件读取失败'))
                .finally(() => loading(false))
              return false
            }}
          >
            <Button disabled={busy}>选择 CSV</Button>
          </Upload>
        }
      >
        <div className="hh-stack">
          <Input.TextArea
            rows={5}
            disabled={busy}
            value={source}
            onChange={(e) => {
              input(e.target.value)
              invalidate()
            }}
          />
          <Button
            disabled={busy}
            onClick={() => {
              view(key)
              if (errors.length)
                commit('导入试校验', errors.length + ' 处错误', (_, x) =>
                  x.imports.unshift({ id: uid(), count: items.length, status: '校验失败', errors }),
                )
            }}
          >
            试校验
          </Button>
          {preview &&
            (errors.length ? (
              <Alert
                type="error"
                title={'错误 ' + errors.length + ' 处，整批未写入'}
                description={errors.slice(0, 8).join('；')}
              />
            ) : (
              <>
                <Alert
                  type="success"
                  showIcon
                  title={'新增 ' + items.length + ' 行 · 校验通过 · 权限 V' + w.version}
                />
                <Checkbox checked={stale} onChange={(e) => toggle(e.target.checked)}>
                  模拟确认前权限变化
                </Checkbox>
                <Input placeholder="导入原因" value={reason} onChange={(e) => text(e.target.value)} />
                <Button type="primary" disabled={!reason.trim()} onClick={save}>
                  确认导入
                </Button>
              </>
            ))}
        </div>
      </Card>
      <GridList
        rows={w.imports}
        columns={[
          { title: '批次', dataIndex: 'id' },
          { title: '行数', dataIndex: 'count' },
          { title: '结果', render: (_, r) => <StateTag value={r.status} /> },
          {
            title: '错误回执',
            render: (_, r) =>
              r.errors.length ? (
                <Button type="link" onClick={() => download(new Blob([r.errors.join('\n')]), 'errors.txt')}>
                  下载回执
                </Button>
              ) : (
                '—'
              ),
          },
        ]}
      />
    </div>
  )
}
