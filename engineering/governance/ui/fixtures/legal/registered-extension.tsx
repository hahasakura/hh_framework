// 合法样本：在 ui-extensions.json 登记的扩展区可使用白名单控件组合。
import React from 'react';
import { ReloadOutlined } from '@ant-design/icons';
import { Button } from 'antd';
import { ProTable } from '@ant-design/pro-components';

export function RegisteredExtensionPanel({ rows }: { rows: Array<Record<string, unknown>> }) {
  return (
    <section aria-label="登记扩展面板">
      <Button icon={<ReloadOutlined />}>刷新扩展</Button>
      <ProTable columns={[{ title: '名称', dataIndex: 'name' }]} dataSource={rows} rowKey="id" search={false} />
    </section>
  );
}
