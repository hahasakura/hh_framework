import React from 'react'
import type { ReactNode } from 'react'
import 'antd/dist/reset.css'
import './styles.css'
import { ThemeModeProvider } from './theme-mode'

// 兼容旧版独立系统深链 #@<系统名>/<菜单key>：hash 路由要求路径以 / 开始。
// 首次加载由 config.ts 的 headScripts 提前改写；运行期（手动改地址栏、锚点跳转）在这里兜底。
function normalizeSystemHash() {
  if (typeof window === 'undefined') return
  const hash = window.location.hash
  if (hash.startsWith('#@')) {
    try {
      window.history.replaceState(null, '', '#/' + hash.slice(1))
    } catch {
      /* ignore */
    }
  }
}

normalizeSystemHash()
if (typeof window !== 'undefined') {
  // 捕获阶段先于路由的 popstate 监听执行，保证路由读取到的是改写后的地址。
  window.addEventListener('popstate', normalizeSystemHash, true)
  window.addEventListener('hashchange', normalizeSystemHash, true)
}

// Umi 运行时配置：全局注入 zhCN、明暗主题与 antd App 上下文（useFeedback 依赖）。
// 原 Vite 入口 src/main.tsx 的职责迁移到此文件。
export function rootContainer(container: ReactNode) {
  return <ThemeModeProvider>{container}</ThemeModeProvider>
}
