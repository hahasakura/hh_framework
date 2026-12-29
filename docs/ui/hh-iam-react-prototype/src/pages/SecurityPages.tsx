import { useState } from 'react'
import { Button, Segmented, Card, Alert, Select, Descriptions, Space, Tag } from 'antd'
import { Heading, useHH, Field } from '../shell/context'
import { BrandLogo } from '../components/Brand'
import { A, B, options, assigned } from '../config/mockData'
import { Files } from './services'
export function Login() {
  const { s, go, switchApp } = useHH()
  const [app, select] = useState([A, B].includes(s.product) ? s.product : A)
  const [pool, choose] = useState(app === A ? 'P' : s.pool)
  const [failed, fail] = useState(false)
  const product = s.apps.find((a) => a.name === app)
  const pools = product?.enabled && !product.machine ? product.effective : []
  return (
    <Card className="hh-auth" variant="borderless">
      <div className="hh-stack">
        <div className="login-brand">
          <BrandLogo kind="login" className="login-brand-logo" />
          <Tag>{product?.theme || '经典蓝'}</Tag>
        </div>
        <h2>{app} · 品牌登录</h2>
        <Field name="应用入口">
          <Segmented
            block
            value={app}
            options={[A, B]}
            onChange={(v) => {
              select(v)
              choose('P')
              fail(false)
            }}
          />
        </Field>
        <Field name="允许的用户池">
          <Select
            value={pools.includes(pool) ? pool : undefined}
            placeholder="当前无可用身份源"
            options={options(pools)}
            onChange={choose}
          />
        </Field>
        <small>
          OIDC 授权码 + PKCE S256 · 同源 BFF
          <br />
          仅模拟托管认证回跳。切换用户池后重新建立身份。
        </small>
        {failed && <Alert showIcon type="error" title="身份核验失败，请从入口重新登录" />}
        <Button
          type="primary"
          disabled={!pools.includes(pool) || failed}
          onClick={() =>
            switchApp(
              '/demo',
              (d) => {
                d.persona = pool === 'Q' ? 'other' : 'member'
                d.tenant = '企业甲'
                d.logged = true
                d.pool = pool
                d.product = app
                d.offline = false
              },
              true,
            )
          }
        >
          通过托管身份登录
        </Button>
        <Button disabled={failed} onClick={() => fail(true)}>
          模拟认证失败
        </Button>
        <Button type="link" onClick={() => go('/', undefined, true)}>
          取消并返回入口
        </Button>
      </div>
    </Card>
  )
}
export function Demo() {
  const { s, w, user, go } = useHH()
  const [show, toggle] = useState(false)
  const permitted = assigned(s, user, s.product).flatMap((r) => r.actions)
  return (
    <div className="hh-stack hh-single">
      <Heading
        desc="隔离测试入口 · 本地模拟 BFF 会话"
        extra={<Button onClick={() => go('/switch')}>切换入口</Button>}
      />
      <Card variant="borderless" title={s.product} extra={<Tag color="success">已登录</Tag>}>
        <Descriptions
          column={1}
          items={[
            { label: '当前身份', children: user + ' · 用户池 ' + s.pool },
            { label: '企业', children: s.tenant },
            { label: '主题', children: s.apps.find((a) => a.name === s.product)?.theme },
            { label: '可用动作', children: permitted.join('、') || '仅入口访问' },
          ]}
        />
        <Space wrap>
          <Button onClick={() => go('/login')}>重新选池</Button>
          <Button onClick={() => toggle(!show)}>读取字典</Button>
          <Button onClick={() => go('/me/permissions')}>我的权限</Button>
          <Button
            onClick={() =>
              go('/login', (d) => {
                d.logged = false
              })
            }
          >
            本端退出
          </Button>
        </Space>
        {show && (
          <p>
            {w.dictionaries
              .filter((x) => x.product === s.product && x.enabled)
              .map((x) => x.code + ' · ' + x.label)
              .join('，') || '暂无可用字典'}
          </p>
        )}
      </Card>
      <Files embedded />
    </div>
  )
}
