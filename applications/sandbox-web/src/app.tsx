import React from 'react';
import { App as AntdApp, ConfigProvider } from 'antd';
import zhCN from 'antd/locale/zh_CN';
import { RuntimeConfigGate, loadRuntimeConfig } from '@hh/web-core';
import './global.css';

const theme = {
  token: {
    colorPrimary: '#245BE7',
    colorBgLayout: '#F5F7FB',
    colorBgContainer: '#FFFFFF',
    colorText: '#141C30',
    colorTextSecondary: '#475168',
    colorBorder: '#E9EBF0',
    borderRadius: 8,
  },
};

export function rootContainer(container: React.ReactNode) {
  return (
    <RuntimeConfigGate loader={() => loadRuntimeConfig()}>
      <ConfigProvider locale={zhCN} theme={theme}>
        <AntdApp>{container}</AntdApp>
      </ConfigProvider>
    </RuntimeConfigGate>
  );
}