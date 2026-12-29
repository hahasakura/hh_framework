/**
 * 提取「公共页与系统通用资产」（不含 Ant Design 框架自带图标）。
 * 输出：design-assets/common-pages/
 * 运行：node scripts/extract-common-assets.mjs
 *
 * 内容：
 * - 应用切换 Loading（跳转登录 / 登录回调 / 权限校验）
 * - 路由懒加载占位
 * - 403 / 入口不可用错误页（含 6 种文案状态）
 * - 系统通用资产：品牌标志、应用导航九宫格、侧栏运行状态点、品牌位空位、favicon 缺口
 */
import fs from 'node:fs'
import path from 'node:path'
import { createRequire } from 'node:module'

const root = path.resolve(import.meta.dirname, '..')
const srcRoot = path.join(root, 'src')
const outRoot = path.join(root, 'design-assets', 'common-pages')
const assetDir = path.join(outRoot, 'assets')

fs.mkdirSync(path.join(assetDir, 'brand'), { recursive: true })
fs.mkdirSync(path.join(assetDir, 'icons'), { recursive: true })
fs.mkdirSync(path.join(assetDir, 'error'), { recursive: true })

/* 1. 品牌标志（源码原图，26 × 31 PNG） */
const brandSrc = path.join(srcRoot, 'assets', 'hahasakura-mark.png')
fs.copyFileSync(brandSrc, path.join(assetDir, 'brand', 'hahasakura-mark.png'))

/* 2. 顶栏应用导航九宫格（手写内联 SVG，原样抽出） */
const appShell = fs.readFileSync(path.join(srcRoot, 'shell', 'AppShell.tsx'), 'utf8')
if (!appShell.includes('length: 9') || !appShell.includes('5 * (i % 3)')) {
  console.warn('提示：AppShell.tsx 中九宫格绘制逻辑可能已变化，请核对 assets/icons/app-grid-9dots.svg')
}
const gridSvg =
  '<svg xmlns="http://www.w3.org/2000/svg" width="16" height="16" viewBox="0 0 16 16" fill="currentColor">\n' +
  '  <!-- 顶栏「应用导航」按钮：手写内联 SVG（AppShell.tsx），非 @ant-design/icons -->\n' +
  '  <rect x="1" y="1" width="3.5" height="3.5" rx=".8"/>\n' +
  '  <rect x="6" y="1" width="3.5" height="3.5" rx=".8"/>\n' +
  '  <rect x="11" y="1" width="3.5" height="3.5" rx=".8"/>\n' +
  '  <rect x="1" y="6" width="3.5" height="3.5" rx=".8"/>\n' +
  '  <rect x="6" y="6" width="3.5" height="3.5" rx=".8"/>\n' +
  '  <rect x="11" y="6" width="3.5" height="3.5" rx=".8"/>\n' +
  '  <rect x="1" y="11" width="3.5" height="3.5" rx=".8"/>\n' +
  '  <rect x="6" y="11" width="3.5" height="3.5" rx=".8"/>\n' +
  '  <rect x="11" y="11" width="3.5" height="3.5" rx=".8"/>\n' +
  '</svg>\n'
fs.writeFileSync(path.join(assetDir, 'icons', 'app-grid-9dots.svg'), gridSvg, 'utf8')

/* 3. 403 错误页当前使用的 Ant Design Result 插画（仅作错误页现状参考） */
const require = createRequire(path.join(root, 'package.json'))
const React = require('react')
const { renderToStaticMarkup } = require('react-dom/server')
let unauthorizedSrc = fs.readFileSync(path.join(root, 'node_modules', 'antd', 'es', 'result', 'unauthorized.js'), 'utf8')
unauthorizedSrc = unauthorizedSrc
  .replace(/^"use client";\s*/, '')
  .replace(/import \* as React from 'react';\s*/, '')
  .replace(/export default Unauthorized;\s*$/, '')
const Unauthorized = new Function('React', unauthorizedSrc + '\nreturn Unauthorized;')(React)
let error403Svg = renderToStaticMarkup(React.createElement(Unauthorized))
error403Svg = error403Svg.replace('<svg ', '<svg xmlns="http://www.w3.org/2000/svg" ')
fs.writeFileSync(path.join(assetDir, 'error', '403-illustration.svg'), error403Svg + '\n', 'utf8')

