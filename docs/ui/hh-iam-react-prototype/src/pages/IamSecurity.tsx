import { useState } from 'react'
import {
  Button,
  Input,
  Checkbox,
  InputNumber,
  Switch,
  Select,
  Card,
  Alert,
  Descriptions,
  Space,
  Tag,
  Tabs,
  Avatar,
  Drawer,
  QRCode,
} from 'antd'
import {
  ReloadOutlined,
  SafetyCertificateOutlined,
  UserOutlined,
  SmileOutlined,
  MailOutlined,
  MobileOutlined,
  InfoCircleOutlined,
  CheckCircleOutlined,
  KeyOutlined,
} from '@ant-design/icons'
import { Add, Field, Heading, GridList, useHH, useDraft, Diff } from '../shell/context'
import { options, now, uid, personas } from '../config/mockData'
import { IdentityCheck } from '../components/IdentityCheck'

const securityAccounts: Record<keyof typeof personas, string> = {
  tenant: 'lin.xiao',
  member: 'zhou.ning',
  reviewer: 'su.hang',
  other: 'shen.he',
  platform: 'admin',
  release: 'xu.yuan',
}
const base32Chars = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
// 使用 Web Crypto 生成认证器密钥，避免 Math.random 的可预测性
const makeSecret = () => {
  const bytes = new Uint8Array(32)
  globalThis.crypto.getRandomValues(bytes)
  return Array.from(bytes, (b) => base32Chars[b % base32Chars.length]).join('')
}

