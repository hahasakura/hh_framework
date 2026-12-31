import React from 'react';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import HHConfirmDiff from '../HHConfirmDiff';
import HHForm from '../HHForm';
import HHStatus from '../HHStatus';
import HHUpload from '../HHUpload';
import {
  CONFLICT_MESSAGE,
  EMPTY_CHANGES_MESSAGE,
  MAX_ERROR_LENGTH,
  REASON_REQUIRED_MESSAGE,
  UPLOAD_EMPTY_MESSAGE,
  UPLOAD_INTERRUPTED_MESSAGE,
  canConfirmChanges,
  clearSensitiveValues,
  isSensitiveRejection,
  isVersionConflict,
  normalizeError,
  validateFields,
  type DiffItem,
  type FieldDef,
  type FileView,
} from '../formModel';

const fields: FieldDef[] = [
  { name: 'department', label: '部门名称', type: 'text', required: true, maxLength: 20 },
  {
    name: 'scope',
    label: '数据范围',
    type: 'select',
    required: true,
    options: [
      { label: '全公司某某超长部门名称用于验证换行与选项展示', value: 'all' },
      { label: '本部门', value: 'dept' },
    ],
  },
  { name: 'token', label: '凭据口令', type: 'text', sensitive: true },
  { name: 'note', label: '备注', type: 'textarea', maxLength: 200 },
  { name: 'source', label: '来源版本', type: 'readonly' },
];


