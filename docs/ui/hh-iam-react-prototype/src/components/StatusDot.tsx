export type ServiceStatus = 'online' | 'degraded' | 'error' | 'offline' | 'unknown'

export const statusLabels: Record<ServiceStatus, string> = {
  online: '在线',
  degraded: '降级',
  error: '异常',
  offline: '离线',
  unknown: '未知',
}

/** 6px 运行状态点：实心表示正常 / 降级 / 异常 / 离线，空心表示未知。颜色不单独承担语义，须伴随可读文本。 */
export function StatusDot({ status, className }: { status: ServiceStatus; className?: string }) {
  return (
    <svg
      className={'status-dot' + (className ? ' ' + className : '')}
      data-status={status}
      width="6"
      height="6"
      viewBox="0 0 24 24"
      fill="none"
      aria-hidden="true"
      focusable="false"
    >
      {status === 'unknown' ? (
        <circle cx="12" cy="12" r="10" stroke="currentColor" strokeWidth="4" />
      ) : (
        <circle cx="12" cy="12" r="12" fill="currentColor" />
      )}
    </svg>
  )
}
