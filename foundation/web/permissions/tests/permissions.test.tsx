import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import HHActionGate from '../HHActionGate';
import HHPageGuard from '../HHPageGuard';
import {
  MASKED_TEXT,
  PAGE_EXPIRED_MESSAGE,
  RECORD_DENIED_MESSAGE,
  authorizeNavigation,
  canPerformAction,
  checkRecordAction,
  evaluateAccess,
  planAuthRedirect,
  projectFields,
  visibleActionIds,
  visibleMenus,
} from '../model';
import type { FieldPolicyView, MenuView, NavigationView } from '../../auth-sdk/session';

const menus: MenuView[] = [
  { resourceId: 'docList', name: '文档列表', kind: 'MENU', enabled: true },
  { resourceId: 'docArchive', name: '文档归档', kind: 'MENU', enabled: true },
  { resourceId: 'docDelete', name: '文档删除', kind: 'MENU', enabled: false },
];

const policies: FieldPolicyView[] = [
  { policyId: 'p1', field: 'title', usage: 'READ', effect: 'ALLOW', actionId: 'doc.read' },
  { policyId: 'p2', field: 'idCard', usage: 'READ', effect: 'MASK', actionId: 'doc.read' },
  { policyId: 'p3', field: 'secretNote', usage: 'READ', effect: 'DENY', actionId: 'doc.read' },
  { policyId: 'p4', field: 'owner', usage: 'READ', effect: 'ALLOW', actionId: 'doc.read' },
];