export function Security() {
  const { s, user, w, commit, message } = useHH()
  const [tab, choose] = useState('profile')
  const [mode, open] = useState('')
  const [ok, confirm] = useState(false)
  const [binding, setBinding] = useState(false)
  const [bindAction, setBindAction] = useState<'开启 MFA' | '重新绑定 MFA'>('开启 MFA')
  const [secret, setSecret] = useState('')
  const [code, inputCode] = useState('')
  const on = w.mfaBound.includes(user)
  const begin = (m: string) => {
    confirm(false)
    open(m)
  }
  const account = securityAccounts[s.persona]
  const startBind = (action: '开启 MFA' | '重新绑定 MFA') => {
    setBindAction(action)
    setSecret(makeSecret())
    inputCode('')
    setBinding(true)
    message.success('绑定信息已生成，请扫码后完成验证')
  }
  const verifyBind = () => {
    if (code.length !== 6) return
    const done = commit(bindAction, '认证器绑定完成', (_, x) => {
      if (!x.mfaBound.includes(user)) x.mfaBound.push(user)
    })
    if (done) {
      setBinding(false)
      inputCode('')
    }
  }
  const otpauth = `otpauth://totp/HH-IAM:${encodeURIComponent(account)}?secret=${secret}&issuer=HH-IAM`
  const profileRows = [
    { icon: <UserOutlined />, label: '登录账号', value: account },
    { icon: <SmileOutlined />, label: '昵称', value: user },
    { icon: <MailOutlined />, label: '邮箱', value: '未设置' },
    { icon: <MobileOutlined />, label: '手机号', value: '未设置' },
    {
      icon: <SafetyCertificateOutlined />,
      label: '多因子认证',
      value: (
        <Space size={8}>
          {on ? '已开启' : '未开启'}
          <Button type="link" className="security-link" onClick={() => choose('mfa')}>
            去设置
          </Button>
        </Space>
      ),
    },
  ]
  const mfaRows = [
    { icon: <MobileOutlined />, label: '认证方式', value: '认证器应用 · 6 位动态验证码' },
    { icon: <SafetyCertificateOutlined />, label: '使用范围', value: '账号登录与敏感操作的身份验证' },
    { icon: <KeyOutlined />, label: '恢复方式', value: '绑定成功后生成一次性恢复码，请妥善保存' },
  ]
  return (
    <div className="hh-single">
      <Heading />
      <Card variant="borderless">
        <Tabs
          activeKey={tab}
          onChange={choose}
          items={[
            { key: 'profile', label: '个人资料' },
            { key: 'mfa', label: 'MFA 设置' },
            { key: 'password', label: '密码修改' },
          ]}
        />
        {tab === 'profile' ? (
          <div className="security-panel">
            <div className="security-head">
              <Avatar size={44}>{user[0]}</Avatar>
              <b>{user}</b>
              <Tag color="success">
                <span className="security-dot" />
                账号正常
              </Tag>
            </div>
            <div className="security-list">
              {profileRows.map((row) => (
                <div className="security-row" key={row.label}>
                  {row.icon}
                  <span>{row.label}</span>
                  <span>{row.value}</span>
                </div>
              ))}
            </div>
            <p className="security-note">邮箱和手机号已脱敏展示。如需变更身份资料，请联系系统管理员完成核验。</p>
          </div>
        ) : tab === 'mfa' ? (
          <div className="security-panel">
            <h2 className="security-section-title">多因子认证</h2>
            <p className="security-section-desc">使用认证器动态验证码保护登录和敏感操作。</p>
            {binding ? (
              <div className="security-bind">
                <div className="security-qr">
                  <div className="security-qr-box">
                    <QRCode value={otpauth} size={132} errorLevel="M" color="#141c30" bgColor="#ffffff" />
                  </div>
                  <span className="security-qr-caption">使用认证器扫码，再输入动态验证码</span>
                </div>
                <div className="security-bind-form">
                  <label className="security-bind-label">手动录入密钥</label>
                  <div className="security-key-box">{secret}</div>
                  <label className="security-bind-label" htmlFor="security-mfa-code">
                    6 位动态验证码
                  </label>
                  <Input
                    id="security-mfa-code"
                    className="security-code-input"
                    value={code}
                    onChange={(e) => inputCode(e.target.value.replace(/\D/g, '').slice(0, 6))}
                    onPressEnter={verifyBind}
                    placeholder="请输入验证码"
                    inputMode="numeric"
                    autoComplete="one-time-code"
                  />
                  <Space wrap>
                    <Button type="primary" disabled={code.length !== 6} onClick={verifyBind}>
                      验证并启用
                    </Button>
                    <Button icon={<ReloadOutlined />} onClick={() => startBind(bindAction)}>
                      重新生成二维码
                    </Button>
                  </Space>
                </div>
              </div>
            ) : (
              <>
                <div className="security-list">
                  {mfaRows.map((row) => (
                    <div className="security-row" key={row.label}>
                      {row.icon}
                      <span>{row.label}</span>
                      <span>{row.value}</span>
                    </div>
                  ))}
                </div>
                {on ? (
                  <div className="security-mfa-tip">
                    <Space className="security-mfa-head">
                      <CheckCircleOutlined style={{ color: 'var(--success)' }} />
                      <b>MFA 已开启</b>
                    </Space>
                    <span>开启后，登录和高风险账号操作需要同时验证动态密码。</span>
                    <Space wrap>
                      <Button onClick={() => startBind('重新绑定 MFA')}>重新绑定</Button>
                      <Button type="primary" danger onClick={() => begin('关闭 MFA')}>
                        关闭 MFA
                      </Button>
                    </Space>
                  </div>
                ) : (
                  <div className="security-mfa-tip">
                    <Space className="security-mfa-head">
                      <InfoCircleOutlined style={{ color: 'var(--brand)' }} />
                      <b>建议开启 MFA</b>
                    </Space>
                    <span>开启后，登录和高风险账号操作需要同时验证动态密码。</span>
                    <Button type="primary" onClick={() => startBind('开启 MFA')}>
                      开启 MFA
                    </Button>
                  </div>
                )}
              </>
            )}
          </div>
        ) : (
          <div className="security-panel">
            <h2 className="security-section-title">密码修改</h2>
            <p className="security-section-desc">登录密码由统一身份提供方托管，平台不保存或采集任何密码。</p>
            <div className="security-password">
              <Alert
                type="info"
                showIcon
                title="在身份提供方修改密码"
                description="仅演示托管端返回的结果，不采集任何密码。"
              />
              <Button type="primary" onClick={() => begin('模拟修改密码')}>
                前往托管端
              </Button>
            </div>
          </div>
        )}
      </Card>
      {mode && (
        <Diff
          title={mode}
          reason={false}
          close={() => open('')}
          blocked={!ok ? '请先完成身份核验' : ''}
          save={() =>
            commit(mode, '模拟托管回执', (_, x) => {
              if (mode === '关闭 MFA') x.mfaBound = x.mfaBound.filter((v) => v !== user)
            })
          }
        >
          <IdentityCheck ok={ok} onReady={confirm} />
        </Diff>
      )}
    </div>
  )
}