/* 4. 生成可视化预览页 */
const errorVariants = [
  {
    key: 'no-access',
    label: '无权限 / 未开通',
    title: '当前入口不可用',
    sub: '当前身份没有此入口的访问权限，或企业尚未开通。',
    actions: ['切换为租户管理员预览', '返回运行概览'],
  },
  {
    key: 'platform',
    label: '平台维护页',
    title: '用户管理',
    sub: '此功能由平台管理员维护，切换演示身份后即可查看。',
    actions: ['切换为平台管理员预览', '返回运行概览'],
  },
  {
    key: 'tenant',
    label: '租户维护页',
    title: '角色与授权',
    sub: '此功能由租户管理员维护，切换演示身份后即可查看。',
    actions: ['切换为租户管理员预览', '返回运行概览'],
  },
  {
    key: 'release',
    label: '版本核验页',
    title: '当前入口不可用',
    sub: '当前身份没有此入口的访问权限，或企业尚未开通。',
    actions: ['切换为版本核验人预览', '返回运行概览'],
  },
  {
    key: 'offline',
    label: '服务未就绪',
    title: '当前入口不可用',
    sub: '服务未就绪，请返回基础运行页恢复。',
    actions: ['返回运行概览'],
  },
  {
    key: 'dead',
    label: '链接已停用',
    title: '当前入口不可用',
    sub: '原链接已停用，请重新选择功能。',
    actions: ['返回运行概览'],
  },
]

