// 合法样本：标准业务页通过 HH 模板与白名单基础控件组合，不硬编码视觉常量。
import React from 'react';
import { Button, Space, Tag } from 'antd';
import { HHList } from '@hh/web-templates';

export interface StandardMemberRow {
  id: string;
  name: string;
  status: string;
}

export function StandardMemberPage({ rows }: { rows: StandardMemberRow[] }) {
  const columns = [
    { title: '成员', dataIndex: 'name' },
    { title: '状态', dataIndex: 'status', render: (_: unknown, row: StandardMemberRow) => <Tag>{row.status}</Tag> },
  ];
  return (
    <HHList
      title="组织成员"
      columns={columns}
      dataSource={rows}
      toolbar={<Space><Button type="primary">新增成员</Button></Space>}
    />
  );
}