export function PasswordRules() {
  const { s, commit } = useHH()
  const empty = {
    name: '',
    rule: '大写 + 小写 + 数字',
    target: '全部成员',
    login: true,
    days: 90,
    created: '',
  }
  const [draft, edit] = useState<typeof empty>()
  const [filter, select] = useState('全部强度规则')
  const rules = ['任意非空字符串', '数字 + 字母', '大写 + 小写 + 数字', '大写 + 小写 + 数字 + 符号']
  return (
    <>
      <Heading extra={<Add onClick={() => edit(empty)}>新建策略</Add>} />
      <GridList
        rows={s.passwordRules.filter((r) => filter === '全部强度规则' || r.rule === filter)}
        placeholder="搜索密码策略"
        tools={<Select value={filter} onChange={select} options={options(['全部强度规则', ...rules])} />}
        columns={[
          { title: '策略', dataIndex: 'name' },
          { title: '强度规则', dataIndex: 'rule' },
          { title: '应用主体', dataIndex: 'target' },
          { title: '登录校验', render: (_, r) => (r.login ? '开启' : '关闭') },
          { title: '轮换策略', render: (_, r) => r.days + ' 天' },
          { title: '创建时间', dataIndex: 'created' },
          {
            title: '操作',
            render: (_, r) => (
              <Button type="link" onClick={() => edit(r)}>
                编辑
              </Button>
            ),
          },
        ]}
      />
      {draft && (
        <Diff
          title={draft.created ? '编辑策略' : '创建密码策略'}
          close={() => edit(undefined)}
          blocked={
            !draft.name.trim()
              ? '请填写名称'
              : !draft.created && s.passwordRules.some((x) => x.name === draft.name.trim())
                ? '策略已存在'
                : ''
          }
          save={(why) =>
            commit('密码策略', draft.name + ' · ' + why, (d) => {
              d.passwordRules = [
                { ...draft, name: draft.name.trim(), created: draft.created || now() },
                ...d.passwordRules.filter((r) => r.name !== draft.name),
              ]
            })
          }
        >
          <Field name="策略名称">
            <Input
              disabled={!!draft.created}
              value={draft.name}
              onChange={(e) => edit({ ...draft, name: e.target.value })}
            />
          </Field>
          <Field name="强度规则">
            <Select
              value={draft.rule}
              onChange={(rule) => edit({ ...draft, rule })}
              options={options(rules)}
            />
          </Field>
          <Field name="应用主体">
            <Select
              value={draft.target}
              onChange={(target) => edit({ ...draft, target })}
              options={options(['全部成员', '平台管理员', '租户管理员', '普通成员'])}
            />
          </Field>
          <Checkbox checked={draft.login} onChange={(e) => edit({ ...draft, login: e.target.checked })}>
            登录时校验密码强度
          </Checkbox>
          <Field name="密码轮换周期（天）">
            <InputNumber
              value={draft.days}
              min={1}
              max={365}
              onChange={(v) => edit({ ...draft, days: v || 90 })}
            />
          </Field>
        </Diff>
      )}
    </>
  )
}
export function MfaPolicy() {
  const { w, user, commit } = useHH()
  const [draft, edit] = useState(w.mfa)
  const [filter, toggle] = useState(false)
  const [preview, show] = useState(false)
  const people = [...new Set([...w.people.map((x) => x.name), user])]
  const targets = (policy: typeof draft) =>
    policy.enabled
      ? [
          ...new Set([
            ...policy.accounts,
            ...w.roles.filter((r) => policy.roles.includes(r.id)).flatMap((r) => r.members),
          ]),
        ]
      : []
  const saved = targets(w.mfa)
  const count = saved.filter((m) => w.mfaBound.includes(m)).length
  const dirty = JSON.stringify(draft) !== JSON.stringify(w.mfa)
  useDraft(dirty)
  return (
    <>
      <Heading
        desc="按角色或指定账号要求多因素认证"
        extra={
          <Button icon={<ReloadOutlined />} onClick={() => edit(w.mfa)}>
            刷新
          </Button>
        }
      />
      <div className="hh-stats">
        {[
          ['当前策略', w.mfa.enabled ? '已启用' : '未启用'],
          ['覆盖账号', saved.length],
          ['已绑定 MFA', count],
          ['尚未绑定 MFA', saved.length - count],
        ].map(([label, v]) => (
          <Card variant="borderless" key={label}>
            <span className="stat-label">{label}</span>
            <strong>{v}</strong>
          </Card>
        ))}
      </div>
      <Card
        title="启用 MFA 强制策略"
        variant="borderless"
        extra={<Switch checked={draft.enabled} onChange={(enabled) => edit({ ...draft, enabled })} />}
      >
        <div className="hh-stack">
          <Checkbox checked={filter} onChange={(e) => toggle(e.target.checked)}>
            仅已选
          </Checkbox>
          <Field name="策略角色">
            <Checkbox.Group
              className="policy-roles"
              value={draft.roles}
              onChange={(roles) => edit({ ...draft, roles })}
              options={w.roles
                .filter((r) => !filter || draft.roles.includes(r.id))
                .map((r) => ({ label: r.name + ' · ' + r.members.length + ' 人', value: r.id }))}
            />
          </Field>
          <Field name="指定账号">
            <Select
              mode="multiple"
              value={draft.accounts}
              onChange={(accounts) => edit({ ...draft, accounts })}
              options={options(people)}
            />
          </Field>
          <Field name="备注">
            <Input value={draft.remark} onChange={(e) => edit({ ...draft, remark: e.target.value })} />
          </Field>
          <Space>
            <Button disabled={!dirty} onClick={() => edit(w.mfa)}>
              取消更改
            </Button>
            <Button disabled={!dirty} type="primary" onClick={() => show(true)}>
              保存更改
            </Button>
          </Space>
        </div>
      </Card>
      {preview && (
        <Diff
          title="强制策略变更"
          close={() => show(false)}
          blocked={draft.enabled && !targets(draft).length ? '请选择角色或账号' : ''}
          save={(why) =>
            commit('MFA 强制策略', why, (_, x) => {
              x.mfa = draft
            })
          }
        >
          <p>
            覆盖账号 {saved.length} → {targets(draft).length}，模拟身份提供方策略回执。
          </p>
        </Diff>
      )}
    </>
  )
}
export function Keys() {
  const { s, commit, message } = useHH()
  const [row, pick] = useState<(typeof s.keys)[number]>()
  const [mode, open] = useState('')
  const [verified, verify] = useState(false)
  const begin = (v: string) => {
    verify(false)
    open(v)
  }
  const current = s.keys.find((r) => r.status === '签名中')
  return (
    <>
      <Heading
        desc="仅显示密钥标识、公开状态和托管端模拟回执"
        extra={
          <>
            <Button icon={<ReloadOutlined />} onClick={() => message.info('已读取本地样本')}>
              刷新
            </Button>
            <Button type="primary" onClick={() => begin('手动轮换')}>
              手动轮换
            </Button>
          </>
        }
      />
      <div className="hh-stack">
        <Card variant="borderless" title="当前签名密钥">
          <Descriptions
            items={[
              { label: '密钥标识', children: current?.kid || '无' },
              { label: '轮换周期', children: '90 天' },
              {
                label: 'JWKS 已发布',
                children: s.keys.filter((k) => k.published === '已发布').length + ' 把',
              },
            ]}
          />
        </Card>
        <GridList
          rows={s.keys}
          columns={[
            { title: '密钥标识（kid）', dataIndex: 'kid' },
            { title: '状态', dataIndex: 'status' },
            { title: '来源', dataIndex: 'source' },
            { title: 'JWKS 发布', dataIndex: 'published' },
            { title: '实际启用', dataIndex: 'actualEnable' },
            {
              title: '操作',
              render: (_, r) => (
                <Space>
                  <Button type="link" onClick={() => pick(r)}>
                    详情
                  </Button>
                  {r.status !== '已吊销' && (
                    <Button
                      type="link"
                      danger
                      onClick={() => {
                        pick(r)
                        begin('紧急吊销')
                      }}
                    >
                      紧急吊销
                    </Button>
                  )}
                </Space>
              ),
            },
          ]}
        />
      </div>
      <Drawer open={!!row && !mode} title="密钥详情" onClose={() => pick(undefined)}>
        {row && (
          <Descriptions
            column={1}
            items={[
              { label: '标识', children: row.kid },
              { label: '算法', children: row.alg },
              { label: '计划启用', children: row.planEnable },
              { label: '退役时间', children: row.retireAt },
            ]}
          />
        )}
      </Drawer>
      {mode && (
        <Diff
          title={mode}
          blocked={!verified ? '请完成身份核验' : ''}
          close={() => {
            open('')
            pick(undefined)
          }}
          save={(why) =>
            commit(mode, why, (d) => {
              if (mode === '手动轮换') {
                d.keys.forEach((k) => {
                  if (k.status === '签名中') {
                    k.status = '历史密钥'
                    k.retireAt = now()
                  }
                })
                d.keys.unshift({
                  ...d.keys[0],
                  kid: 'iam-demo-' + uid(),
                  created: now(),
                  status: '签名中',
                  published: '已发布',
                  planEnable: now(),
                  actualEnable: now(),
                  retireAt: '—',
                })
              } else {
                const k = d.keys.find((k) => k.kid === row?.kid)!
                k.status = '已吊销'
                k.published = '已下线'
                k.retireAt = now()
              }
            })
          }
        >
          <Alert type="warning" title="仅更新样本状态，不生成或操作真实密钥。" />
          <IdentityCheck ok={verified} onReady={verify} />
        </Diff>
      )}
    </>
  )
}
