import { designIconPaths, type DesignIconName } from '../config/designIcons'

/** docs/ui/HH-Framework-IAM.html 的 16px 图标集（viewBox 64 64 896 896），与 @ant-design/icons v6 同族线性字形。 */
export function DesignIcon({
  name,
  size = 16,
  className,
}: {
  name: DesignIconName
  size?: number
  className?: string
}) {
  return (
    <svg
      className={className}
      data-design-icon={name}
      width={size}
      height={size}
      viewBox="64 64 896 896"
      fill="currentColor"
      aria-hidden="true"
      focusable="false"
    >
      <path d={designIconPaths[name]} />
    </svg>
  )
}