describe('U06 页面授权与字段策略', () => {
  it('ac01 serverActionsDriveMenusAndRecordDenialShowsFeedbackWithoutRedirectLoop', async () => {
    expect(canPerformAction(['doc.read', 'doc.archive'], 'doc.archive')).toBe(true);
    expect(canPerformAction(['doc.read'], 'doc.archive')).toBe(false);
    expect(canPerformAction([], 'doc.read')).toBe(false);
    expect(visibleMenus(menus).map((menu) => menu.resourceId)).toEqual(['docList', 'docArchive']);
    expect(visibleActionIds(['doc.read', 'doc.archive'], ['doc.read', 'doc.archive', 'doc.delete'])).toEqual([
      'doc.read',
      'doc.archive',
    ]);
    expect(evaluateAccess({ authenticated: true, actions: ['doc.read'], requiredAction: 'doc.archive' })).toBe('denied');
    expect(evaluateAccess({ authenticated: true, actions: ['doc.read'], requiredAction: 'doc.read' })).toBe('ok');
    expect(evaluateAccess({ authenticated: false, actions: [] })).toBe('denied');
    expect(evaluateAccess({ authenticated: true, actions: ['doc.read'], sessionExpired: true })).toBe('expired');

    // 记录级拒绝给出反馈且不触发写入
    const onAction = vi.fn();
    render(
      <HHActionGate actionId="doc.archive" grantedActions={['doc.read']} onAction={onAction}>
        归档
      </HHActionGate>,
    );
    fireEvent.click(screen.getByRole('button', { name: /归\s*档/ }));
    await waitFor(() => expect(screen.getByRole('alert').textContent).toBe(RECORD_DENIED_MESSAGE));
    expect(onAction).not.toHaveBeenCalled();

    // 获得授权后动作可执行
    const allowed = checkRecordAction(['doc.read', 'doc.archive'], 'doc.archive');
    expect(allowed.allowed).toBe(true);

    // 认证跳转最多一次，不出现重定向循环
    const first = planAuthRedirect(0, '/login');
    expect(first.allowed).toBe(true);
    expect(first.attempts).toBe(1);
    const second = planAuthRedirect(first.attempts, '/login');
    expect(second.allowed).toBe(false);
    expect(planAuthRedirect(0, '//evil.example/login').allowed).toBe(false);
  });

  it('ac03 losingPermissionClearsSensitiveFieldsFromDomAndProjectsFieldsFailClosed', async () => {
    const projected = projectFields(
      { title: '季度报告', idCard: '110101199001011234', secretNote: '内部敏感备注', owner: '张三', unknown: '未声明字段' },
      ['title', 'idCard', 'secretNote', 'owner', 'unknown'],
      policies,
      'doc.read',
    );
    expect(projected.values.title).toBe('季度报告');
    expect(projected.values.idCard).toBe(MASKED_TEXT);
    expect(projected.values.owner).toBe('张三');
    // DENY 与未声明策略的字段不进入 DOM
    expect(projected.hidden).toEqual(['secretNote', 'unknown']);
    expect('secretNote' in projected.values).toBe(false);
    expect('unknown' in projected.values).toBe(false);
    expect(projected.masked).toEqual(['idCard']);

    const navigation: NavigationView = {
      actions: ['doc.read'],
      menus,
      fields: policies,
    };
    const authorized = authorizeNavigation(navigation, { actions: ['doc.read'], revision: 2 });
    expect(authorized.menus.map((menu) => menu.resourceId)).toEqual(['docList', 'docArchive']);
    expect(authorized.actions).toEqual(['doc.read']);
    expect(authorized.revision).toBe(2);

    const onRefresh = vi.fn();
    const { rerender, container } = render(
      <HHPageGuard phase="ok">
        <div>
          <span>标题：{String(projected.values.title)}</span>
          <span>证件号：{String(projected.values.idCard)}</span>
        </div>
      </HHPageGuard>,
    );
    expect(container.textContent).toContain('季度报告');
    expect(container.textContent).toContain(MASKED_TEXT);
    expect(container.textContent).not.toContain('110101199001011234');
    expect(container.textContent).not.toContain('内部敏感备注');

    // 失权后页面守卫切到无权态：正文卸载，不残留旧数据
    rerender(
      <HHPageGuard phase="denied" requestId="req-403" onRefresh={onRefresh}>
        <div>
          <span>标题：{String(projected.values.title)}</span>
        </div>
      </HHPageGuard>,
    );
    expect(screen.queryByText(/季度报告/)).toBeNull();
    expect(screen.getByText(/无权访问/)).toBeTruthy();
    expect(screen.queryByRole('button', { name: /刷新页面/ })).toBeNull();
  });

  it('ac04 expiredGuardPromptsRefreshAndNeverResubmitsWithNewTenant', async () => {
    const onRefresh = vi.fn();
    render(
      <HHPageGuard phase="expired" requestId="req-409" onRefresh={onRefresh}>
        <div>旧表单内容</div>
      </HHPageGuard>,
    );
    expect(screen.getByRole('alert').textContent).toContain(PAGE_EXPIRED_MESSAGE);
    expect(screen.queryByText('旧表单内容')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /刷新页面/ }));
    expect(onRefresh).toHaveBeenCalledTimes(1);
    // 过期只提示刷新，守卫自身不会重复提交或自动跳转
    expect(onRefresh).toHaveBeenCalledTimes(1);
    expect(evaluateAccess({ authenticated: true, actions: ['doc.read'], contextExpired: true })).toBe('expired');
  });

  it('ac05 entrySwitchDoesNotReuseOldAuthorizationAndInvalidTargetRejected', async () => {
    const oldNavigation: NavigationView = { actions: ['doc.read', 'doc.archive'], menus, fields: policies };
    const before = authorizeNavigation(oldNavigation, { actions: ['doc.read', 'doc.archive'], revision: 1 });
    expect(before.menus.map((menu) => menu.resourceId)).toEqual(['docList', 'docArchive']);
    // 切换入口后按新授权结果裁剪：旧入口授权不再复用
    const nextNavigation: NavigationView = { ...oldNavigation, menus: [menus[0]] };
    const after = authorizeNavigation(nextNavigation, { actions: ['doc.read'], revision: 5 });
    expect(after.menus.map((menu) => menu.resourceId)).toEqual(['docList']);
    expect(after.actions).toEqual(['doc.read']);
    expect(after.revision).toBe(5);

    const decision = checkRecordAction(['doc.read'], 'doc.archive');
    expect(decision.allowed).toBe(false);
    expect(decision.message).toBe(RECORD_DENIED_MESSAGE);
    const staleContext = checkRecordAction(['doc.read'], 'doc.read', false);
    expect(staleContext.allowed).toBe(false);
    expect(staleContext.message).toBe(PAGE_EXPIRED_MESSAGE);

    // 外域、协议相对地址不能作为登录跳转目标
    expect(planAuthRedirect(0, 'https://evil.example/login').allowed).toBe(false);
    expect(planAuthRedirect(0, '//evil.example/login').allowed).toBe(false);
  });
});
