// 合法样本：HH 框架封装允许白名单 antd、ProComponents 与图标控件。
import React from 'react';
import { ReloadOutlined } from '@ant-design/icons';
import { Button, Space, Tag } from 'antd';
import { ProTable, type ProColumns } from '@ant-design/pro-components';

export interface HHLegalWrapperProps {
  columns: ProColumns<Record<string, unknown>>[];
  rows: Record<string, unknown>[];
  loading?: boolean;
}

export function HHLegalWrapper({ columns, rows, loading }: HHLegalWrapperProps) {
  return (
    <Space direction="vertical" size={12}>
      <Space>
        <Button type="primary" icon={<ReloadOutlined />}>刷新</Button>
        <Tag>框架封装</Tag>
      </Space>
      <ProTable columns={columns} dataSource={rows} loading={loading} rowKey="id" search={false} />
    </Space>
  );
}
