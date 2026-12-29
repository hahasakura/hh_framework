import type { ReactNode } from 'react'
import { useThemeMode } from '../theme-mode'
import forbidden from '../assets/error/403-illustration.svg'
import forbiddenDark from '../assets/error/403-illustration-dark.svg'
import unready from '../assets/error/service-unready-illustration.svg'
import unreadyDark from '../assets/error/service-unready-illustration-dark.svg'
import disabled from '../assets/error/link-disabled-illustration.svg'
import disabledDark from '../assets/error/link-disabled-illustration-dark.svg'

/** 入口异常插画：权限受限、服务未就绪、链接停用三种徽记，浅深色各一版，不写死 HTTP 状态码 */
export type EntryArt = 'permission' | 'service' | 'link'

const ART: Record<EntryArt, { light: string; dark: string }> = {
  permission: { light: forbidden, dark: forbiddenDark },
  service: { light: unready, dark: unreadyDark },
  link: { light: disabled, dark: disabledDark },
}

export function EntryResult({
  art,
  title,
  subtitle,
  actions,
}: {
  art: EntryArt
  title: string
  subtitle: string
  actions: ReactNode
}) {
  const { dark } = useThemeMode()
  return (
    <div className="hh-result-wrap">
      <section className="hh-result" aria-labelledby="hh-result-title">
        <img
          className="hh-result-art"
          data-art={art}
          data-variant={dark ? 'dark' : 'light'}
          src={ART[art][dark ? 'dark' : 'light']}
          width={251}
          height={294}
          alt=""
          aria-hidden="true"
          draggable={false}
        />
        <h1 id="hh-result-title">{title}</h1>
        <p>{subtitle}</p>
        <div className="hh-result-actions">{actions}</div>
      </section>
    </div>
  )
}
