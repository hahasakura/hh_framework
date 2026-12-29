import { Alert, Button } from 'antd'
import { SafetyCertificateOutlined } from '@ant-design/icons'
// 演示托管端的返回状态。这里没有口令、密钥、令牌或动态码输入。
export function IdentityCheck({ ok, onReady }: { ok: boolean; onReady: (ok: boolean) => void }) {
  return (
    <Alert
      type={ok ? 'success' : 'info'}
      showIcon
      icon={<SafetyCertificateOutlined />}
      title={ok ? '托管 MFA 验证成功（模拟）' : '由身份提供方完成验证'}
      description={
        ok ? '仅对本次操作有效。' : <Button onClick={() => onReady(true)}>模拟托管验证完成</Button>
      }
    />
  )
}
