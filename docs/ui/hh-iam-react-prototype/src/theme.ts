import { theme as antdTheme } from 'antd'
import type { ThemeConfig } from 'antd'
import { size } from './design/theme'

export const fonts = {
  sans: 'AlibabaSans, sans-serif',
  code: 'SFMono-Regular, Consolas, "Liberation Mono", Menlo, Courier, monospace',
}

const light = {
  primary: '#245BE7',
  link: '#245BE7',
  linkHover: '#5B84ED',
  text: '#141C30',
  secondary: '#475168',
  muted: '#596277',
  disabled: '#8993A5',
  background: '#F5F7FB',
  surface: '#FFFFFF',
  line: '#E9EBF0',
  outline: '#CBCEDA',
  fill: '#F7F9FD',
  selected: '#EAF0FF',
  selectedText: '#141C30',
  hover: '#F5F8FC',
  success: '#047857',
  danger: '#BF2037',
  shadow: '0 1px 2px rgba(0,0,0,.03), 0 1px 6px -1px rgba(0,0,0,.02), 0 2px 4px rgba(0,0,0,.02)',
}
const dark = {
  primary: '#6C91FF',
  link: '#8FB0FF',
  linkHover: '#B3C8FF',
  text: 'rgba(255,255,255,.88)',
  secondary: 'rgba(255,255,255,.65)',
  muted: 'rgba(255,255,255,.45)',
  disabled: 'rgba(255,255,255,.3)',
  background: '#0B1020',
  surface: '#141A2A',
  line: '#2A3247',
  outline: '#3B4660',
  fill: '#1A2236',
  selected: '#1E2D55',
  selectedText: 'rgba(255,255,255,.95)',
  hover: 'rgba(255,255,255,.06)',
  success: '#34D399',
  danger: '#FF6B7A',
  shadow: '0 1px 2px rgba(0,0,0,.24), 0 1px 6px -1px rgba(0,0,0,.22), 0 2px 4px rgba(0,0,0,.2)',
}

