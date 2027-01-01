// 反例一：标准页面硬编码颜色与内联样式常量。
import React from 'react';

export function HardcodedColorBadge() {
  return <span style={{ color: '#b91c1c', padding: 16 }}>红色状态</span>;
}
