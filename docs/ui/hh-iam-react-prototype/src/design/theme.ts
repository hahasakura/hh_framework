// 工作台与模板编辑页共用的布局尺寸，单位为 CSS px。
export const size = {
  sider: 256,
  collapsed: 64,
  header: 56,
  menu: 40,
  control: 32,
  panel: 24,
  /** 页内区块间距（CSS --gap） */
  gap: 12,
  /** 主内容区上下留白（CSS --page-pad-y），随视口伸缩 */
  pagePadY: 'clamp(8px, 1.111vw, 24px)',
  /** 主内容区左右留白（CSS --page-pad-x），随视口伸缩 */
  pagePadX: 'clamp(8px, 1.389vw, 32px)',
  tabGap: 32,
  space: 8,
  tight: 4,
  radius: 8,
  corner: 6,
  body: 14,
  heading: 16,
  brand: 18,
} as const
