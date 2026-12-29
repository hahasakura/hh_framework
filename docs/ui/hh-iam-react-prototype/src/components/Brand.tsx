import { useThemeMode } from '../theme-mode'
import mark from '../assets/brand/hh-mark.svg'
import markDark from '../assets/brand/hh-mark-dark.svg'
import header from '../assets/brand/hh-header.svg'
import headerDark from '../assets/brand/hh-header-dark.svg'
import headerCompact from '../assets/brand/hh-header-compact.svg'
import headerCompactDark from '../assets/brand/hh-header-compact-dark.svg'
import login from '../assets/brand/hh-login.svg'
import loginDark from '../assets/brand/hh-login-dark.svg'
import loginPrototype from '../assets/brand/hh-login-prototype.svg'
import loginPrototypeDark from '../assets/brand/hh-login-prototype-dark.svg'
import framework from '../assets/brand/hh-framework.svg'
import frameworkDark from '../assets/brand/hh-framework-dark.svg'

/**
 * HH Framework 品牌资产位（docs/ui/HH-Framework-IAM.html 品牌标志与应用）：
 * 主标 32×32、组合标志 214×32、顶栏 28 / 24、登录 30 / 28。仅 IAM 与缺省位使用。
 */
export type BrandKind = 'mark' | 'framework' | 'header' | 'header-compact' | 'login' | 'login-prototype'

export type BrandTone = 'auto' | 'light' | 'dark' | 'mono'

const DIMENSIONS: Record<BrandKind, { width: number; height: number }> = {
  mark: { width: 32, height: 32 },
  framework: { width: 214, height: 32 },
  header: { width: 28, height: 28 },
  'header-compact': { width: 24, height: 24 },
  login: { width: 30, height: 30 },
  'login-prototype': { width: 28, height: 28 },
}

// 浅色标准版（主色 #1946bd / #3478ff）与深色底版（#6c91ff / #a7ccff）直接使用设计交付的 SVG
const COLORED: Record<BrandKind, { light: string; dark: string }> = {
  mark: { light: mark, dark: markDark },
  framework: { light: framework, dark: frameworkDark },
  header: { light: header, dark: headerDark },
  'header-compact': { light: headerCompact, dark: headerCompactDark },
  login: { light: login, dark: loginDark },
  'login-prototype': { light: loginPrototype, dark: loginPrototypeDark },
}

// 单色版（hh-mark-mono / hh-framework-mono）：内联 SVG 继承 currentColor，色值随文字颜色与界面明暗自动切换
const MARK_PATHS = ['M1 2H7V8H14V2H20V15H14V13H7V21H1Z', 'M31 30H25V24H18V30H12V17H18V19H25V11H31Z']

const WORDMARK: Array<[transform: string, strokeWidth: number, d: string]> = [
  ['translate(42.0 6)', 3.15, 'M1.9 2V18M12.1 2V18M1.9 10H12.1'],
  ['translate(57.6 6)', 3.15, 'M1.9 2V18M12.1 2V18M1.9 10H12.1'],
  ['translate(79.0 6)', 2.55, 'M2 18V2H11M2 9.55H9.65'],
  ['translate(92.7 6)', 2.55, 'M2 6.7V18M2.05 11.1Q3.2 6.3 7.3 6.6'],
  [
    'translate(103.1 6)',
    2.55,
    'M1.95 8.22C3.42 6.1 9.92 5.21 10.3 9.82V18M10.3 11.55H7C3.55 11.55 1.66 12.7 1.66 15.03C1.66 19.59 9.11 19.16 10.28 14.55',
  ],
  [
    'translate(117.6 6)',
    2.55,
    'M1.9 6.7V18M1.9 10.25C1.9 5.39 9.47 4.8 9.47 10.07V18M9.47 10.25C9.47 5.39 17.11 4.8 17.11 10.07V18',
  ],
  [
    'translate(138.2 6)',
    2.55,
    'M11.05 16.35C10.13 17.56 8.78 18.25 6.96 18.25C3.37 18.25 1.52 15.74 1.52 12.5C1.52 9.15 3.33 6.42 6.7 6.42C9.9 6.42 11.57 8.72 11.57 12.13H2.1',
  ],
  [
    'translate(153.1 6)',
    2.55,
    'M1.1 6.7L4.26 18H4.94L8.7 6.95H9.3L13.05 18H13.73L16.94 6.7',
  ],
  ['translate(172.7 6)', 2.55, 'M12 12.35C12 4.44 1.69 4.44 1.69 12.35S12 20.26 12 12.35Z'],
  ['translate(188.1 6)', 2.55, 'M2 6.7V18M2.05 11.1Q3.2 6.3 7.3 6.6'],
  ['translate(198.5 6)', 2.55, 'M1.94 1.76V18M2 13.38L10.38 6.62M5.69 10.45L10.81 18.06'],
]

export function BrandLogo({
  kind = 'mark',
  tone = 'auto',
  decorative = false,
  className,
}: {
  kind?: BrandKind
  /** auto 跟随当前主题设置（浅色标准版 / 深色底版 / 单色），也可显式指定三种配色之一 */
  tone?: BrandTone
  /** 相邻已有可见品牌文字时按装饰图形处理：空 alt 且不参与读屏 */
  decorative?: boolean
  className?: string
}) {
  const { brandTone } = useThemeMode()
  const { width, height } = DIMENSIONS[kind]
  const active = tone === 'auto' ? brandTone : tone
  const alt = 'HH Framework 标志'
  const a11y = decorative
    ? ({ 'aria-hidden': true } as const)
    : ({ role: 'img', 'aria-label': alt } as const)

  if (active === 'mono') {
    const markShapes = MARK_PATHS.map((d) => <path key={d} fill="currentColor" d={d} />)
    return (
      <svg
        className={className}
        data-brand={kind}
        data-brand-tone="mono"
        width={width}
        height={height}
        viewBox={kind === 'framework' ? '0 0 214 32' : '0 0 32 32'}
        fill="none"
        {...a11y}
      >
        {markShapes}
        {kind === 'framework' && (
          <g stroke="currentColor" strokeLinecap="square" strokeLinejoin="round">
            {WORDMARK.map(([transform, strokeWidth, d], i) => (
              <path key={i} transform={transform} strokeWidth={strokeWidth} d={d} />
            ))}
          </g>
        )}
      </svg>
    )
  }

  const useDark = active === 'dark'
  return (
    <img
      className={className}
      data-brand={kind}
      data-brand-tone={useDark ? 'dark' : 'light'}
      src={COLORED[kind][useDark ? 'dark' : 'light']}
      width={width}
      height={height}
      alt={decorative ? '' : alt}
      aria-hidden={decorative || undefined}
      draggable={false}
    />
  )
}