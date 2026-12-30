import { defineConfig } from '@umijs/max';
import path from 'node:path';

export default defineConfig({
  title: 'HH Framework',
  history: { type: 'browser' },
  hash: true,
  outputPath: 'dist',
  publicPath: '/',
  mfsu: false,
  esbuildMinifyIIFE: true,
  npmClient: 'pnpm',
  antd: false,
  access: false,
  model: false,
  initialState: false,
  request: false,
  layout: false,
  locale: false,
  favicons: [],
  routes: [
    {
      path: '/',
      component: '@/pages/Home',
    },
  ],
  alias: {
    '@hh/web-core': path.resolve(__dirname, '../../../foundation/web/core/src/index.ts'),
  },
});