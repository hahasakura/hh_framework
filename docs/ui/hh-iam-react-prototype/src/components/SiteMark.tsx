import type { Site } from '../config/navigation'
import type { BrandTone } from '../theme'
import { PlatformIcon } from './PlatformIcon'

// 站点 / 应用图标统一取自 docs/ui/HH-Platform-Icons/apps/* 官方矢量资产（32×32 网格）。
// IAM 顶栏品牌位由 BrandLogo 承担（HH Framework 组合标志 / 主标），面包屑与应用导航使用此处站点图标。
// 顶栏按钮与面包屑已有可读名称，图形按装饰处理。
export function SiteMark({
  site,
  tone,
  size = 24,
}: {
  site: Site
  tone: Exclude<BrandTone, 'auto'>
  size?: number
}) {
  return <PlatformIcon name={site} tone={tone} size={size} />
}
