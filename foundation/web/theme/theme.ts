import {
  BRAND_COLORS,
  BRANDS,
  DEFAULT_BRAND,
  DEFAULT_TOKENS,
  restoreDefaultTokens,
  setBrandColors,
  validateTokens,
  type BrandIdentity,
  type DesignTokens,
} from '../tokens/tokens';

export interface ThemeConfig {
  brand: BrandIdentity;
  tokens: DesignTokens;
  locale: 'zh-CN';
  messages: Record<string, string>;
  layout: {
    siderWidth: number;
    headerHeight: number;
    pagePadding: string;
    collapsedOnNarrow: boolean;
  };
  formFields: readonly string[];
  actionOrder: readonly string[];
  validationRules: Record<string, string>;
  staticFeedback: {
    brandId: string;
    primaryColor: string;
    texts: Record<string, string>;
  };
}

const MESSAGES = {
  confirm: '确认',
  cancel: '取消',
  deleteConfirmTitle: '确认删除',
  saveSuccess: '保存成功',
  saveFailed: '保存失败',
  loading: '加载中…',
};

export const DEFAULT_THEME: ThemeConfig = {
  brand: DEFAULT_BRAND,
  tokens: restoreDefaultTokens(),
  locale: 'zh-CN',
  messages: { ...MESSAGES },
  layout: { siderWidth: 220, headerHeight: 56, pagePadding: 'clamp(12px, 2vw, 24px)', collapsedOnNarrow: true },
  formFields: ['orgName', 'role', 'reason'],
  actionOrder: ['back', 'save'],
  validationRules: { orgName: 'required', role: 'required', reason: 'max:200' },
  staticFeedback: {
    brandId: DEFAULT_BRAND.id,
    primaryColor: DEFAULT_TOKENS.colors.colorPrimary,
    texts: { confirm: MESSAGES.confirm, cancel: MESSAGES.cancel, deleteConfirmTitle: MESSAGES.deleteConfirmTitle },
  },
};

export function createTheme(brandId: string): ThemeConfig {
  // 只接受自有品牌键，避免 __proto__/constructor 等原型属性绕过未知品牌校验
  const brand = Object.prototype.hasOwnProperty.call(BRANDS, brandId) ? BRANDS[brandId] : undefined;
  if (!brand) throw new Error(`UNKNOWN_BRAND:${brandId}`);
  const tokens = setBrandColors(restoreDefaultTokens(), brandId);
  validateTokens(tokens);
  return {
    ...DEFAULT_THEME,
    brand: { ...brand },
    tokens,
    messages: { ...MESSAGES },
    layout: { ...DEFAULT_THEME.layout },
    formFields: [...DEFAULT_THEME.formFields],
    actionOrder: [...DEFAULT_THEME.actionOrder],
    validationRules: { ...DEFAULT_THEME.validationRules },
    staticFeedback: {
      brandId: brand.id,
      primaryColor: tokens.colors.colorPrimary,
      texts: { ...DEFAULT_THEME.staticFeedback.texts },
    },
  };
}

/** 切换品牌仅改变允许的标志与配色；布局、表单、操作顺序与校验规则保持不变。 */
export function switchBrandTheme(theme: ThemeConfig, brandId: string): ThemeConfig {
  const brand = Object.prototype.hasOwnProperty.call(BRANDS, brandId) ? BRANDS[brandId] : undefined;
  if (!brand) throw new Error(`UNKNOWN_BRAND:${brandId}`);
  const colors = Object.prototype.hasOwnProperty.call(BRAND_COLORS, brandId) ? BRAND_COLORS[brandId] : undefined;
  if (!colors) throw new Error(`UNKNOWN_BRAND:${brandId}`);
  const tokens: DesignTokens = {
    ...theme.tokens,
    colors: { ...theme.tokens.colors, ...colors },
  };
  validateTokens(tokens);
  const actionOrder = [...theme.actionOrder];
  return {
    ...theme,
    brand: { ...brand },
    tokens,
    formFields: [...theme.formFields],
    actionOrder,
    validationRules: { ...theme.validationRules },
    layout: { ...theme.layout },
    staticFeedback: { ...theme.staticFeedback, brandId: brand.id, primaryColor: tokens.colors.colorPrimary, texts: { ...theme.staticFeedback.texts } },
  };
}

/** 组件外触发的 message / Modal.confirm 也沿用当前品牌与中文文案。 */
export function staticFeedbackConfig(theme: ThemeConfig): ThemeConfig['staticFeedback'] {
  return { ...theme.staticFeedback, texts: { ...theme.staticFeedback.texts } };
}

export function restoreDefaultTheme(): ThemeConfig {
  return {
    ...DEFAULT_THEME,
    brand: { ...DEFAULT_BRAND },
    tokens: restoreDefaultTokens(),
    messages: { ...MESSAGES },
    layout: { ...DEFAULT_THEME.layout },
    formFields: [...DEFAULT_THEME.formFields],
    actionOrder: [...DEFAULT_THEME.actionOrder],
    validationRules: { ...DEFAULT_THEME.validationRules },
    staticFeedback: { ...DEFAULT_THEME.staticFeedback, texts: { ...DEFAULT_THEME.staticFeedback.texts } },
  };
}
