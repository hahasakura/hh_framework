// 反例：HH 封装导入未列入控件白名单的 DatePicker。
import React from 'react';
import { DatePicker } from 'antd';

export function UnlistedControl() {
  return <DatePicker />;
}
