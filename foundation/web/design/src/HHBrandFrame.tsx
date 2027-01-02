import React from 'react';
import { PageContainer, ProLayout } from '@ant-design/pro-components';
import type { Brand, FrameState, LayoutDescriptor } from './layoutModel';
import { FORM_FIELDS, MAX_ERROR_LENGTH, resolveLayout } from './layoutModel';
import './HHBrandFrame.css';

export interface HHBrandFrameProps {
  brand: Brand;
  otherBrand: Brand;
  state: FrameState;
  width: number;
  onSwitchBrand: (brandId: string) => void;
  onToggleOrgSwitcher: () => void;
  onDraftChange: (value: string) => void;
  onSubmit: () => void;
  onBack: () => void;
  onRetry: () => void;
}

/**
 * U01 两类布局样板：工作台（ProLayout + PageContainer）与托管布局（品牌样板 + 可信认证端槽位）。
 * 两套品牌共用布局、中文、焦点与校验规则；390 宽长组织名换行不遮挡操作；凭据表单始终由可信认证端渲染。
 */
export default function HHBrandFrame(props: HHBrandFrameProps) {
  const { brand, otherBrand, state, width, onSwitchBrand, onToggleOrgSwitcher, onDraftChange, onSubmit, onBack, onRetry } = props;
  const layout: LayoutDescriptor = resolveLayout(width);
  const brandStyle = { '--hh-brand-primary': brand.primaryColor } as React.CSSProperties;

  const brandSwitch = (
    <div className="hh-brand-switch" role="tablist" aria-label="品牌切换">
      {[brand, otherBrand].map((item) => (
        <button
          key={item.id}
          type="button"
          role="tab"
          aria-selected={item.id === brand.id}
          className="hh-brand-switch-item"
          onClick={() => onSwitchBrand(item.id)}
        >
          {item.title}
        </button>
      ))}
    </div>
  );

  const header = (
    <header className="hh-brand-header">
      <span className="hh-brand-mark" aria-hidden="true">{brand.mark}</span>
      <div className="hh-brand-heading">
        <strong>{brand.title}</strong>
        <span>{brand.subtitle}</span>
      </div>
      {brandSwitch}
    </header>
  );

  const actions = (
    <div className="hh-frame-actions">
      <button type="button" className="hh-btn-secondary" onClick={onBack}>返回</button>
      {/* 统一由按钮点击触发提交，避免 submit 按钮同时触发表单 onSubmit 造成重复提交 */}
      <button type="button" className="hh-btn-primary" disabled={state.saving} onClick={onSubmit}>
        {state.saving ? '保存中…' : '保存'}
      </button>
    </div>
  );

  const body = (
    <div className={`hh-frame-body hh-layout-${state.layout} hh-viewport-${layout.viewport}`}>
      <section className="hh-org-bar" aria-label="当前组织">
        <button type="button" className="hh-org-switch" aria-expanded={state.orgSwitcherOpen} onClick={onToggleOrgSwitcher}>
          切换组织
        </button>
        <span className="hh-org-name" title={state.orgName || '未选择组织'}>{state.orgName || '未选择组织'}</span>
      </section>
      {state.unauthorized && (
        <div className="hh-state hh-unauthorized" role="alert">
          <p>当前账号无权访问该组织，请切换组织或返回。</p>
          <button type="button" onClick={onBack}>返回</button>
        </div>
      )}
      {state.error && (
        <div className="hh-error" role="alert" aria-live="assertive">
          {state.error.slice(0, MAX_ERROR_LENGTH)}
        </div>
      )}
      {state.layout === 'hosted' ? (
        <section className="hh-hosted-auth" data-auth-form-origin="trusted" aria-label="托管认证">
          <iframe title="可信认证端登录表单" src="about:blank" className="hh-auth-frame" />
        </section>
      ) : (
        <form id="hh-primary-form" className="hh-form" onSubmit={(e) => { e.preventDefault(); onSubmit(); }}>
          {FORM_FIELDS.map((field) => (
            <label key={field} className="hh-field">
              <span>{field === 'orgName' ? '组织名称' : field === 'role' ? '角色' : '申请理由'}</span>
              {field === 'orgName' ? (
                <input name={field} value={state.orgName} onChange={(e) => onDraftChange(e.target.value)} autoComplete="off" />
              ) : (
                <input name={field} value={state.draft} onChange={(e) => onDraftChange(e.target.value)} autoComplete="off" />
              )}
            </label>
          ))}
        </form>
      )}
      <section className="hh-list" aria-label="数据列表">
        {state.rows.length === 0 ? (
          <div className="hh-empty" role="status">暂无数据</div>
        ) : (
          <ul>
            {state.rows.map((row) => <li key={row}>{row}</li>)}
          </ul>
        )}
      </section>
      <div className="hh-frame-footer">
        <button type="button" className="hh-btn-secondary" onClick={onRetry}>重试</button>
        {state.error && <span className="hh-error-hint">保存未完成，可重试或返回</span>}
      </div>
    </div>
  );

  return (
    <div className={`hh-brand-frame hh-brand-${brand.id}`} style={brandStyle} data-viewport={layout.viewport}>
      {state.layout === 'hosted' ? (
        <main className="hh-hosted-shell">
          {header}
          <PageContainer title={brand.title} className="hh-page-container">
            {body}
            <div className="hh-frame-actions">{actions}</div>
          </PageContainer>
        </main>
      ) : (
        <ProLayout
          title={brand.title}
          logo={<span className="hh-brand-mark">{brand.mark}</span>}
          collapsed={layout.siderCollapsed}
          layout="side"
          contentWidth="Fluid"
          fixedHeader
          headerTitleRender={() => header}
          menuDataRender={() => [
            { path: '/org', name: '组织管理' },
            { path: '/roles', name: '角色授权' },
            { path: '/audit', name: '操作审计' },
          ]}
          menuItemRender={(item, dom) => <a href={item.path ?? '#'}>{dom}</a>}
          actionsRender={() => actions}
        >
          <PageContainer title="工作台" className="hh-page-container">
            {body}
          </PageContainer>
        </ProLayout>
      )}
    </div>
  );
}
