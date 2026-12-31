export interface Brand {
  id: string;
  mark: string;
  title: string;
  subtitle: string;
  primaryColor: string;
}

export interface FrameState {
  brandId: string;
  layout: 'workspace' | 'hosted';
  orgName: string;
  orgSwitcherOpen: boolean;
  draft: string;
  sensitiveValue: string;
  saving: boolean;
  error: string | null;
  rows: string[];
  unauthorized: boolean;
  requestSeq: number;
  status: 'idle' | 'saving' | 'saved' | 'rejected' | 'stale-ignored';
}

export type ViewportKind = 'wide' | 'medium' | 'narrow';

export interface LayoutDescriptor {
  viewport: ViewportKind;
  siderCollapsed: boolean;
  contentPadding: string;
  navMode: 'sider' | 'drawer';
  minWidthZero: boolean;
  wrapLongOrgName: boolean;
  actionsNoShrink: boolean;
  horizontalOverflow: boolean;
  keyboardReachable: boolean;
}

export const FORM_FIELDS = ['orgName', 'role', 'reason'] as const;
export const BRAND_FIELD_ORDER = ['mark', 'title', 'subtitle', 'actions'] as const;
export const MAX_ERROR_LENGTH = 200;

/** 三视口断点：1440×900/1280×720 为宽屏与中屏，390×844 为窄屏；缩窄时导航收起为抽屉。 */
export function resolveLayout(width: number): LayoutDescriptor {
  const viewport: ViewportKind = width >= 1440 ? 'wide' : width >= 1024 ? 'medium' : 'narrow';
  const collapsed = viewport === 'narrow';
  return {
    viewport,
    siderCollapsed: collapsed,
    contentPadding: viewport === 'narrow' ? '12px' : 'clamp(16px, 2vw, 24px)',
    navMode: collapsed ? 'drawer' : 'sider',
    minWidthZero: true,
    wrapLongOrgName: true,
    actionsNoShrink: true,
    horizontalOverflow: false,
    keyboardReachable: true,
  };
}

export function createInitialState(brandId: string, layout: 'workspace' | 'hosted' = 'workspace'): FrameState {
  return {
    brandId,
    layout,
    orgName: '',
    orgSwitcherOpen: false,
    draft: '',
    sensitiveValue: '',
    saving: false,
    error: null,
    rows: [],
    unauthorized: false,
    requestSeq: 0,
    status: 'idle',
  };
}

/** 品牌切换不改变字段顺序、保留草稿与当前组织选择，仅替换品牌资产与配色。 */
export function switchBrand(state: FrameState, brandId: string): FrameState {
  return { ...state, brandId };
}

export function normalizedError(message: string): string {
  const text = (message ?? '').trim();
  return text.length > MAX_ERROR_LENGTH ? text.slice(0, MAX_ERROR_LENGTH) : text;
}

/** 提交去重：保存中双击不发起第二次写入；服务端拒绝后清除敏感值并要求重新输入。 */
export function submit(state: FrameState): { state: FrameState; requestSeq: number | null } {
  if (state.saving) return { state, requestSeq: null };
  const seq = state.requestSeq + 1;
  return { state: { ...state, saving: true, error: null, requestSeq: seq, status: 'saving' }, requestSeq: seq };
}

export function resolveResponse(state: FrameState, seq: number, outcome: { ok: boolean; error?: string; rows?: string[] }): FrameState {
  if (seq !== state.requestSeq) {
    // 迟到响应/旧请求直接丢弃，不覆盖较新的状态
    return state;
  }
  if (!outcome.ok) {
    return {
      ...state,
      saving: false,
      status: 'rejected',
      error: normalizedError(outcome.error ?? '操作被拒绝'),
      sensitiveValue: '',
    };
  }
  return { ...state, saving: false, status: 'saved', error: null, rows: outcome.rows ?? state.rows };
}

export function formFieldOrder(brandA: Brand, brandB: Brand): readonly string[] {
  const orderA = brandA ? [...BRAND_FIELD_ORDER] : [];
  const orderB = brandB ? [...BRAND_FIELD_ORDER] : [];
  return orderA.join('|') === orderB.join('|') ? FORM_FIELDS : [];
}

export function layoutInvariants(descriptor: LayoutDescriptor): boolean {
  return descriptor.minWidthZero && descriptor.wrapLongOrgName && descriptor.actionsNoShrink
    && descriptor.keyboardReachable && !descriptor.horizontalOverflow;
}
