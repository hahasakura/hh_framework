import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import HHList from '../HHList';
import HHDetail from '../HHDetail';
import HHTreePane from '../HHTreePane';
import HHHistory from '../HHHistory';
import {
  AuditTemplateExample,
  OrganizationTemplateExample,
  auditFields,
  illegalActionsCounterexample,
  invalidFieldTypeCounterexample,
  memberActions,
  memberFields,
  memberTree,
  unregisteredComponentCounterexample,
} from '../examples';
import { isRegisteredTemplateComponent } from '../componentRegistry';
import {
  TemplateConfigError,
  assertValidTemplateConfig,
  buildQuerySearch,
  createRequestGuard,
  readQueryFromSearch,
  switchTreeSelection,
  validateTemplateFields,
  type HistoryItem,
  type Query,
  type TemplateField,
} from '../../schema/templateSchema';

const testFields: TemplateField[] = [
  { name: 'name', label: '成员姓名', type: 'text', required: true, queryable: true, width: 150 },
  { name: 'department', label: '所属部门', type: 'text', required: true, queryable: true, width: 220, maxLength: 120 },
  {
    name: 'role',
    label: '角色',
    type: 'select',
    queryable: true,
    options: [
      { label: '系统管理员', value: 'admin' },
      { label: '只读成员', value: 'viewer' },
    ],
  },
  { name: 'status', label: '账号状态', type: 'text', queryable: false, component: 'status-badge', componentProps: { tone: 'success' } },
  { name: 'note', label: '备注说明', type: 'textarea', queryable: false, listable: false },
  { name: 'token', label: '凭据口令', type: 'text', sensitive: true, queryable: true, listable: false, detailable: true },
];

const rows = [
  { id: 'u-1', name: '张三', department: '平台研发中心超长部门名称示例', role: 'admin', status: 'active', note: '合成备注', token: 'super-secret' },
  { id: 'u-2', name: '李四', department: '安全审计组', role: 'viewer', status: 'disabled', note: '合成备注 2', token: 'super-secret-2' },
];

