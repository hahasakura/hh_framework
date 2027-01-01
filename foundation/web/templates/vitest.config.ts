import { fileURLToPath } from 'node:url';

// 复用 sandbox-web 已安装的 React/antd/ProComponents/vitest 依赖，不在本卡新增依赖或锁文件改动
const sandboxModules = fileURLToPath(new URL('../../../applications/sandbox-web/node_modules/', import.meta.url));

export default {
  root: fileURLToPath(new URL('.', import.meta.url)),
  resolve: {
    alias: {
      react: `${sandboxModules}react`,
      'react-dom': `${sandboxModules}react-dom`,
      antd: `${sandboxModules}antd`,
      '@ant-design/pro-components': `${sandboxModules}@ant-design/pro-components`,
      '@testing-library/react': `${sandboxModules}@testing-library/react`,
    },
  },
  test: {
    environment: 'jsdom',
    setupFiles: ['./tests/setup.ts'],
    include: ['tests/**/*.test.tsx'],
    globals: false,
  },
};
