/**
 * HHDetail（CMP-007）：基于 ProDescriptions 与 U04 HHForm 的受控详情模板。
 * 抽屉宽 560、内边距 20；关闭归还焦点；未授权字段不进入 DOM；
 * 同一份 TemplateField 同时驱动只读详情与编辑表单，非法配置拒绝渲染。
 */
import React, { useEffect, useMemo, useRef } from 'react';
import { Button, Drawer } from 'antd';
import { ProDescriptions } from '@ant-design/pro-components';
import HHForm from '../components/HHForm';
import HHStatus from '../components/HHStatus';
import { toFormFields } from '../schema/templateSchema';
import {
  TemplateConfigError,
  assertValidTemplateConfig,
  type TemplateField,
  type Values,
} from '../schema/templateSchema';
import { isRegisteredTemplateComponent, resolveTemplateComponent } from './componentRegistry';
import './template.css';

export interface HHDetailProps<T extends { id: string }> {
  item: T | null | undefined;
  fields: TemplateField[];
  readOnly?: boolean;
  onClose: () => void;
  /** 编辑模式下的保存回调；未提供时始终按只读展示。 */
  onSave?: (values: Values) => void | Promise<void>;
  /** 当前账号无权查看的字段，完全不进入 DOM。 */
  unauthorizedFields?: string[];
  title?: string;
  open?: boolean;
}

function detailText(field: TemplateField, value: unknown): string {
  if (value === undefined || value === null || value === '') return '—';
  if (field.type === 'select' && field.options) {
    const matched = field.options.find((option) => option.value === String(value));
    if (matched) return matched.label;
  }
  return String(value);
}

export default function HHDetail<T extends { id: string }>(props: HHDetailProps<T>) {
  const {
    item,
    fields,
    readOnly = true,
    onClose,
    onSave,
    unauthorizedFields = [],
    title = '记录详情',
    open = true,
  } = props;
  // 首次渲染时记录打开前的焦点元素，关闭或卸载后归还焦点
  const openerRef = useRef<HTMLElement | null>(
    typeof document !== 'undefined' && document.activeElement instanceof HTMLElement ? document.activeElement : null,
  );

  useEffect(() => () => {
    openerRef.current?.focus?.();
  }, []);

  const schemaError = useMemo(() => {
    try {
      assertValidTemplateConfig(fields, isRegisteredTemplateComponent);
      return '';
    } catch (failure) {
      return failure instanceof TemplateConfigError ? failure.message : '模板配置无效';
    }
  }, [fields]);

  const visibleFields = useMemo(() => {
    const hidden = new Set(Array.isArray(unauthorizedFields) ? unauthorizedFields : []);
    // 兼容非法配置传入非数组字段，交由上方 schemaError 展示拒绝态而不是在渲染期抛错
    const safeFields = Array.isArray(fields) ? fields : [];
    return safeFields.filter((field) => field.detailable !== false && !hidden.has(field.name));
  }, [fields, unauthorizedFields]);

  const handleClose = () => {
    openerRef.current?.focus?.();
    onClose();
  };

  if (schemaError) {
    return (
      <Drawer open={open} width={560} title={title} onClose={handleClose} closable={false} className="hh-detail-drawer">
        <div className="hh-template-rejected" role="alert">
          模板配置被拒绝：{schemaError}
        </div>
      </Drawer>
    );
  }

  const editable = readOnly === false && typeof onSave === 'function';

  let content: React.ReactNode;
  if (!item) {
    content = <HHStatus phase="empty" emptyText="未选择记录" />;
  } else if (editable) {
    const formFields = toFormFields(visibleFields);
    const initial: Values = {};
    for (const field of visibleFields) {
      initial[field.name] = (item as unknown as Record<string, unknown>)[field.name];
    }
    content = (
      // 以记录 id 作为 key，切换详情记录时重建表单状态，避免沿用上一条记录的输入
      <HHForm key={item.id} fields={formFields} initial={initial} submitText="保存" cancelText="取消" onSubmit={onSave!} onCancel={handleClose} />
    );
  } else {
    const columns = visibleFields.map((field) => ({
      title: field.label,
      dataIndex: field.name,
      key: field.name,
      render: (_value: unknown, record: T) => {
        const raw = (record as unknown as Record<string, unknown>)[field.name];
        if (field.component) {
          const Component = resolveTemplateComponent(field.component);
          if (!Component) {
            return <span className="hh-template-rejected" role="alert">扩展组件未注册，已拒绝渲染</span>;
          }
          return <Component {...(field.componentProps ?? {})} value={raw} record={record} />;
        }
        return (
          <span className="hh-detail-value" data-word-wrap="anywhere">
            {detailText(field, raw)}
          </span>
        );
      },
    }));
    content = (
      <ProDescriptions<T>
        className="hh-detail-desc"
        dataSource={item}
        column={1}
        colon
        size="small"
        columns={columns}
      />
    );
  }

  return (
    <Drawer
      className="hh-detail-drawer"
      open={open}
      width={560}
      title={title}
      closable={false}
      onClose={handleClose}
      styles={{ body: { padding: 20 }, header: { padding: 20 }, footer: { padding: 12 } }}
      footer={
        <div className="hh-detail-footer">
          <Button className="hh-btn" onClick={handleClose}>
            关闭
          </Button>
        </div>
      }
    >
      {content}
    </Drawer>
  );
}
