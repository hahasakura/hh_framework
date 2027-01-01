import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Button, Input, Select } from 'antd';
import {
  CONFLICT_MESSAGE,
  classifyFailure,
  clearSensitiveValues,
  firstErrorField,
  initialValues,
  isSensitiveRejection,
  isVersionConflict,
  normalizeError,
  validateFields,
  type FieldDef,
  type FieldErrors,
  type Values,
} from './formModel';
import './components.css';

export interface HHFormProps {
  fields: FieldDef[];
  initial?: Values;
  onSubmit: (values: Values) => void | Promise<void>;
  onCancel: () => void;
  submitText?: string;
  cancelText?: string;
  /** 未授权时禁用全部控件，不触发任何请求。 */
  authorized?: boolean;
  disabled?: boolean;
  /** 外部版本冲突状态：给出反馈并可重新加载恢复。 */
  conflict?: boolean;
  onReload?: () => void;
}

type FormStatus = 'idle' | 'submitting' | 'rejected' | 'conflict';

/**
 * 统一表单（CMP-005）：校验失败定位首个错误字段、提交中防连点、
 * 取消零写、失败保留合法输入；无权/拒绝时清空敏感字段。
 */
export default function HHForm({
  fields,
  initial = {},
  onSubmit,
  onCancel,
  submitText = '提交',
  cancelText = '取消',
  authorized = true,
  disabled = false,
  conflict = false,
  onReload,
}: HHFormProps) {
  const [values, setValues] = useState<Values>(() => initialValues(fields, initial));
  const [errors, setErrors] = useState<FieldErrors>({});
  const [status, setStatus] = useState<FormStatus>('idle');
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const busyRef = useRef(false);
  const fieldRefs = useRef<Record<string, { focus?: () => void } | null>>({});

  const controlsDisabled = disabled || !authorized;
  const blocked = controlsDisabled || busy || conflict || status === 'conflict';

  // 每次提交尝试后聚焦首个无效字段
  useEffect(() => {
    if (attempt === 0) return;
    const first = firstErrorField(fields, errors);
    if (first) fieldRefs.current[first]?.focus?.();
  }, [attempt, errors, fields]);

  const updateValue = (name: string, value: unknown) => {
    setValues((previous) => ({ ...previous, [name]: value }));
    setErrors((previous) => {
      if (!previous[name]) return previous;
      const next = { ...previous };
      delete next[name];
      return next;
    });
  };

  const handleSubmit = async (event: React.FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (blocked || busyRef.current) return;
    const nextErrors = validateFields(fields, values);
    setErrors(nextErrors);
    setAttempt((value) => value + 1);
    if (Object.keys(nextErrors).length > 0) {
      setStatus('idle');
      setMessage('');
      return;
    }
    // 同步忙碌锁：同一帧内双击只产生一次提交意图
    busyRef.current = true;
    setBusy(true);
    setStatus('submitting');
    setMessage('');
    const payload: Values = {};
    for (const field of fields) {
      const raw = values[field.name];
      payload[field.name] = typeof raw === 'string' ? raw.trim() : raw;
    }
    try {
      await onSubmit(payload);
      setStatus('idle');
    } catch (error) {
      const failure = classifyFailure(error);
      if (isSensitiveRejection(failure)) {
        setValues((previous) => clearSensitiveValues(fields, previous));
      }
      if (isVersionConflict(failure)) {
        setStatus('conflict');
        setMessage(CONFLICT_MESSAGE);
      } else {
        setStatus('rejected');
        setMessage(normalizeError(failure.message ?? '提交失败'));
      }
    } finally {
      busyRef.current = false;
      setBusy(false);
    }
  };

  const handleCancel = () => {
    if (busy) return;
    onCancel();
  };

  const hasConflict = conflict || status === 'conflict';
  const conflictRecoverable = hasConflict && Boolean(onReload);

  const handleReload = () => {
    // 点击重新加载时结束内部冲突态；外部 conflict 仍以受控 prop 为准
    if (status === 'conflict') {
      setStatus('idle');
      setMessage('');
    }
    onReload?.();
  };

  const optionsById = useMemo(() => {
    const map: Record<string, FieldDef['options']> = {};
    for (const field of fields) map[field.name] = field.options ?? [];
    return map;
  }, [fields]);

  return (
    <form className="hh-form" onSubmit={handleSubmit} noValidate aria-label="标准表单">
      {!authorized ? (
        <p className="hh-form-notice" role="status">
          当前账号无权操作，控件已禁用。
        </p>
      ) : null}

      {fields.map((field) => {
        const id = `hh-field-${field.name}`;
        const errorId = `${id}-error`;
        const error = errors[field.name];
        const value = values[field.name];
        const fieldDisabled = controlsDisabled || busy;
        const commonProps = {
          id,
          'aria-label': field.label,
          'aria-invalid': error ? true : undefined,
          'aria-describedby': error ? errorId : undefined,
        };
        return (
          <div key={field.name} className={`hh-field${error ? ' hh-field-invalid' : ''}`}>
            <label className="hh-field-label" htmlFor={id}>
              {field.label}
              {field.required ? <span aria-hidden="true"> *</span> : null}
            </label>
            {field.type === 'readonly' ? (
              <output id={id} className="hh-field-readonly" aria-label={field.label}>
                {String(value ?? '') || '—'}
              </output>
            ) : field.type === 'textarea' ? (
              <Input.TextArea
                {...commonProps}
                ref={(element) => {
                  fieldRefs.current[field.name] = element as unknown as { focus?: () => void } | null;
                }}
                value={typeof value === 'string' ? value : ''}
                placeholder={field.placeholder}
                maxLength={field.maxLength}
                disabled={fieldDisabled}
                autoSize={{ minRows: 3, maxRows: 6 }}
                onChange={(event) => updateValue(field.name, event.target.value)}
              />
            ) : field.type === 'select' ? (
              <Select
                {...commonProps}
                ref={(element) => {
                  fieldRefs.current[field.name] = element as unknown as { focus?: () => void } | null;
                }}
                className="hh-field-select"
                value={typeof value === 'string' && value !== '' ? value : undefined}
                options={[...(optionsById[field.name] ?? [])]}
                placeholder={field.placeholder}
                disabled={fieldDisabled}
                onChange={(next) => updateValue(field.name, next)}
              />
            ) : (
              <Input
                {...commonProps}
                ref={(element) => {
                  fieldRefs.current[field.name] = element as unknown as { focus?: () => void } | null;
                }}
                value={typeof value === 'string' ? value : ''}
                placeholder={field.placeholder}
                maxLength={field.maxLength}
                disabled={fieldDisabled}
                onChange={(event) => updateValue(field.name, event.target.value)}
              />
            )}
            {field.help ? <p className="hh-field-help">{field.help}</p> : null}
            {error ? (
              <p id={errorId} className="hh-field-error" role="alert">
                {error}
              </p>
            ) : null}
          </div>
        );
      })}

      <div className="hh-form-feedback" aria-live="assertive">
        {hasConflict ? (
          <div className="hh-form-error" role="alert">
            <span>{CONFLICT_MESSAGE}</span>
            {conflictRecoverable ? (
              <Button className="hh-btn" onClick={handleReload}>
                重新加载
              </Button>
            ) : null}
          </div>
        ) : message ? (
          <div className="hh-form-error" role="alert">
            {message}
          </div>
        ) : null}
      </div>

      <div className="hh-form-actions">
        <Button className="hh-btn" onClick={handleCancel} disabled={busy}>
          {cancelText}
        </Button>
        <Button type="primary" htmlType="submit" className="hh-btn hh-btn-primary" disabled={blocked} loading={busy}>
          {busy ? '提交中…' : submitText}
        </Button>
      </div>
    </form>
  );
}
