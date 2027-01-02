/** U02 设计变量（Tokens）：语义化颜色、间距、圆角、字号、动效与品牌允许变更范围。 */
export interface DesignTokens {
  required: string[];
  colors: {
    colorPrimary: string;
    colorSuccess: string;
    colorWarning: string;
    colorError: string;
    colorText: string;
    colorBg: string;
    colorBorder: string;
  };
  spacing: Record<string, string>;
  radius: Record<string, string>;
  fontSize: Record<string, string>;
  motion: Record<string, string>;
}

export interface BrandIdentity {
  id: string;
  name: string;
  mark: string;
  logo: string;
}

export type BrandingField = 'mark' | 'logo' | 'colorPrimary' | 'colorSuccess' | 'colorWarning' | 'colorError';

export const BRANDING_FIELDS: readonly BrandingField[] = ['mark', 'logo', 'colorPrimary', 'colorSuccess', 'colorWarning', 'colorError'];

/** 不允许品牌切换改动的结构字段：布局、表单、操作顺序与校验规则。 */
export const INVARIANT_FIELDS = ['layout', 'formFields', 'actionOrder', 'validationRules'] as const;

export const REQUIRED_TOKENS = ['colorPrimary', 'colorText', 'colorBg', 'spaceSM', 'radiusMD', 'fontSizeBase'] as const;

const REMOTE_PATTERN = /url\s*\(|@import|javascript:|https?:\/\//i;

export const DEFAULT_TOKENS: DesignTokens = {
  required: [...REQUIRED_TOKENS],
  colors: {
    colorPrimary: '#1677ff',
    colorSuccess: '#52c41a',
    colorWarning: '#faad14',
    colorError: '#ff4d4f',
    colorText: '#1f2329',
    colorBg: '#ffffff',
    colorBorder: '#d9d9d9',
  },
  spacing: { spaceXXS: '4px', spaceXS: '8px', spaceSM: '12px', spaceMD: '16px', spaceLG: '24px' },
  radius: { radiusSM: '4px', radiusMD: '6px', radiusLG: '8px' },
  fontSize: { fontSizeSM: '12px', fontSizeBase: '14px', fontSizeLG: '16px', fontSizeXL: '20px' },
  motion: { durationFast: '0.1s', durationBase: '0.2s', easeBase: 'cubic-bezier(0.2, 0, 0, 1)' },
};

export const DEFAULT_BRAND: BrandIdentity = { id: 'hh-default', name: 'HH 工作台', mark: 'HH', logo: 'hh-mark' };

export const BRANDS: Record<string, BrandIdentity> = {
  'hh-default': { ...DEFAULT_BRAND, colorPrimary: '#1677ff' } as BrandIdentity,
  'hh-purple': { id: 'hh-purple', name: 'HH 紫韵', mark: 'HP', logo: 'hp-mark', colorPrimary: '#722ed1' } as BrandIdentity,
};

export const BRAND_COLORS: Record<string, Partial<DesignTokens['colors']>> = {
  'hh-default': { colorPrimary: '#1677ff', colorSuccess: '#52c41a', colorWarning: '#faad14', colorError: '#ff4d4f' },
  'hh-purple': { colorPrimary: '#722ed1', colorSuccess: '#389e0d', colorWarning: '#fa8c16', colorError: '#cf1322' },
};

export class TokenError extends Error {
  readonly reason: string;
  constructor(reason: string) {
    super(reason);
    this.reason = reason;
  }
}

export function flattenTokens(tokens: DesignTokens): Record<string, string> {
  return {
    ...tokens.colors,
    ...tokens.spacing,
    ...tokens.radius,
    ...tokens.fontSize,
    ...tokens.motion,
  };
}

/** 校验必填项、未知变量与远程脚本/外链；任何违规直接拒绝，不产生半套主题。 */
export function validateTokens(tokens: Partial<DesignTokens> | Record<string, unknown>, allowedKeys?: Set<string>): string[] {
  const flat: Record<string, unknown> = {};
  const source = tokens as Record<string, unknown>;
  for (const group of ['colors', 'spacing', 'radius', 'fontSize', 'motion']) {
    const section = source[group];
    if (section && typeof section === 'object') {
      Object.assign(flat, section as Record<string, unknown>);
    }
  }
  Object.assign(flat, source);
  for (const required of REQUIRED_TOKENS) {
    if (flat[required] === undefined || flat[required] === null || String(flat[required]).trim() === '') {
      throw new TokenError(`MISSING_REQUIRED_TOKEN:${required}`);
    }
  }
  const known = allowedKeys ?? new Set(Object.keys(flattenTokens(DEFAULT_TOKENS)));
  for (const [key, value] of Object.entries(flat)) {
    if (['required', 'colors', 'spacing', 'radius', 'fontSize', 'motion'].includes(key)) continue;
    if (!known.has(key)) throw new TokenError(`UNKNOWN_TOKEN:${key}`);
    if (typeof value !== 'string' || REMOTE_PATTERN.test(value)) {
      throw new TokenError(`REMOTE_SCRIPT_FORBIDDEN:${key}`);
    }
  }
  return Object.keys(flat);
}

export function setBrandColors(tokens: DesignTokens, brandId: string): DesignTokens {
  // 只接受自有品牌键，避免 __proto__/constructor 等原型属性绕过未知品牌校验
  const colors = Object.prototype.hasOwnProperty.call(BRAND_COLORS, brandId) ? BRAND_COLORS[brandId] : undefined;
  if (!colors) throw new TokenError(`UNKNOWN_BRAND:${brandId}`);
  const next: DesignTokens = {
    ...tokens,
    colors: { ...tokens.colors, ...colors },
    spacing: { ...tokens.spacing },
    radius: { ...tokens.radius },
    fontSize: { ...tokens.fontSize },
    motion: { ...tokens.motion },
  };
  validateTokens(next);
  return next;
}

export function restoreDefaultTokens(): DesignTokens {
  return JSON.parse(JSON.stringify(DEFAULT_TOKENS)) as DesignTokens;
}