export const families = {
  'Alibaba Sans': fonts.sans,
  微软雅黑: '"Microsoft YaHei",sans-serif',
  系统字体: 'system-ui,sans-serif',
  宋体: 'SimSun,"Songti SC",serif',
}
export const brandTones = ['auto', 'light', 'dark', 'mono'] as const
export type BrandTone = (typeof brandTones)[number]
export const defaults = {
  family: 'Alibaba Sans' as keyof typeof families,
  size: 14,
  ink: '',
  lightInk: '',
  darkInk: '',
  accent: '#245be7',
  dark: false,
  // 品牌标志配色：auto 跟随界面明暗；light / dark / mono 为设计稿的三套标志色
  brandTone: 'auto' as BrandTone,
  // 加载动效：正常 0.75s 匀速、降速 1.6s、静止（data-motion="off"）
  motion: 'normal' as 'normal' | 'slow' | 'off',
}
export type Appearance = typeof defaults
export function visualValues(ui: Appearance) {
  const original = ui.dark ? dark : light
  const custom = ui.accent !== defaults.accent
  const text = ui.ink || original.text
  const tint = (hex: string, a: number) =>
    'rgba(' + [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)).join(',') + ',' + a + ')'
  return {
    ...original,
    primary: custom ? ui.accent : original.primary,
    link: custom ? ui.accent : original.link,
    linkHover: custom ? tint(ui.accent, 0.75) : original.linkHover,
    text,
    selectedText: ui.ink || original.selectedText,
    secondary: ui.ink ? tint(text, 0.75) : original.secondary,
    muted: ui.ink ? tint(text, 0.62) : original.muted,
    family: families[ui.family],
    highlight: custom ? tint(ui.accent, ui.dark ? 0.2 : 0.1) : ui.dark ? '#1b2a55' : '#eaf0ff',
  }
}
export function makeTheme(ui: Appearance): ThemeConfig {
  const isDark = ui.dark
  const p = visualValues(ui)
  const delta = ui.size - 14
  return {
    algorithm: isDark ? antdTheme.darkAlgorithm : antdTheme.defaultAlgorithm,
    token: {
      colorPrimary: p.primary,
      colorInfo: p.primary,
      colorLink: p.link,
      colorLinkHover: p.linkHover,
      fontFamily: p.family,
      fontFamilyCode: fonts.code,
      fontSize: ui.size,
      lineHeight: 22 / 14,
      fontWeightStrong: 600,
      controlHeight: size.control + Math.max(0, delta * 2),
      controlHeightSM: 24 + Math.max(0, delta * 2),
      borderRadius: size.corner,
      borderRadiusLG: size.radius,
      borderRadiusSM: 4,
      paddingLG: size.panel,
      marginLG: size.gap,
      colorBgLayout: p.background,
      colorBgContainer: p.surface,
      colorBorder: p.outline,
      colorBorderSecondary: p.line,
      colorSplit: p.line,
      colorFillTertiary: p.background,
      colorText: p.text,
      colorTextHeading: p.text,
      colorTextSecondary: p.secondary,
      colorTextTertiary: p.muted,
      colorTextPlaceholder: p.muted,
      colorTextDescription: p.secondary,
      colorTextDisabled: p.disabled,
      colorSuccess: p.success,
      colorError: p.danger,
      colorPrimaryBg: p.highlight,
      boxShadowTertiary: p.shadow,
    },
    components: {
      Layout: {
        headerHeight: size.header,
        headerPadding: '0 16px',
        headerBg: 'transparent',
        siderBg: p.background,
        bodyBg: 'transparent',
      },
      Menu: {
        itemHeight: size.menu,
        itemBorderRadius: size.corner,
        itemMarginInline: size.tight,
        itemMarginBlock: size.tight,
        itemSelectedBg: p.selected,
        itemSelectedColor: p.primary,
        itemColor: p.text,
        itemHoverBg: p.hover,
        itemHoverColor: p.text,
        subMenuItemBg: 'transparent',
        subMenuItemSelectedColor: p.text,
        iconSize: size.body,
        collapsedIconSize: 16,
        iconMarginInlineEnd: size.space,
        activeBarBorderWidth: 0,
        collapsedWidth: size.collapsed,
        itemBg: 'transparent',
        itemActiveBg: p.selected,
      },
      Card: {
        headerHeight: size.header,
        headerFontSize: size.heading + delta,
        headerPadding: size.panel,
        bodyPadding: size.panel,
      },
      Button: { fontWeight: 400, paddingInline: 15, iconGap: 8 },
      Input: { paddingInline: 11, paddingBlock: 4 },
      InputNumber: { paddingInline: 11, paddingBlock: 4 },
      Form: { labelFontSize: ui.size, verticalLabelPadding: '0 0 8px', itemMarginBottom: size.gap },
      Tabs: {
        horizontalItemGutter: size.tabGap,
        horizontalMargin: '0 0 24px',
        horizontalItemPadding: '16px 0',
        titleFontSize: 16 + delta,
        itemColor: p.text,
        itemSelectedColor: p.primary,
        inkBarColor: p.primary,
      },
      Table: {
        headerBg: p.fill,
        headerColor: p.text,
        rowHoverBg: p.fill,
        borderColor: p.line,
        cellPaddingBlockSM: 8,
        cellPaddingInlineSM: 8,
        cellFontSizeSM: ui.size,
        headerBorderRadius: 8,
      },
      Pagination: { itemSizeSM: 24 },
      Segmented: {
        trackPadding: 2,
        trackBg: isDark ? '#252525' : p.background,
        itemColor: p.secondary,
        itemSelectedColor: p.text,
        itemSelectedBg: isDark ? '#424242' : p.surface,
      },
      Breadcrumb: { itemColor: p.secondary, lastItemColor: p.text, separatorMargin: 8 },
      Modal: { titleFontSize: 16 + delta },
      Drawer: { paddingLG: 24 },
    },
  }
}
