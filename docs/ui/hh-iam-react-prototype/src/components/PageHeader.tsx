import React from 'react'
import { Space } from 'antd'
import { Typography } from 'antd'
const { Title, Text } = Typography

export function PageHeader({title,desc,extra}:{title:React.ReactNode;desc?:React.ReactNode;extra?:React.ReactNode}) {
  return <div className="page-head"><div className="page-head-copy"><Title level={4}>{title}</Title>{desc&&<Text type="secondary">{desc}</Text>}</div>{extra&&<Space>{extra}</Space>}</div>
}