describe('U04 表单与标准操作区', () => {
  it('ac01 invalidInputFocusesFirstErrorAndDoubleClickSubmitsOnce', async () => {
    let resolveSubmit: (() => void) | null = null;
    const onSubmit = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveSubmit = resolve;
        }),
    );
    const onCancel = vi.fn();
    render(
      <HHForm
        fields={[fields[0], fields[3], fields[4]]}
        initial={{ source: 'v12.34.56 超长版本名称用于只读展示' }}
        onSubmit={onSubmit}
        onCancel={onCancel}
      />,
    );

    expect(screen.getByLabelText('来源版本').textContent).toContain('v12.34.56');
    fireEvent.click(screen.getByRole('button', { name: /提\s*交/ }));
    expect(onSubmit).not.toHaveBeenCalled();
    const dept = screen.getByLabelText('部门名称');
    await waitFor(() => expect(document.activeElement).toBe(dept));
    expect(dept.getAttribute('aria-invalid')).toBe('true');
    expect(screen.getByText('请填写部门名称')).toBeTruthy();

    fireEvent.change(dept, { target: { value: '平台研发中心超长部门名称示例' } });
    const submit = screen.getByRole('button', { name: /提\s*交/ });
    fireEvent.click(submit);
    fireEvent.click(submit);
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    expect((onSubmit.mock.calls[0][0] as Record<string, string>).department).toBe('平台研发中心超长部门名称示例');
    expect(screen.getByRole('button', { name: /提交中/ })).toBeTruthy();
    resolveSubmit?.();
    await waitFor(() => expect(screen.queryByRole('button', { name: /提交中/ })).toBeNull());
  });

  it('ac01 cancelSendsNoRequestAndFailureKeepsValidInputThenRetrySucceeds', async () => {
    const submitted: Array<Record<string, unknown>> = [];
    let rejectNext = true;
    const onSubmit = vi.fn(async (values: Record<string, unknown>) => {
      submitted.push(values);
      if (rejectNext) {
        rejectNext = false;
        throw { code: 'INTERNAL', message: `服务拒绝了本次提交，请稍后重试 ${'错误详情'.repeat(60)}`, requestId: 'req-u04-1' };
      }
    });
    const onCancel = vi.fn();
    render(<HHForm fields={[fields[0], fields[3]]} onSubmit={onSubmit} onCancel={onCancel} />);
    fireEvent.change(screen.getByLabelText('部门名称'), { target: { value: '平台研发中心超长部门名称示例' } });
    fireEvent.change(screen.getByLabelText('备注'), { target: { value: '合法备注' } });

    fireEvent.click(screen.getByRole('button', { name: /取\s*消/ }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onSubmit).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /提\s*交/ }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(1));
    const alert = await screen.findByRole('alert');
    expect(alert.textContent?.length).toBeLessThanOrEqual(MAX_ERROR_LENGTH);
    expect(alert.textContent).toContain('服务拒绝了本次提交');
    // 失败保留合法输入
    expect((screen.getByLabelText('部门名称') as HTMLInputElement).value).toBe('平台研发中心超长部门名称示例');
    expect((screen.getByLabelText('备注') as HTMLTextAreaElement).value).toBe('合法备注');
    await waitFor(() => expect((screen.getByRole('button', { name: /提\s*交/ }) as HTMLButtonElement).disabled).toBe(false));

    fireEvent.click(screen.getByRole('button', { name: /提\s*交/ }));
    await waitFor(() => expect(onSubmit).toHaveBeenCalledTimes(2));
    expect(submitted[1].department).toBe('平台研发中心超长部门名称示例');
  });

  it('ac02 unauthorizedControlsDoNotTriggerRequestsAndRejectionClearsSensitive', async () => {
    const onSubmit = vi.fn();
    const view = render(
      <HHForm fields={fields} initial={{ department: '平台研发中心', scope: 'all', token: 'sample-secret' }} onSubmit={onSubmit} onCancel={() => undefined} authorized={false} />,
    );
    expect(screen.getByText('当前账号无权操作，控件已禁用。')).toBeTruthy();
    expect((screen.getByRole('button', { name: /提\s*交/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByLabelText('部门名称') as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: /提\s*交/ }));
    expect(onSubmit).not.toHaveBeenCalled();

    // 有权状态下遇到拒绝（FORBIDDEN）清理敏感字段、保留合法非敏感字段
    const rejectSubmit = vi.fn(async () => {
      throw { code: 'FORBIDDEN', message: '无权写入，请重新授权', requestId: 'req-deny' };
    });
    view.rerender(<HHForm fields={fields} initial={{ department: '平台研发中心', scope: 'all', token: 'sample-secret' }} onSubmit={rejectSubmit} onCancel={() => undefined} authorized />);
    const dept = screen.getByLabelText('部门名称');
    fireEvent.change(dept, { target: { value: '平台研发中心' } });
    fireEvent.change(screen.getByLabelText('凭据口令'), { target: { value: 'sample-secret' } });
    fireEvent.click(screen.getByRole('button', { name: /提\s*交/ }));
    await waitFor(() => expect(rejectSubmit).toHaveBeenCalledTimes(1));
    await waitFor(() => expect(screen.getByText('无权写入，请重新授权')).toBeTruthy());
    expect((screen.getByLabelText('部门名称') as HTMLInputElement).value).toBe('平台研发中心');
    expect((screen.getByLabelText('凭据口令') as HTMLInputElement).value).toBe('');
  });

  it('ac02 missingFieldUploadInterruptVersionConflictAreRecoverable', async () => {
    // 字段缺失反馈并可在补齐后恢复
    expect(validateFields([fields[1]], {})).toEqual({ scope: '请选择数据范围' });
    expect(canConfirmChanges([{ id: 'a', label: '角色', before: '查看', after: '管理员' }], false, '')).toBe(false);
    expect(normalizeError('错'.repeat(300)).length).toBe(MAX_ERROR_LENGTH);
    expect(isSensitiveRejection({ code: 'SESSION_EXPIRED' })).toBe(true);
    expect(isVersionConflict({ code: 'VERSION_CONFLICT' })).toBe(true);
    expect(clearSensitiveValues(fields, { department: 'A', token: 'secret' })).toEqual({ department: 'A', token: '' });

    // 版本冲突：HHForm 展示冲突反馈并可重新加载恢复
    const onReload = vi.fn();
    const conflictForm = render(
      <HHForm fields={[fields[0]]} initial={{ department: '平台研发中心' }} onSubmit={vi.fn()} onCancel={() => undefined} conflict onReload={onReload} />,
    );
    expect(screen.getByText(CONFLICT_MESSAGE)).toBeTruthy();
    expect((screen.getByRole('button', { name: /提\s*交/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '重新加载' }));
    expect(onReload).toHaveBeenCalledTimes(1);
    conflictForm.unmount();

    // 上传：空态、中断重试、失败重试、完成、禁用不触发、选择文件回调
    const files: FileView[] = [
      { id: 'f1', name: '长文件名附件-'.repeat(5) + '.pdf', status: 'interrupted' },
      { id: 'f2', name: 'broken.zip', status: 'failed', error: ' 传输失败 ' },
      { id: 'f3', name: 'done.txt', status: 'done' },
      { id: 'f4', name: 'uploading.zip', status: 'uploading', progress: 42 },
    ];
    const onSelect = vi.fn();
    const onRetry = vi.fn();
    const upload = render(<HHUpload files={[]} onSelect={onSelect} onRetry={onRetry} />);
    expect(screen.getByText(UPLOAD_EMPTY_MESSAGE)).toBeTruthy();
    upload.rerender(<HHUpload files={files} onSelect={onSelect} onRetry={onRetry} />);
    expect(screen.getByText(UPLOAD_INTERRUPTED_MESSAGE)).toBeTruthy();
    expect(screen.getByText('上传失败：传输失败')).toBeTruthy();
    expect(screen.getByText('上传中 42%')).toBeTruthy();
    expect(screen.getByText('已完成')).toBeTruthy();
    const retryButtons = screen.getAllByRole('button', { name: /重\s*试/ });
    expect(retryButtons.length).toBe(2);
    fireEvent.click(retryButtons[0]);
    expect(onRetry).toHaveBeenCalledWith('f1');
    const fileInput = screen.getByLabelText('选择文件');
    const picked = new File(['sample'], 'sample.txt', { type: 'text/plain' });
    fireEvent.change(fileInput, { target: { files: [picked] } });
    expect(onSelect).toHaveBeenCalledWith(picked);
    expect(screen.getByText('已选择：sample.txt')).toBeTruthy();
    upload.rerender(<HHUpload files={files} disabled onSelect={onSelect} onRetry={onRetry} />);
    expect((screen.getByLabelText('选择文件') as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getAllByRole('button', { name: /重\s*试/ })[0]);
    expect(onRetry).toHaveBeenCalledTimes(1);

    // HHStatus：无权不渲染正文，错误展示请求号并重试
    const retryStatus = vi.fn();
    const status = render(
      <HHStatus phase="unauthorized" requestId="req-u04-deny" onRetry={retryStatus}>
        <p>敏感正文不应出现</p>
      </HHStatus>,
    );
    expect(screen.getByText('无权访问，已隐藏正文内容。')).toBeTruthy();
    expect(screen.queryByText('敏感正文不应出现')).toBeNull();
    status.rerender(<HHStatus phase="error" requestId="req-u04-err" errorText={'异常'.repeat(150)} onRetry={retryStatus} />);
    expect(screen.getByText('请求编号：req-u04-err')).toBeTruthy();
    const errText = document.querySelector('.hh-status-text')?.textContent ?? '';
    expect(errText.length).toBeLessThanOrEqual(MAX_ERROR_LENGTH);
    fireEvent.click(screen.getByRole('button', { name: '重新读取' }));
    expect(retryStatus).toHaveBeenCalledTimes(1);
    status.rerender(<HHStatus phase="empty" onRetry={retryStatus} />);
    expect(screen.getByText('暂无数据')).toBeTruthy();
    status.rerender(
      <HHStatus phase="ready">
        <p>正文可见</p>
      </HHStatus>,
    );
    expect(screen.getByText('正文可见')).toBeTruthy();
    status.unmount();

    // HHConfirmDiff：空变更、冲突、原因为空、双击只提交一次、取消零写
    const changes: DiffItem[] = [{ id: 'c1', label: '角色范围', before: '查看', after: '管理员' }];
    const onConfirm = vi.fn();
    const onCancel = vi.fn();
    const diff = render(<HHConfirmDiff changes={[]} onConfirm={onConfirm} onCancel={onCancel} />);
    expect(screen.getByText(EMPTY_CHANGES_MESSAGE)).toBeTruthy();
    expect((screen.getByRole('button', { name: /确认提交/ }) as HTMLButtonElement).disabled).toBe(true);

    diff.rerender(<HHConfirmDiff changes={[{ ...changes[0], conflict: true }]} onConfirm={onConfirm} onCancel={onCancel} />);
    expect(screen.getByText(CONFLICT_MESSAGE)).toBeTruthy();
    expect((screen.getByRole('button', { name: /确认提交/ }) as HTMLButtonElement).disabled).toBe(true);

    diff.rerender(<HHConfirmDiff changes={changes} onConfirm={onConfirm} onCancel={onCancel} />);
    fireEvent.click(screen.getByRole('button', { name: /确认提交/ }));
    await waitFor(() => expect(screen.getByText(REASON_REQUIRED_MESSAGE)).toBeTruthy());
    expect(document.activeElement).toBe(screen.getByLabelText('变更原因'));
    expect(onConfirm).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: /取\s*消/ }));
    expect(onCancel).toHaveBeenCalledTimes(1);
    expect(onConfirm).not.toHaveBeenCalled();

    let resolveConfirm: (() => void) | null = null;
    const confirmPending = vi.fn(
      () =>
        new Promise<void>((resolve) => {
          resolveConfirm = resolve;
        }),
    );
    diff.rerender(<HHConfirmDiff changes={changes} onConfirm={confirmPending} onCancel={onCancel} />);
    fireEvent.change(screen.getByLabelText('变更原因'), { target: { value: '  开通管理员角色  ' } });
    fireEvent.click(screen.getByRole('button', { name: /确认提交/ }));
    fireEvent.click(screen.getByRole('button', { name: /提交中/ }));
    await waitFor(() => expect(confirmPending).toHaveBeenCalledTimes(1));
    expect(confirmPending).toHaveBeenCalledWith('开通管理员角色');
    resolveConfirm?.();
    await waitFor(() => expect(screen.getByRole('button', { name: /确认提交/ })).toBeTruthy());
  });
});