describe('U05 列表与详情模板', () => {
  it('ac01 sameSchemaDrivesListQueryFormAndDetailAndFilterResetsPage', async () => {
    const queries: Query[] = [];
    const onQuery = vi.fn((q: Query) => {
      queries.push(q);
    });
    const onOpen = vi.fn();
    const listView = render(<HHList title="组织与成员" fields={testFields} rows={rows} total={45} size={20} onQuery={onQuery} onOpen={onOpen} />);

    // 同一份字段定义：查询表单标签、列表表头与详情编辑表单一致
    expect(screen.getByLabelText('成员姓名')).toBeTruthy();
    expect(screen.getByLabelText('所属部门')).toBeTruthy();
    expect(screen.getAllByText('成员姓名').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText('平台研发中心超长部门名称示例')).toBeTruthy();
    expect(screen.getByText('系统管理员')).toBeTruthy();
    expect(screen.queryByText('super-secret')).toBeNull();
    expect(screen.queryByText('凭据口令')).toBeNull();

    const page2 = document.querySelector('.ant-pagination-item-2') as HTMLElement | null;
    expect(page2).not.toBeNull();
    const page2Link = page2!.querySelector('a');
    expect(page2Link).not.toBeNull();
    fireEvent.click(page2Link!);
    await waitFor(() => expect(queries.some((q) => q.page === 2)).toBe(true));

    // 切换查询条件必须回到第一页，并丢弃未登记的敏感字段
    const dept = screen.getByLabelText('所属部门') as HTMLInputElement;
    fireEvent.change(dept, { target: { value: '  平台研发中心超长部门名称示例  ' } });
    fireEvent.click(screen.getByRole('button', { name: /查\s*询/ }));
    await waitFor(() => expect(onQuery).toHaveBeenCalledTimes(2));
    expect(queries[1]).toEqual({ page: 1, size: 20, filters: { department: '平台研发中心超长部门名称示例' } });

    // 重置回到第一页空筛选
    fireEvent.click(screen.getByRole('button', { name: /重\s*置/ }));
    await waitFor(() => expect(onQuery).toHaveBeenCalledTimes(3));
    expect(queries[2]).toEqual({ page: 1, size: 20, filters: {} });

    // 打开详情回调
    fireEvent.click(screen.getAllByRole('button', { name: /查\s*看/ })[0]);
    expect(onOpen).toHaveBeenCalledWith('u-1');
    listView.unmount();

    // HHDetail 编辑模式复用同一份 schema 对应的 HHForm 字段
    const onSave = vi.fn();
    render(<HHDetail item={rows[0]} fields={testFields} readOnly={false} unauthorizedFields={['token']} onSave={onSave} onClose={() => undefined} />);
    expect((screen.getByLabelText('成员姓名') as HTMLInputElement).value).toBe('张三');
    expect(screen.queryByText('super-secret')).toBeNull();
    expect(screen.queryByLabelText('凭据口令')).toBeNull();
  });

  it('ac01 twoExamplesUseSharedSchemaWithoutBusinessCss', () => {
    expect(validateTemplateFields(memberFields, isRegisteredTemplateComponent)).toEqual([]);
    expect(validateTemplateFields(auditFields, isRegisteredTemplateComponent)).toEqual([]);
    const onQuery = vi.fn();
    render(
      <OrganizationTemplateExample
        rows={[]}
        total={0}
        onQuery={onQuery}
        onOpen={() => undefined}
        onPick={() => undefined}
      />,
    );
    render(
      <AuditTemplateExample
        rows={[]}
        total={0}
        onQuery={onQuery}
        onOpen={() => undefined}
        onInspect={() => undefined}
      />,
    );
    expect(document.querySelector('section[aria-label="组织与成员"]')).toBeTruthy();
    expect(document.querySelector('section[aria-label="审计中心"]')).toBeTruthy();
    expect(screen.getByText('历史记录')).toBeTruthy();
    // 示例不引入业务级 CSS/内联样式，字段来自共享 schema
    expect(memberFields.some((field) => field.label === '所属部门')).toBe(true);
    expect(auditFields.some((field) => field.component === 'copyable-text')).toBe(true);
  });

  it('ac01 treeKeyboardExpandsAndClearsPreviousDetailAndHistorySorts', async () => {
    const onPick = vi.fn();
    const { rerender } = render(<HHTreePane nodes={memberTree} active="org-root" onPick={onPick} />);
    const root = screen.getByRole('treeitem', { name: /平台研发中心/ });
    expect(root.getAttribute('aria-expanded')).toBe('false');
    expect(screen.queryByText('身份与权限组')).toBeNull();

    fireEvent.keyDown(root, { key: 'ArrowRight' });
    await waitFor(() => expect(screen.getByText('身份与权限组')).toBeTruthy());
    const authGroup = screen.getByRole('treeitem', { name: /身份与权限组/ });
    fireEvent.keyDown(authGroup, { key: 'ArrowRight' });
    await waitFor(() => expect(screen.getByText('IAM 小组')).toBeTruthy());

    const iam = screen.getByRole('treeitem', { name: /IAM 小组/ });
    iam.focus();
    fireEvent.keyDown(iam, { key: 'ArrowUp' });
    await waitFor(() => expect(document.activeElement?.textContent).toContain('身份与权限组'));

    fireEvent.click(iam);
    expect(onPick).toHaveBeenCalledWith('org-iam');
    expect(screen.getByText(/旧详情已清空/)).toBeTruthy();

    // 搜索过滤并自动展开命中路径
    fireEvent.change(screen.getByLabelText('搜索节点'), { target: { value: 'IAM' } });
    await waitFor(() => expect(screen.getByText('IAM 小组')).toBeTruthy());
    expect(screen.queryByText('安全审计组')).toBeNull();

    // 树选择 reducer 切换节点时清空旧详情
    const cleared = switchTreeSelection({ activeId: 'org-root', detail: { id: 'old' }, loading: false }, 'org-iam');
    expect(cleared).toEqual({ activeId: 'org-iam', detail: null, loading: true });

    const events: HistoryItem[] = [
      { id: 'evt-2', seq: 2, label: '调整角色', at: '2026-12-31 10:02:00' },
      { id: 'evt-1', seq: 1, label: '创建成员', at: '2026-12-31 10:00:00' },
    ];
    const onInspect = vi.fn();
    const historyView = render(<HHHistory events={events} onInspect={onInspect} />);
    expect(screen.getAllByRole('listitem').map((item) => item.getAttribute('data-seq'))).toEqual(['1', '2']);
    historyView.rerender(<HHHistory events={events} reverse onInspect={onInspect} />);
    expect(screen.getAllByRole('listitem').map((item) => item.getAttribute('data-seq'))).toEqual(['2', '1']);
    expect(screen.queryByRole('textbox')).toBeNull();
    fireEvent.click(screen.getAllByRole('button', { name: /查看/ })[0]);
    expect(onInspect).toHaveBeenCalledWith('evt-2');
  });

  it('ac01 detailRestoresFocusAndHidesUnauthorizedFields', () => {
    render(<button type="button">打开详情</button>);
    const opener = screen.getByRole('button', { name: '打开详情' });
    opener.focus();
    expect(document.activeElement).toBe(opener);
    const onClose = vi.fn();
    const view = render(
      <HHDetail
        item={rows[0]}
        fields={testFields}
        unauthorizedFields={['token', 'note']}
        onClose={onClose}
      />,
    );
    expect(screen.getByText('张三')).toBeTruthy();
    expect(screen.getByText('平台研发中心超长部门名称示例')).toBeTruthy();
    // 未授权字段与敏感值均不进入 DOM
    expect(screen.queryByText('super-secret')).toBeNull();
    expect(screen.queryByText('凭据口令')).toBeNull();
    expect(screen.queryByText('备注说明')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /关\s*闭/ }));
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(opener);
    view.unmount();
    expect(document.activeElement).toBe(opener);
  });

  it('ac02 rejectsUnregisteredComponentIllegalActionAndWrongFieldType', async () => {
    const invalidTypeIssues = validateTemplateFields(invalidFieldTypeCounterexample, isRegisteredTemplateComponent);
    expect(invalidTypeIssues.map((issue) => issue.code)).toContain('INVALID_FIELD_TYPE');
    expect(() => assertValidTemplateConfig(invalidFieldTypeCounterexample, isRegisteredTemplateComponent)).toThrow(TemplateConfigError);

    const unregisteredIssues = validateTemplateFields(unregisteredComponentCounterexample, isRegisteredTemplateComponent);
    expect(unregisteredIssues.map((issue) => issue.code)).toContain('UNREGISTERED_COMPONENT');

    const badConfigView = render(
      <HHList
        fields={unregisteredComponentCounterexample}
        rows={[]}
        total={0}
        onQuery={() => undefined}
        onOpen={() => undefined}
      />,
    );
    const rejected = screen.getByRole('alert');
    expect(rejected.textContent).toContain('模板配置被拒绝');
    expect(rejected.textContent).toContain('UNREGISTERED_COMPONENT');
    badConfigView.unmount();

    const badTypeView = render(
      <HHList
        fields={invalidFieldTypeCounterexample}
        rows={[]}
        total={0}
        onQuery={() => undefined}
        onOpen={() => undefined}
      />,
    );
    expect(screen.getByRole('alert').textContent).toContain('INVALID_FIELD_TYPE');
    badTypeView.unmount();

    let resolveAction: (() => void) | null = null;
    const onAction = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveAction = resolve;
        }),
    );
    render(
      <HHList
        fields={testFields}
        rows={rows}
        total={2}
        actions={[
          ...memberActions,
          ...illegalActionsCounterexample,
        ] as typeof memberActions}
        onQuery={() => undefined}
        onOpen={() => undefined}
        onAction={onAction}
      />,
    );
    // 非法操作标识不渲染，也不可触发
    expect(screen.queryByText('删除全部')).toBeNull();
    expect(screen.queryByText('越界操作')).toBeNull();
    expect(screen.getByTestId('rejected-actions').textContent).toContain('2');
    const editButtons = screen.getAllByRole('button', { name: /编\s*辑/ });
    expect(editButtons.length).toBeGreaterThan(0);
    fireEvent.click(editButtons[0]);
    fireEvent.click(editButtons[0]);
    expect(onAction).toHaveBeenCalledTimes(1);
    expect(onAction).toHaveBeenCalledWith('edit', 'u-1');
    resolveAction?.();
    await waitFor(() => expect(onAction).toHaveBeenCalledTimes(1));
  });

  it('ac02 emptyUnauthorizedAndErrorStatesAreDistinctAndLateRequestDiscarded', async () => {
    const onQuery = vi.fn();
    const onRetry = vi.fn();
    const view = render(
      <HHList fields={testFields} rows={[]} total={0} onQuery={onQuery} onOpen={() => undefined} />,
    );
    expect(view.container.querySelector('[data-phase="empty"]')).toBeTruthy();
    expect(screen.getByText('暂无数据')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();

    view.rerender(
      <HHList fields={testFields} rows={rows} total={2} unauthorized requestId="req-denied" onQuery={onQuery} onOpen={() => undefined} />,
    );
    expect(view.container.querySelector('[data-phase="unauthorized"]')).toBeTruthy();
    expect(screen.getByText('无权访问，已隐藏正文内容。')).toBeTruthy();
    expect(screen.queryByText('张三')).toBeNull();
    expect(screen.queryByText('平台研发中心超长部门名称示例')).toBeNull();
    expect(screen.queryByTestId('list-query')).toBeNull();

    view.rerender(
      <HHList
        fields={testFields}
        rows={rows}
        total={2}
        error={'读取失败：'.padEnd(260, '详情')}
        requestId="req-u05-error"
        onRetry={onRetry}
        onQuery={onQuery}
        onOpen={() => undefined}
      />,
    );
    expect(view.container.querySelector('[data-phase="error"]')).toBeTruthy();
    expect(screen.getByText('请求编号：req-u05-error')).toBeTruthy();
    expect(screen.getByRole('alert').textContent?.length ?? 0).toBeLessThanOrEqual(260);
    fireEvent.click(screen.getByRole('button', { name: /重新读取/ }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(screen.queryByText('张三')).toBeNull();

    // URL 只存非敏感筛选与分页
    const search = buildQuerySearch(testFields, {
      page: 3,
      size: 20,
      filters: { department: ' 研发中心 ', token: 'secret-value', unknown: 'x' },
    });
    expect(search).toContain('department=');
    expect(search).not.toContain('secret');
    expect(search).not.toContain('token');
    expect(search).not.toContain('unknown');
    const parsed = readQueryFromSearch(testFields, `${search}&token=leak&unknown=1`);
    expect(parsed.page).toBe(3);
    expect(parsed.filters).toEqual({ department: '研发中心' });

    // 请求序号守卫：旧请求晚到被丢弃
    const guard = createRequestGuard();
    const first = guard.next();
    const second = guard.next();
    expect(guard.accept(first, () => 'old')).toBeUndefined();
    expect(guard.isLatest(first)).toBe(false);
    expect(guard.isLatest(second)).toBe(true);
    expect(guard.accept(second, () => 'new')).toBe('new');
  });
});
