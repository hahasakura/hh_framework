import { PALETTE, platformIconPaths, type PlatformIconName, type PlatformIconTone } from '../config/platformIcons'

/** docs/ui/HH-Platform-Icons 官方 32×32 图标：6 个应用、7 个平台与框架徽记。 */
export function PlatformIcon({
  name,
  tone = 'light',
  size = 32,
  className,
}: {
  name: PlatformIconName
  tone?: PlatformIconTone
  size?: number
  className?: string
}) {
  const { paths } = platformIconPaths[name]
  const palette = PALETTE[tone]
  return (
    <svg
      className={className}
      data-platform-icon={name}
      data-tone={tone}
      width={size}
      height={size}
      viewBox="0 0 32 32"
      fill="none"
      fillRule="evenodd"
      aria-hidden="true"
      focusable="false"
    >
      {paths.map((d, index) => (
        <path key={d} d={d} fill={palette[Math.min(index, 1)]} />
      ))}
    </svg>
  )
}
