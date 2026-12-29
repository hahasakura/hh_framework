import { BrandLogo } from '../components/Brand'
import { Spinner } from '../components/Spinner'

export type SwitchStage = 'redirect' | 'callback' | 'permission'

export function AppSwitchLoading({ stage }: { stage: SwitchStage }) {
  if (stage === 'permission') {
    return (
      <div
        className="app-switch-screen app-switch-permission"
        role="status"
        aria-live="polite"
        aria-atomic="true"
      >
        <div className="app-switch-brand">
          <BrandLogo kind="framework" className="app-switch-framework" decorative />
          <span>统一访问管理</span>
        </div>
        <div className="app-switch-card">
          <span className="app-switch-ring">
            <Spinner size={28} />
          </span>
          <span className="app-switch-step">权限校验中</span>
          <h1>正在确认访问权限</h1>
          <p>正在读取当前账号的平台权限，请稍候。</p>
        </div>
        <div className="app-switch-note">权限由平台管理员统一分配</div>
      </div>
    )
  }
  return (
    <div className="app-switch-screen" role="status" aria-live="polite" aria-atomic="true">
      <div className="app-switch-toast">
        <Spinner size={16} />
        <span>{stage === 'redirect' ? '正在跳转统一登录...' : '正在处理登录回调...'}</span>
      </div>
    </div>
  )
}
