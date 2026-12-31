import React, { useEffect, useRef, useState } from 'react';
import { Button, Input } from 'antd';
import {
  CONFLICT_MESSAGE,
  EMPTY_CHANGES_MESSAGE,
  MAX_ERROR_LENGTH,
  REASON_REQUIRED_MESSAGE,
  canConfirmChanges,
  hasConflict,
  normalizeError,
  type DiffItem,
} from './formModel';
import './components.css';

export interface HHConfirmDiffProps {
  changes: DiffItem[];
  blocked?: boolean;
  onConfirm: (reason: string) => void | Promise<void>;
  onCancel: () => void;
}

/**
 * 差异确认框（CMP-008）：宽 520、页脚 64；原因必填，存在阻塞或冲突不可提交，
 * 取消零写，提交中防连点，失败保留已填原因供重试。
 */
export default function HHConfirmDiff({ changes, blocked = false, onConfirm, onCancel }: HHConfirmDiffProps) {
  const [reason, setReason] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const busyRef = useRef(false);
  const reasonRef = useRef<{ focus?: () => void } | null>(null);
  const conflict = hasConflict(changes);
  const disabledBase = blocked || conflict || changes.length === 0;

  useEffect(() => {
    if (attempt > 0 && !reason.trim()) reasonRef.current?.focus?.();
  }, [attempt, reason]);

  const handleConfirm = async () => {
    if (disabledBase || busyRef.current) return;
    if (!reason.trim()) {
      setError(REASON_REQUIRED_MESSAGE);
      setAttempt((value) => value + 1);
      return;
    }
    if (!canConfirmChanges(changes, blocked, reason)) return;
    busyRef.current = true;
    setBusy(true);
    setError('');
    try {
      await onConfirm(reason.trim());
    } catch (failure) {
      const text = failure instanceof Error ? failure.message : String(failure ?? '提交失败');
      setError(normalizeError(text).slice(0, MAX_ERROR_LENGTH));
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  return (
    <section className="hh-confirm-diff" role="dialog" aria-label="变更确认">
      <header className="hh-confirm-head">
        <h2>确认变更</h2>
        <p>请核对以下差异，提交后将按变更内容生效。</p>
      </header>
      <div className="hh-confirm-body">
        {changes.length === 0 ? (
          <p className="hh-empty" role="status">{EMPTY_CHANGES_MESSAGE}</p>
        ) : (
          <ul className="hh-diff-list" aria-label="变更差异">
            {changes.map((change) => (
              <li key={change.id} className={`hh-diff-item${change.conflict ? ' hh-diff-conflict' : ''}`}>
                <span className="hh-diff-label">{change.label}</span>
                <div className="hh-diff-values">
                  <span className="hh-diff-before">原值：{change.before || '—'}</span>
                  <span className="hh-diff-arrow" aria-hidden="true">→</span>
                  <span className="hh-diff-after">新值：{change.after || '—'}</span>
                </div>
                {change.conflict ? <span className="hh-field-error">该项存在版本冲突</span> : null}
              </li>
            ))}
          </ul>
        )}

        {blocked || conflict ? (
          <div className="hh-form-error" role="alert">
            {blocked ? '当前操作被阻塞，暂不可提交。' : CONFLICT_MESSAGE}
          </div>
        ) : null}

        <div className="hh-field">
          <label className="hh-field-label" htmlFor="hh-confirm-reason">
            变更原因 <span aria-hidden="true">*</span>
          </label>
          <Input.TextArea
            id="hh-confirm-reason"
            aria-label="变更原因"
            aria-invalid={error ? true : undefined}
            ref={(element) => {
              reasonRef.current = element as unknown as { focus?: () => void } | null;
            }}
            value={reason}
            disabled={busy || disabledBase}
            maxLength={200}
            placeholder="请填写变更原因"
            autoSize={{ minRows: 2, maxRows: 4 }}
            onChange={(event) => {
              setReason(event.target.value);
              if (error) setError('');
            }}
          />
          {error ? (
            <p className="hh-field-error" role="alert">
              {error}
            </p>
          ) : null}
        </div>
      </div>
      <footer className="hh-confirm-footer">
        <Button className="hh-btn" onClick={onCancel} disabled={busy}>
          取消
        </Button>
        <Button
          type="primary"
          className="hh-btn hh-btn-primary"
          onClick={handleConfirm}
          disabled={disabledBase || busy}
          loading={busy}
        >
          {busy ? '提交中…' : '确认提交'}
        </Button>
      </footer>
    </section>
  );
}
