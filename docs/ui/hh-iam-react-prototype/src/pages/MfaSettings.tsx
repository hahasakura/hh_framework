import { useState } from 'react'
import { Card, Steps, Button, Alert } from 'antd'
import { useHH } from '../shell/context'
import { IdentityCheck } from '../components/IdentityCheck'
export function Activation() {
  const { s, go, set } = useHH()
  const [ok, verify] = useState(false)
  return (
    <Card className="hh-auth" title="首次激活" variant="borderless">
      <div className="hh-stack">
        <small>隔离引导 · 安装标识 HH-LOCAL-01</small>
        <Steps
          orientation="vertical"
          size="small"
          current={s.activated ? 3 : ok ? 2 : 1}
          items={['确认安装标识', '托管 MFA 核验', '绑定平台管理员'].map((title) => ({ title }))}
        />
        {s.activated ? (
          <Alert
            type="success"
            showIcon
            title="管理员已绑定，引导身份已收回"
            description="重复激活已拒绝，不能重置管理员。"
          />
        ) : (
          <>
            <IdentityCheck ok={ok} onReady={verify} />
            <Button
              type="primary"
              disabled={!ok}
              onClick={() =>
                set((d) => {
                  if (!d.activated && ok) d.activated = true
                })
              }
            >
              确认绑定
            </Button>
          </>
        )}
        <Button onClick={() => go('/')}>返回运行概览</Button>
      </div>
    </Card>
  )
}
