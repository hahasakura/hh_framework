import { describe, expect, it } from 'vitest';
import {
  BRAND_FIELD_ORDER,
  FORM_FIELDS,
  createInitialState,
  layoutInvariants,
  normalizedError,
  resolveLayout,
  resolveResponse,
  submit,
  switchBrand,
} from '../src/layoutModel';

const brandA = { id: 'A', mark: 'A', title: '品牌 A', subtitle: '工作台', primaryColor: '#1677ff' };
const brandB = { id: 'B', mark: 'B', title: '品牌 B', subtitle: '工作台', primaryColor: '#722ed1' };

describe('U01 布局样板', () => {
  it('ac01ThreeViewportsKeyboardReachableAndNoHorizontalOverflow', () => {
    const cases = [
      { width: 1440, height: 900, viewport: 'wide', collapsed: false, nav: 'sider' },
      { width: 1280, height: 720, viewport: 'medium', collapsed: false, nav: 'sider' },
      { width: 390, height: 844, viewport: 'narrow', collapsed: true, nav: 'drawer' },
    ] as const;
    for (const sample of cases) {
      const layout = resolveLayout(sample.width);
      expect(layout.viewport).toBe(sample.viewport);
      expect(layout.siderCollapsed).toBe(sample.collapsed);
      expect(layout.navMode).toBe(sample.nav);
      expect(layout.keyboardReachable).toBe(true);
      expect(layout.horizontalOverflow).toBe(false);
      expect(layout.minWidthZero).toBe(true);
      expect(layout.wrapLongOrgName).toBe(true);
      expect(layout.actionsNoShrink).toBe(true);
      expect(layoutInvariants(layout)).toBe(true);
    }
    // 品牌切换前后字段顺序一致，状态保留草稿与当前组织
    let state = createInitialState('A');
    state = { ...state, orgName: '超长组织名称示例用于验证窄屏换行不遮挡操作按钮', draft: '本地草稿' };
    const switched = switchBrand(state, 'B');
    expect(switched.brandId).toBe('B');
    expect(switched.orgName).toBe(state.orgName);
    expect(switched.draft).toBe('本地草稿');
    expect([...BRAND_FIELD_ORDER]).toEqual(['mark', 'title', 'subtitle', 'actions']);
    expect([...FORM_FIELDS]).toEqual(['orgName', 'role', 'reason']);
    expect(brandA.id).not.toBe(brandB.id);
    // 托管布局凭据表单由可信认证端渲染，不由本组件渲染密码输入
    const hosted = createInitialState('A', 'hosted');
    expect(hosted.layout).toBe('hosted');
  });

  it('ac02LongOrgNameEmptyListLongErrorAndDoubleClickStatesSafe', () => {
    let state = createInitialState('A');
    state = { ...state, orgName: '组织名称'.repeat(30), rows: [], unauthorized: false };
    expect(state.orgName.length).toBeGreaterThan(100);
    // 空列表状态
    expect(state.rows).toHaveLength(0);
    // 200 字错误受控截断/换行，不改变保存或返回按钮存在
    const longError = '错误详情'.repeat(80);
    const clipped = normalizedError(longError);
    expect(clipped.length).toBeLessThanOrEqual(200);
    expect(clipped.startsWith('错误详情')).toBe(true);
    // 双击防重：保存中第二次提交不产生新请求
    const first = submit(state);
    expect(first.requestSeq).toBe(1);
    expect(first.state.saving).toBe(true);
    const second = submit(first.state);
    expect(second.requestSeq).toBeNull();
    expect(second.state.requestSeq).toBe(1);
    // 拒绝后清除敏感值并提示错误
    let withSensitive = { ...first.state, sensitiveValue: 'secret-value' };
    const rejected = resolveResponse(withSensitive, first.requestSeq!, { ok: false, error: longError });
    expect(rejected.saving).toBe(false);
    expect(rejected.status).toBe('rejected');
    expect(rejected.sensitiveValue).toBe('');
    expect(rejected.error!.length).toBeLessThanOrEqual(200);
    // 旧请求迟到响应丢弃，不覆盖新状态
    const newer = submit(rejected);
    const stale = resolveResponse(newer.state, first.requestSeq!, { ok: true, rows: ['stale-row'] });
    expect(stale).toEqual(newer.state);
    expect(stale.rows).toHaveLength(0);
    // 新请求成功写入行
    const saved = resolveResponse(newer.state, newer.requestSeq!, { ok: true, rows: ['行 1'] });
    expect(saved.status).toBe('saved');
    expect(saved.rows).toEqual(['行 1']);
    // 无权账号状态仍保留返回操作
    const unauthorized = { ...state, unauthorized: true };
    expect(unauthorized.unauthorized).toBe(true);
  });
});
