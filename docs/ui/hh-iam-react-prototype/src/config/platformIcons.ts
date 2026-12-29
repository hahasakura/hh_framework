// 由 docs/ui/HH-Platform-Icons 官方 SVG 生成（32×32 网格，浅 / 深 / 单色三套配色）。
// 几何路径与资产包完全一致，运行时按主题选择配色，单色使用 currentColor。
export type PlatformIconName =
  | 'iam'
  | 'approval'
  | 'gateway'
  | 'messages'
  | 'openplatform'
  | 'tasks'
  | 'identity'
  | 'workflow'
  | 'integration'
  | 'services'
  | 'operations'
  | 'data'
  | 'release'
  | 'blocks'

export const PALETTE = {
  light: ['#1946bd', '#3478ff'],
  dark: ['#6c91ff', '#a7ccff'],
  mono: ['currentColor', 'currentColor'],
} as const

export type PlatformIconTone = keyof typeof PALETTE

export const platformIconPaths: Record<PlatformIconName, { paths: readonly string[] }> = {
  iam: {
    paths: [
      'M16 1L29 6V14Q29 25 16 31Q3 25 3 14V6Z M16 9A4 4 0 0 0 14 16.46L13 22H19L18 16.46A4 4 0 0 0 16 9Z',
    ],
  },
  approval: {
    paths: [
      'M4 3H19L26 10V13H21V11H17V8H9V24H14V29H4Z',
      'M11 18L14 15L19 20L27.5 11.5L31 15L19 27Z',
    ],
  },
  gateway: {
    paths: [
      'M2 7H20V2L30 10L20 18V13H2Z',
      'M30 25H12V30L2 22L12 14V19H30Z',
    ],
  },
  messages: {
    paths: [
      'M2 4H26V10H8V20L2 25Z',
      'M10 12H30V29L24 24H10Z M14 16V20H26V16Z',
    ],
  },
  openplatform: {
    paths: [
      'M10 5L14 9L7 16L14 23L10 27L0 16Z',
      'M22 5L18 9L25 16L18 23L22 27L32 16Z',
    ],
  },
  tasks: {
    paths: [
      'M2 3H9V10H2Z M2 13H9V20H2Z M2 23H9V30H2Z',
      'M12 4H30V9H12Z M12 14H26V19H12Z M12 24H21V29H12Z',
    ],
  },
  identity: {
    paths: [
      'M16 1L30 6L28 21L16 31L4 21L2 6Z M16 7a4 4 0 1 0 0 8a4 4 0 1 0 0-8Z M9 22Q10 17 16 17Q22 17 23 22Z',
    ],
  },
  workflow: {
    paths: [
      'M1 11H10V14H14V5H23V9H18V23H23V27H14V18H10V21H1Z',
      'M22 2H31V12H22Z M22 20H31V30H22Z',
    ],
  },
  integration: {
    paths: [
      'M11 4L15 8L7 16L15 24L11 28L0 16Z M10 14H22V18H10Z',
      'M21 4L32 16L21 28L17 24L25 16L17 8Z',
    ],
  },
  services: {
    paths: [
      'M2 2H14V8H8V14H2Z M30 30H18V24H24V18H30Z',
      'M30 2V14H24V8H18V2Z M2 30V18H8V24H14V30Z M13 13H19V19H13Z',
    ],
  },
  operations: {
    paths: [
      'M1 14A15 15 0 0 1 14 1V6A10 10 0 0 0 6 14Z M31 18A15 15 0 0 1 18 31V26A10 10 0 0 0 26 18Z M7 15H11L14 9L18 18L20 15H25V18H22L18 24L14 16L13 18H7Z',
      'M18 1A15 15 0 0 1 31 14H26A10 10 0 0 0 18 6Z M1 18H6A10 10 0 0 0 14 26V31A15 15 0 0 1 1 18Z',
    ],
  },
  data: {
    paths: [
      'M1 16L6 13.5L16 18.5L26 13.5L31 16L16 23.5Z',
      'M1 8.5L16 1L31 8.5L16 16Z M1 23.5L6 21L16 26L26 21L31 23.5L16 31Z',
    ],
  },
  release: {
    paths: [
      'M1 17H6V25H26V17H31V30H1Z',
      'M16 1L27 12H20V22H12V12H5Z',
    ],
  },
  blocks: {
    paths: [
      'M1 2H7V8H14V2H20V15H14V13H7V21H1Z',
      'M31 30H25V24H18V30H12V17H18V19H25V11H31Z',
    ],
  },
}
