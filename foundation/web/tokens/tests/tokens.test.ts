import { describe, expect, it } from 'vitest';
import {
  BRANDING_FIELDS,
  DEFAULT_BRAND,
  DEFAULT_TOKENS,
  INVARIANT_FIELDS,
  TokenError,
  flattenTokens,
  restoreDefaultTokens,
  setBrandColors,
  validateTokens,
} from '../tokens';
import { DEFAULT_THEME, createTheme, restoreDefaultTheme, staticFeedbackConfig, switchBrandTheme } from '../../theme/theme';

function expectReason(reason: string, fn: () => unknown) {
  try {
    fn();
  } catch (error) {
    expect(error).toBeInstanceOf(TokenError);
    expect((error as TokenError).reason).toBe(reason);
    return;
  }
  throw new Error('expected ' + reason);
}

describe('U02 设计变量与主题', () => {
  it('ac01BrandSwitchOnlyChangesAllowedBrandingAndColors', () => {
    const themeA = createTheme('hh-default');
    const themeB = switchBrandTheme(themeA, 'hh-purple');
    // 品牌标志与配色允许变化
    expect(themeB.brand.id).toBe('hh-purple');
    expect(themeB.brand.mark).not.toBe(themeA.brand.mark);
    expect(themeB.tokens.colors.colorPrimary).not.toBe(themeA.tokens.colors.colorPrimary);
    expect(BRANDING_FIELDS).toEqual(['mark', 'logo', 'colorPrimary', 'colorSuccess', 'colorWarning', 'colorError']);
    // 布局、表单、操作顺序、校验规则不变
    expect(themeB.layout).toEqual(themeA.layout);
    expect(themeB.formFields).toEqual(themeA.formFields);
    expect(themeB.actionOrder).toEqual(['back', 'save']);
    expect(themeB.actionOrder).toEqual(themeA.actionOrder);
    expect(themeB.validationRules).toEqual(themeA.validationRules);
    expect(INVARIANT_FIELDS).toEqual(['layout', 'formFields', 'actionOrder', 'validationRules']);
    // 切换后仍是同一索引顺序
    expect(flattenTokens(themeB.tokens)).toHaveProperty('colorPrimary', '#722ed1');
    expect(themeB.locale).toBe('zh-CN');
  });

  it('ac02ProLayoutTableFormControlsShareThemeChineseCopyAndOutsideFeedbackKeepBrand', () => {
    const theme = createTheme('hh-purple');
    expect(theme.locale).toBe('zh-CN');
    expect(theme.messages.confirm).toBe('确认');
    expect(theme.messages.cancel).toBe('取消');
    expect(theme.messages.deleteConfirmTitle).toBe('确认删除');
    expect(theme.messages.saveFailed).toBe('保存失败');
    // ProLayout、表格、表单、基础控件共用同一主题 token
    expect(theme.tokens.colors.colorPrimary).toBe('#722ed1');
    expect(theme.tokens.spacing.spaceMD).toBe('16px');
    expect(theme.tokens.radius.radiusMD).toBe('6px');
    expect(theme.tokens.fontSize.fontSizeBase).toBe('14px');
    expect(theme.layout.pagePadding).toContain('clamp');
    // 组件外触发 message/Modal.confirm 沿用当前品牌与中文文案
    const feedback = staticFeedbackConfig(theme);
    expect(feedback.brandId).toBe('hh-purple');
    expect(feedback.primaryColor).toBe(theme.tokens.colors.colorPrimary);
    expect(feedback.texts.confirm).toBe('确认');
    expect(feedback.texts.cancel).toBe('取消');
    expect(feedback.texts.deleteConfirmTitle).toBe('确认删除');
    const switched = switchBrandTheme(theme, 'hh-default');
    expect(staticFeedbackConfig(switched).brandId).toBe('hh-default');
    expect(staticFeedbackConfig(switched).primaryColor).toBe('#1677ff');
  });

  it('ac03UnknownTokensRemoteScriptsMissingRequiredRejectedAndDefaultRestorable', () => {
    const tokens = restoreDefaultTokens();
    validateTokens(tokens);
    // 未知变量拒绝
    const unknown = { ...tokens, colors: { ...tokens.colors, colorHacker: '#000' } } as unknown as Record<string, unknown>;
    expectReason('UNKNOWN_TOKEN:colorHacker', () => validateTokens(unknown));
    // 远程脚本/外链拒绝
    const remote = { ...tokens, colors: { ...tokens.colors, colorPrimary: 'url(https://evil.test/x.js)' } } as unknown as Record<string, unknown>;
    expectReason('REMOTE_SCRIPT_FORBIDDEN:colorPrimary', () => validateTokens(remote));
    const script = { ...tokens, motion: { ...tokens.motion, easeBase: 'javascript:alert(1)' } } as unknown as Record<string, unknown>;
    expectReason('REMOTE_SCRIPT_FORBIDDEN:easeBase', () => validateTokens(script));
    // 缺失必填项拒绝
    const missing = { ...tokens, colors: { ...tokens.colors, colorPrimary: '' } } as unknown as Record<string, unknown>;
    expectReason('MISSING_REQUIRED_TOKEN:colorPrimary', () => validateTokens(missing));
    // 违规操作后默认主题仍可恢复且与初始完全一致
    const poisoned = switchBrandTheme(createTheme('hh-default'), 'hh-purple');
    expect(poisoned.brand.id).toBe('hh-purple');
    const restored = restoreDefaultTheme();
    expect(restored).toEqual(DEFAULT_THEME);
    expect(restored.brand).toEqual(DEFAULT_BRAND);
    expect(restored.tokens).toEqual(DEFAULT_TOKENS);
    expect(restoreDefaultTokens()).toEqual(DEFAULT_TOKENS);
    expect(setBrandColors(restoreDefaultTokens(), 'hh-default').colors.colorPrimary).toBe('#1677ff');
  });
});