const html = `<!doctype html>
<html lang="zh-CN" data-theme="light">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1" />
<title>公共页与系统通用资产 · hh-iam-react-prototype</title>
<style>
  :root {
    --font-sans: AlibabaSans, 'PingFang SC', 'Microsoft YaHei', system-ui, sans-serif;
    --brand: #245be7; --ink: #141c30; --secondary: #475168; --muted: #596277; --subtle: #8993a5;
    --line: #e9ebf0; --canvas: #f5f7fb; --surface: #ffffff; --fill: #f7f9fd; --highlight: #eaf0ff;
    --success: #047857; --brand-track: #dbe4ff; --brand-track-strong: #c7d6ff;
    --space-2: 8px; --space-3: 12px; --space-4: 16px; --space-6: 24px;
  }
  [data-theme='dark'] {
    --brand: #6c91ff; --ink: rgba(255,255,255,.88); --secondary: rgba(255,255,255,.65); --muted: rgba(255,255,255,.45); --subtle: rgba(255,255,255,.3);
    --line: #2a3247; --canvas: #0b1020; --surface: #141a2a; --fill: #1a2236; --highlight: #1b2a55;
    --success: #34d399; --brand-track: #23335f; --brand-track-strong: #2c4078;
  }
  * { box-sizing: border-box; }
  html, body { margin: 0; }
  body { background: var(--canvas); color: var(--ink); font: 400 14px/1.57142857 var(--font-sans); }
  header { padding: 32px 0 22px; border-bottom: 1px solid var(--line); background: var(--surface); }
  .wrap { max-width: 1180px; margin: 0 auto; padding: 0 32px; }
  h1 { margin: 0 0 6px; font-size: 24px; line-height: 32px; font-weight: 700; }
  .lead { margin: 0; color: var(--secondary); }
  .stats { display: flex; flex-wrap: wrap; gap: 10px; margin-top: 16px; }
  .stat { padding: 7px 12px; border: 1px solid var(--line); border-radius: 10px; background: var(--canvas); font-size: 13px; color: var(--secondary); }
  .stat b { color: var(--ink); font-size: 16px; margin-right: 4px; }
  .toolbar { display: flex; align-items: center; gap: 12px; padding: 12px 0; }
  .toolbar button { padding: 6px 12px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); color: var(--ink); font: inherit; font-size: 13px; cursor: pointer; }
  .toolbar span { color: var(--muted); font-size: 12px; }
  main { padding-bottom: 64px; }
  section { margin-top: 36px; }
  h2 { margin: 0 0 14px; font-size: 18px; line-height: 28px; }
  h2 small { margin-left: 8px; color: var(--muted); font-size: 12px; font-weight: 400; }
  .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(360px, 1fr)); gap: 16px; }
  .panel { background: var(--surface); border: 1px solid var(--line); border-radius: 12px; overflow: hidden; }
  .panel-head { display: flex; align-items: baseline; justify-content: space-between; gap: 10px; padding: 14px 16px 10px; }
  .panel-head b { font-size: 15px; font-weight: 600; }
  .panel-head span { color: var(--muted); font-size: 12px; }
  .stage { position: relative; border-top: 1px solid var(--line); background: var(--canvas); overflow: hidden; }
  .stage.h220 { height: 220px; }
  .stage.h240 { height: 240px; }
  .stage.h540 { height: 540px; }
  .stage.h430 { height: 430px; }
  .spec { margin: 0; padding: 12px 16px 14px; border-top: 1px solid var(--line); color: var(--secondary); font-size: 12px; line-height: 1.7; }
  .spec b { color: var(--ink); font-weight: 600; }
  .spec code { font-family: Consolas, 'Courier New', monospace; font-size: 11.5px; color: var(--brand); }

  /* ===== 以下 Loading 样式 1:1 取自 src/styles/loading.css ===== */
  .stage .app-switch-screen { position: absolute; inset: 0; z-index: 1; }
  .app-switch-screen { display: flex; align-items: center; justify-content: center; background: var(--canvas); }
  .app-switch-toast { display: inline-flex; align-items: center; gap: 10px; min-height: 44px; padding: 10px var(--space-4); border: 1px solid var(--line); border-radius: 8px; background: var(--surface); box-shadow: 0 2px 10px rgba(20,28,48,.06); color: var(--ink); font-size: 13px; line-height: 20px; white-space: nowrap; }
  .app-switch-spinner { width: 16px; height: 16px; flex: none; border: 2px solid var(--brand-track); border-top-color: var(--brand); border-radius: 50%; animation: app-switch-spin .75s linear infinite; }
  .app-switch-permission { flex-direction: column; padding: var(--space-6); overflow-y: auto; }
  .app-switch-brand { display: flex; align-items: center; gap: 10px; margin-bottom: 22px; color: var(--ink); line-height: 1; }
  .app-switch-mark { display: block; width: 26px; height: auto; flex: none; }
  .app-switch-brand b { color: var(--ink); font-size: 16px; font-weight: 600; letter-spacing: -.1px; }
  .app-switch-brand > span:last-child { margin-left: 2px; padding-left: var(--space-3); border-left: 1px solid var(--line); color: var(--secondary); font-size: 12px; font-weight: 400; }
  .app-switch-card { width: min(460px, 100%); padding: 28px var(--space-6) 26px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); box-shadow: 0 2px 10px rgba(20,28,48,.04); text-align: center; }
  .app-switch-ring { display: grid; place-items: center; width: 56px; height: 56px; margin: 0 auto 14px; border-radius: 50%; background: var(--highlight); }
  .app-switch-spinner.lg { width: 28px; height: 28px; border-width: 3px; border-color: var(--brand-track-strong); border-top-color: var(--brand); }
  .app-switch-step { display: block; margin-bottom: var(--space-2); color: var(--secondary); font-size: 12px; line-height: 18px; }
  .app-switch-card h1 { margin: 0 0 10px; color: var(--ink); font-size: 20px; font-weight: 600; line-height: 28px; }
  .app-switch-card p { margin: 0; color: var(--secondary); font-size: 13px; line-height: 20px; }
  .app-switch-note { margin-top: 14px; color: var(--muted); font-size: 11px; line-height: 18px; }
  @keyframes app-switch-spin { to { transform: rotate(360deg); } }
  @media (prefers-reduced-motion: reduce) { .app-switch-spinner { animation-duration: 1.6s; } }
  .hh-route-loading { position: absolute; inset: 0; display: grid; place-items: center; min-height: 240px; color: var(--muted); font-size: 13px; }

  /* ===== 403 错误页（Ant Design Result 布局还原） ===== */
  .ant-result { display: flex; flex-direction: column; align-items: center; justify-content: center; height: 100%; padding: 32px 24px; text-align: center; }
  .ant-result-icon svg { display: block; width: 251px; height: 294px; }
  .ant-result-title { margin-top: 24px; color: var(--ink); font-size: 24px; line-height: 1.3333; font-weight: 500; }
  .ant-result-subtitle { margin-top: 8px; color: var(--secondary); font-size: 14px; line-height: 1.5714; }
  .ant-result-extra { display: flex; flex-wrap: wrap; justify-content: center; gap: 8px; margin-top: 24px; }
  .ant-btn { display: inline-flex; align-items: center; justify-content: center; height: 32px; padding: 4px 15px; border: 1px solid var(--line); border-radius: 8px; background: var(--surface); color: var(--ink); font: inherit; font-size: 14px; cursor: default; }
  .ant-btn.primary { border-color: var(--brand); background: var(--brand); color: #fff; }
  .variants { display: flex; flex-wrap: wrap; gap: 8px; padding: 12px 16px; border-top: 1px solid var(--line); }
  .variants button { padding: 5px 10px; border: 1px solid var(--line); border-radius: 999px; background: var(--surface); color: var(--secondary); font: inherit; font-size: 12px; cursor: pointer; }
  .variants button.active { border-color: var(--brand); background: var(--highlight); color: var(--brand); }
  .state-table { width: 100%; margin-top: 14px; border-collapse: collapse; background: var(--surface); border: 1px solid var(--line); border-radius: 12px; overflow: hidden; font-size: 13px; }
  .state-table th, .state-table td { padding: 9px 12px; border-bottom: 1px solid var(--line); text-align: left; vertical-align: top; }
  .state-table th { color: var(--muted); font-weight: 500; font-size: 12px; background: var(--fill); }
  .state-table tr:last-child td { border-bottom: 0; }
  .state-table td:first-child { color: var(--secondary); white-space: nowrap; }

  /* ===== 系统通用资产 ===== */
  .asset { display: flex; gap: 14px; padding: 16px; background: var(--surface); border: 1px solid var(--line); border-radius: 12px; }
  .asset .tile { flex: none; display: grid; place-items: center; min-width: 92px; height: 92px; padding: 10px; border-radius: 10px; background: var(--canvas); border: 1px solid var(--line); }
  .asset .tile.white { background: #fff; }
  .asset .tile svg { width: 40px; height: 40px; }
  .asset .info b { display: block; font-size: 15px; margin-bottom: 2px; }
  .asset .info code { font-family: Consolas, 'Courier New', monospace; font-size: 11.5px; color: var(--brand); word-break: break-all; }
  .asset .info p { margin: 6px 0 0; color: var(--secondary); font-size: 12px; line-height: 1.7; }
  .pulse-dot { display: inline-block; width: 6px; height: 6px; border-radius: 50%; background: var(--success); }
  .placeholder-logo { display: grid; place-items: center; width: 44px; height: 44px; color: var(--brand); font-size: 34px; }
  .gap { border-style: dashed; }
  .gap .tile { background: transparent; border-style: dashed; color: var(--muted); font-size: 12px; text-align: center; }
  .notes { margin-top: 14px; padding: 14px 18px; border: 1px solid var(--line); border-radius: 12px; background: var(--surface); color: var(--secondary); font-size: 12.5px; line-height: 1.8; }
  .notes b { color: var(--ink); }
  footer { padding: 18px 0 36px; border-top: 1px solid var(--line); color: var(--muted); font-size: 12px; }
  @media (max-width: 720px) { .wrap { padding: 0 16px; } .grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<header>
  <div class="wrap">
    <h1>公共页与系统通用资产</h1>
    <p class="lead">hh-iam-react-prototype · 仅含原型自研、可重设计的公共页与系统资产（已剔除 Ant Design 框架自带图标）· 2026-12-28</p>
    <div class="stats">
      <span class="stat"><b>5</b>公共页 / 状态</span>
      <span class="stat"><b>3</b>系统通用资产</span>
      <span class="stat"><b>2</b>待补缺口（品牌位、favicon）</span>
      <span class="stat"><b>4</b>加载态（2 轻提示 + 1 整页 + 1 路由占位）</span>
      <span class="stat"><b>1</b>错误页（6 种文案状态）</span>
    </div>
  </div>
</header>
<main class="wrap">
  <div class="toolbar">
    <button id="themeBtn" type="button">切换深色预览</button>
    <span>页面样式取自 src/styles.css、src/styles/loading.css 与 AppShell / AppSwitchLoading，文案与尺寸 1:1 还原。</span>
  </div>

  <section>
    <h2>一、等待 / Loading 公共页 <small>3 个页面 + 1 个路由占位</small></h2>
    <div class="grid">
      <div class="panel">
        <div class="panel-head"><b>1. 应用切换 · 跳转统一登录</b><span>AppSwitchLoading stage=redirect</span></div>
        <div class="stage h220">
          <div class="app-switch-screen" role="status">
            <div class="app-switch-toast"><span class="app-switch-spinner"></span><span>正在跳转统一登录...</span></div>
          </div>
        </div>
        <div class="spec"><b>全屏</b> <code>position:fixed; inset:0; z-index:3000; background:var(--canvas)</code><br />提示条：<code>min-height:44px; padding:10px 16px; radius:8px; 1px solid var(--line); 白底 + 0 2px 10px rgba(20,28,48,.06)</code><br />Spinner：<code>16×16, border:2px, 轨道 #dbe4ff / 顶边 #245be7, 0.75s linear 无限旋转</code> · 文案 13px / 20px</div>
      </div>
      <div class="panel">
        <div class="panel-head"><b>2. 应用切换 · 处理登录回调</b><span>AppSwitchLoading stage=callback</span></div>
        <div class="stage h220">
          <div class="app-switch-screen" role="status">
            <div class="app-switch-toast"><span class="app-switch-spinner"></span><span>正在处理登录回调...</span></div>
          </div>
        </div>
        <div class="spec">与「跳转统一登录」同一容器和规格，仅替换提示文案。<br />出现时机：OIDC 授权码 + PKCE 回调处理阶段（<code>src/shell/context.tsx</code> 调用 switchApp 过渡态）。</div>
      </div>
      <div class="panel" style="grid-column: 1 / -1">
        <div class="panel-head"><b>3. 应用切换 · 权限校验整页</b><span>AppSwitchLoading stage=permission</span></div>
        <div class="stage h540">
          <div class="app-switch-screen app-switch-permission" role="status">
            <div class="app-switch-brand">
              <img class="app-switch-mark" src="assets/brand/hahasakura-mark.png" alt="HahaSakura" />
              <b>HahaSakura</b><span>统一访问管理</span>
            </div>
            <div class="app-switch-card">
              <span class="app-switch-ring"><span class="app-switch-spinner lg"></span></span>
              <span class="app-switch-step">权限校验中</span>
              <h1>正在确认访问权限</h1>
              <p>正在读取当前账号的平台权限，请稍候。</p>
            </div>
            <div class="app-switch-note">权限由平台管理员统一分配</div>
          </div>
        </div>
        <div class="spec">
          <b>整页居中</b>（列向 flex）：品牌行（标志 <code>26px</code> 宽 + HahaSakura <code>16/600</code> + 竖线分隔的「统一访问管理」<code>12px</code>，下距 <code>22px</code>）<br />
          卡片：<code>width:min(460px,100vw-40px); padding:28px 24px 26px; radius:8px; 1px solid var(--line) + 0 2px 10px rgba(20,28,48,.04)</code><br />
          圆环：<code>56×56</code> 圆形底色 <code>#eaf0ff</code>；大 Spinner：<code>28×28, border:3px, 轨道 #c7d6ff / 顶边 #245be7</code><br />
          文字层级：步骤 <code>12/18 次要色</code> → 标题「正在确认访问权限」<code>20/28 600</code> → 说明 <code>13/20 次要色</code> → 底部注 <code>11/18 弱化色</code>
        </div>
      </div>
      <div class="panel" style="grid-column: 1 / -1">
        <div class="panel-head"><b>4. 路由懒加载占位</b><span>AppShell.tsx Suspense fallback</span></div>
        <div class="stage h240">
          <div class="hh-route-loading" role="status" aria-live="polite">正在加载页面…</div>
        </div>
        <div class="spec"><b>仅文字</b>，无 spinner、无骨架屏：内容区内居中，<code>min-height:240px</code>，<code>13px</code> 弱化色（<code>--muted</code>）。<br />出现时机：切换到尚未加载的页面分包时（React Suspense fallback）。</div>
      </div>
    </div>
  </section>

  <section>
    <h2>二、错误页 <small>403 / 入口不可用（AppShell.tsx Result status=403）</small></h2>
    <div class="panel">
      <div class="panel-head"><b>403 · 当前入口不可用</b><span>点击下方状态切换预览</span></div>
      <div class="stage h430">
        <div class="ant-result">
          <div class="ant-result-icon">${error403Svg}</div>
          <div class="ant-result-title" id="errTitle"></div>
          <div class="ant-result-subtitle" id="errSub"></div>
          <div class="ant-result-extra" id="errExtra"></div>
        </div>
      </div>
      <div class="variants" id="errVariants"></div>
      <div class="spec">
        结构：<code>Result status="403"</code>（图标插画 <code>251×294</code>）→ 标题 <code>24px</code> → 副标题 <code>14px 次要色</code> → 按钮组（主按钮 + 默认按钮）。<br />
        当前插画来自 Ant Design 内置 <code>Result 403</code> 插画（<code>assets/error/403-illustration.svg</code> 仅作对照，属于框架资源）；重设计时连同整页版式一并替换即可。<br />
        触发：路由无权限、访问被停用链接、服务未就绪（详见下表）。文案与按钮由 <code>src/shell/AppShell.tsx</code> 的 <code>Result</code> 分支决定。
      </div>
      <table class="state-table">
        <thead><tr><th>场景</th><th>标题</th><th>副标题</th><th>操作按钮</th></tr></thead>
        <tbody>
          <tr><td>平台维护页无权限</td><td>{页面名}</td><td>此功能由平台管理员维护，切换演示身份后即可查看。</td><td>切换为平台管理员预览（主）+ 返回运行概览</td></tr>
          <tr><td>租户维护页无权限</td><td>{页面名}</td><td>此功能由租户管理员维护，切换演示身份后即可查看。</td><td>切换为租户管理员预览（主）+ 返回运行概览</td></tr>
          <tr><td>版本核验页无权限</td><td>当前入口不可用</td><td>当前身份没有此入口的访问权限，或企业尚未开通。</td><td>切换为版本核验人预览（主）+ 返回运行概览</td></tr>
          <tr><td>其他无权 / 未开通</td><td>当前入口不可用</td><td>当前身份没有此入口的访问权限，或企业尚未开通。</td><td>切换为租户管理员预览（主）+ 返回运行概览</td></tr>
          <tr><td>服务未就绪</td><td>当前入口不可用</td><td>服务未就绪，请返回基础运行页恢复。</td><td>返回运行概览</td></tr>
          <tr><td>链接已停用</td><td>当前入口不可用</td><td>原链接已停用，请重新选择功能。</td><td>返回运行概览</td></tr>
        </tbody>
      </table>
    </div>
  </section>

  <section>
    <h2>三、系统通用资产 <small>非 Ant Design 图标库，原型自研/品牌资源</small></h2>
    <div class="grid">
      <div class="asset">
        <div class="tile white"><img src="assets/brand/hahasakura-mark.png" width="52" height="62" alt="HahaSakura 标志" /></div>
        <div class="info">
          <b>品牌标志 · S 形徽标</b>
          <code>assets/brand/hahasakura-mark.png</code>
          <p>原图仅 <b>26 × 31 px / 672 B</b> 的 PNG；用于应用切换「权限校验」加载页（显示宽 26px）。缺矢量稿与高清图，需要按品牌 VI 重绘，并补浅色 / 深色两版。</p>
        </div>
      </div>
      <div class="asset">
        <div class="tile">${gridSvg.replace('<svg ', '<svg ').replace('width="16" height="16" ', '')}</div>
        <div class="info">
          <b>应用导航九宫格（自绘内联 SVG）</b>
          <code>assets/icons/app-grid-9dots.svg</code>
          <p>顶栏「应用导航」按钮图标，<code>src/shell/AppShell.tsx:260</code> 手写内联。<b>16×16</b> 视口，3×3 个 <b>3.5×3.5</b> 圆角方块（<code>rx=.8</code>），间距 1.5，<code>currentColor</code>。</p>
        </div>
      </div>
      <div class="asset">
        <div class="tile"><span class="pulse-dot"></span></div>
        <div class="info">
          <b>侧栏运行状态点</b>
          <code>.pulse-dot（src/styles.css:333）</code>
          <p>侧栏底部「V3.1 · 本地交互原型」左侧状态点：<b>6×6 圆点</b>，颜色 <code>var(--success)</code>（浅色 <code>#047857</code> / 深色 <code>#34d399</code>），无动效。</p>
        </div>
      </div>
      <div class="asset gap">
        <div class="tile">占位</div>
        <div class="info">
          <b>品牌位 · 待替换（当前借框架图标）</b>
          <code>Frame.tsx:57 / SecurityPages.tsx:18</code>
          <p>顶栏品牌位 <code>.brand-logo</code>（28×28，窄屏 24px）目前直接使用 Ant Design 的 <code>SafetyCertificateOutlined</code> 作默认占位；品牌登录页 <code>.login-brand</code> 使用 <code>SafetyCertificateFilled</code>。建议新设计独立品牌徽标替换这两个占位。</p>
        </div>
      </div>
      <div class="asset gap">
        <div class="tile">缺失</div>
        <div class="info">
          <b>浏览器标签页图标 favicon · 缺失</b>
          <code>config/config.ts:11 → href: 'data:,'</code>
          <p>当前故意设为空：浏览器标签页无图标。建议补齐 16×16 / 32×32 / 48×48 的 ICO/PNG 及 180×180 apple-touch-icon 与 SVG 版。</p>
        </div>
      </div>
    </div>
    <div class="notes">
      <b>不在本次范围（框架自带，无需重设计）：</b>Ant Design 图标库全部图标（<code>@ant-design/icons</code>）、<code>Result / Empty / Alert</code> 内置状态图形与插画、<code>Spin</code> 等组件默认样式。
    </div>
  </section>
</main>
<footer class="wrap">hh-iam-react-prototype · design-assets/common-pages · 生成日期 2026-12-28</footer>
<script>
const ERROR_VARIANTS = ${JSON.stringify(errorVariants)};
function renderError(key) {
  const v = ERROR_VARIANTS.find((x) => x.key === key) || ERROR_VARIANTS[0];
  document.getElementById('errTitle').textContent = v.title;
  document.getElementById('errSub').textContent = v.sub;
  document.getElementById('errExtra').innerHTML = v.actions.map((label, i) => '<span class="ant-btn' + (i === 0 && v.actions.length > 1 ? ' primary' : '') + '">' + label + '</span>').join('');
  document.querySelectorAll('#errVariants button').forEach((b) => b.classList.toggle('active', b.getAttribute('data-key') === v.key));
}
document.getElementById('errVariants').innerHTML = ERROR_VARIANTS.map((v) => '<button type="button" data-key="' + v.key + '">' + v.label + '</button>').join('');
document.getElementById('errVariants').addEventListener('click', (e) => {
  const key = e.target && e.target.getAttribute && e.target.getAttribute('data-key');
  if (key) renderError(key);
});
renderError('no-access');
document.getElementById('themeBtn').addEventListener('click', () => {
  const root = document.documentElement;
  const dark = root.getAttribute('data-theme') === 'dark';
  root.setAttribute('data-theme', dark ? 'light' : 'dark');
  document.getElementById('themeBtn').textContent = dark ? '切换深色预览' : '切换浅色预览';
});
</script>
</body>
</html>
`
fs.writeFileSync(path.join(outRoot, 'preview.html'), html, 'utf8')

console.log('完成：design-assets/common-pages/')
console.log('  公共页状态：5（跳转登录 / 登录回调 / 权限校验 / 路由懒加载 / 403 错误页）')
console.log('  系统资产：品牌标志、九宫格 SVG、状态点；待补：品牌位占位、favicon')