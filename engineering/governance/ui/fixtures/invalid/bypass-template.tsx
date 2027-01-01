// 反例三：标准业务页直接导入 ProTable 与 antd Table，绕过 HH 列表模板。
import React from 'react';
import { Table } from 'antd';
import { ProTable } from '@ant-design/pro-components';

export function BypassTemplateList({ rows }: { rows: Array<Record<string, unknown>> }) {
  return (
    <div>
      <ProTable columns={[]} dataSource={rows} rowKey="id" />
      <Table columns={[]} dataSource={rows} rowKey="id" />
    </div>
  );
}
