import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ReloadOutlined } from '@ant-design/icons';
import { ProForm, ProFormText, ProLayout, ProTable, type ProColumns } from '@ant-design/pro-components';
import { Alert, App as AntdApp, Button, Empty, Form, Space, Tag } from 'antd';
import { useRuntimeConfig } from '@hh/web-core';
import {
  fetchRuntimeSnapshot,
  isAbortError,
  makeUiRequestId,
  type RuntimeSnapshot,
} from '@/services/runtime';

export interface HomeProps {
  fetchImpl?: typeof fetch;
}

interface BaselineFormValues {
  note?: string;
}

export default function Home({ fetchImpl }: HomeProps) {
  const { config } = useRuntimeConfig();
  const { message, modal } = AntdApp.useApp();
  const [form] = Form.useForm<BaselineFormValues>();
  const [view, setView] = useState<RuntimeSnapshot>({ phase: 'loading' });
  const [submitting, setSubmitting] = useState(false);
  const ticketRef = useRef(0);
  const abortRef = useRef<AbortController | null>(null);

  const load = useCallback(async () => {
    const ticket = ticketRef.current + 1;
    ticketRef.current = ticket;
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    setView({ phase: 'loading' });
    try {
      const next = await fetchRuntimeSnapshot(config.apiBase, { fetchImpl, signal: controller.signal });
      if (ticket !== ticketRef.current) return;
      if (next.phase === 'unauthorized' || next.phase === 'error' || next.phase === 'empty') {
        setView({
          phase: next.phase,
          requestId: next.requestId,
          code: next.code,
          message: next.message,
        });
      } else {
        setView(next);
      }
    } catch (error) {
      if (isAbortError(error) || ticket !== ticketRef.current) return;
      setView({
        phase: 'error',
        code: 'UNAVAILABLE',
        message: '无法连接服务',
        requestId: makeUiRequestId(),
      });
    }
  }, [config.apiBase, fetchImpl]);

  useEffect(() => {
    void load();
    return () => {
      ticketRef.current += 1;
      abortRef.current?.abort();
    };
  }, [load]);

  const loading = view.phase === 'loading';
  const canContinue = view.phase === 'ready';
  const rows = view.phase === 'ready' || view.phase === 'not-ready' ? [view] : [];

  const columns: ProColumns<RuntimeSnapshot>[] = [
    { title: '服务版本', dataIndex: 'version', width: 110, renderText: (value) => value ?? '-' },
    {
      title: '就绪状态',
      dataIndex: 'readyStatus',
      width: 110,
      render: (_, row) => (
        <Tag color={row.readyStatus === 'READY' ? 'success' : 'error'}>{row.readyStatus ?? '-'}</Tag>
      ),
    },
    {
      title: '存活状态',
      dataIndex: 'liveStatus',
      width: 110,
      render: (_, row) => (
        <Tag color={row.liveStatus === 'UP' ? 'success' : 'error'}>{row.liveStatus ?? '-'}</Tag>
      ),
    },
    {
      title: '摘要',
      dataIndex: 'digest',
      width: 320,
      render: (_, row) => <code className="hh-digest">{row.digest ?? '-'}</code>,
    },
    {
      title: '请求编号',
      dataIndex: 'requestId',
      width: 190,
      render: (_, row) => <code className="hh-digest">{row.requestId ?? '-'}</code>,
    },
  ];

  const handleFinish = (values: BaselineFormValues) => {
    if (!canContinue || submitting) return;
    const note = values.note ?? '';
    modal.confirm({
      title: '确认提交检查备注？',
      content: `将提交检查备注“${note}”，仅用于组件基线验证。`,
      okText: '确认',
      cancelText: '取消',
      onOk: async () => {
        setSubmitting(true);
        try {
          message.success('已提交检查备注');
          form.resetFields();
        } finally {
          setSubmitting(false);
        }
      },
    });
  };

  const renderState = () => {
    if (view.phase === 'loading') {
      return (
        <div role="status" className="hh-state">
          <Alert type="info" showIcon message="正在读取服务状态…" />
        </div>
      );
    }
    if (view.phase === 'unauthorized') {
      return (
        <div className="hh-state">
          <Alert
            type="error"
            showIcon
            message="无权访问基础运行页"
            description={
              <Space wrap>
                <span>请求编号：<code>{view.requestId ?? '-'}</code></span>
                <a href={config.loginPath}>返回授权入口</a>
              </Space>
            }
          />
        </div>
      );
    }
    if (view.phase === 'error') {
      return (
        <div className="hh-state">
          <Alert
            type="error"
            showIcon
            message={`读取失败：${view.message ?? '未知错误'}`}
            description={
              <Space wrap>
                <span>请求编号：<code>{view.requestId ?? '-'}</code></span>
                <Button type="primary" onClick={() => void load()}>重新读取</Button>
              </Space>
            }
          />
        </div>
      );
    }
    if (view.phase === 'empty') {
      return (
        <Empty description="暂无基础运行页数据">
          <Space wrap>
            <Button onClick={() => void load()}>重新读取</Button>
            <a href={config.loginPath}>返回授权入口</a>
          </Space>
        </Empty>
      );
    }
    return (
      <>
        {view.phase === 'not-ready' ? (
          <Alert
            type="warning"
            showIcon
            message={view.message ?? '服务尚未就绪，已禁止继续演示'}
            description={<span>请求编号：<code>{view.requestId ?? '-'}</code></span>}
          />
        ) : null}
        <div className="hh-table-wrap">
          <ProTable<RuntimeSnapshot>
            rowKey={(row) => row.requestId ?? 'runtime-row'}
            search={false}
            options={false}
            pagination={false}
            toolBarRender={false}
            cardBordered={false}
            bordered
            size="small"
            columns={columns}
            dataSource={rows}
            scroll={{ x: 840 }}
            locale={{ emptyText: <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="暂无基础运行页数据" /> }}
          />
        </div>
      </>
    );
  };

  return (
    <ProLayout
      title="HH Framework"
      logo={false}
      layout="top"
      fixedHeader
      menuRender={false}
      contentStyle={{ padding: 0 }}
    >
      <main className="hh-main">
        <section className="hh-card" aria-labelledby="page-title">
          <div className="hh-page-head">
            <div>
              <h1 id="page-title">基础运行页</h1>
              <p className="hh-meta">应用 {config.appId} · 配置版本 {config.configVersion}</p>
            </div>
            <div className="hh-actions">
              <Button
                icon={<ReloadOutlined />}
                onClick={() => void load()}
                loading={loading}
                disabled={loading}
              >
                刷新
              </Button>
            </div>
          </div>

          {renderState()}

          <h2 className="hh-section-title">组件基线验证</h2>
          {!canContinue ? (
            <p className="hh-hint">
              {loading ? '正在读取服务状态，已禁用后续操作。' : '服务未就绪，已禁止继续演示。'}
            </p>
          ) : null}
          <ProForm<BaselineFormValues>
            form={form}
            layout="vertical"
            onFinish={handleFinish}
            submitter={{
              searchConfig: { submitText: '提交检查备注', resetText: '重置' },
              submitButtonProps: { disabled: !canContinue || submitting, loading: submitting },
              resetButtonProps: { disabled: !canContinue || submitting },
            }}
          >
            <ProFormText
              name="note"
              label="检查备注"
              placeholder="请输入检查备注"
              width="md"
              fieldProps={{ maxLength: 80 }}
              rules={[
                { required: true, message: '请输入检查备注' },
                { max: 40, message: '检查备注不能超过40个字符' },
              ]}
            />
          </ProForm>
        </section>
      </main>
    </ProLayout>
  );
}