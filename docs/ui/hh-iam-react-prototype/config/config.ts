import { defineConfig } from '@umijs/max'

// 生产构建使用相对路径以便直接打开 dist/index.html；开发环境不允许以 ./ 开头。
const publicPath = process.env.NODE_ENV === 'production' ? './' : '/'

// 架构指定：Umi Max 4 + antd 6（ADR-04）。
// 原型使用自有的 hash 深链（IAM：#/<菜单key>；独立系统：#/<系统名>/<菜单key>，兼容旧写法 #@<系统名>/<菜单key>），
// 因此启用 hash 路由并用通配路由把渲染交给 AppShell；模板编辑样例页单独挂在 #/design。
export default defineConfig({
  npmClient: 'pnpm',
  publicPath,
  title: '统一身份认证平台 · 交互原型',
  // HH Framework 浏览器图标（docs/ui/HH-Framework-IAM.html favicon）：文件位于 public/，构建时原样复制到 dist 根目录。
  links: [
    { rel: 'icon', href: publicPath + 'favicon.ico', sizes: '16x16 32x32 48x48' },
    { rel: 'icon', type: 'image/svg+xml', href: publicPath + 'favicon.svg', sizes: 'any' },
    { rel: 'icon', type: 'image/png', sizes: '32x32', href: publicPath + 'favicon-32x32.png' },
    { rel: 'apple-touch-icon', sizes: '180x180', href: publicPath + 'apple-touch-icon.png' },
  ],
  metas: [
    { name: 'viewport', content: 'width=device-width,initial-scale=1' },
    { name: 'theme-color', content: '#f5f7fb' },
  ],
  // 旧版独立系统深链以 #@ 开头，hash 路由要求路径以 / 起始，需在框架加载前改写一次。
  headScripts: [
    {
      content:
        "try{if(location.hash.indexOf('#@')===0){history.replaceState(null,'','#/'+location.hash.slice(1))}}catch(e){}",
    },
  ],
  antd: {},
  hash: true,
  // 多路由异步分包时隔离 esbuild 压缩辅助函数，避免 chunk 间命名冲突（Umi 4 构建要求）。
  esbuildMinifyIIFE: true,
  history: { type: 'hash' },
  routes: [
    { path: '/design', component: '@/design/DesignRoute' },
    { path: '/*', component: '@/shell/AppShell' },
  ],
})
