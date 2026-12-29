// 路由一致性校验：
// 1) views.ts 里每个动态 import 指向的文件存在；
// 2) 注册的路由（views / siteViews / menuLinks）都能在 sites.json 菜单或 navigation.tsx 的 pages 里找到；
// 3) 每个站点的 start 路径都有对应的渲染入口。
// 用法：node scripts/verify-routes.mjs（build 前自动执行）
import { existsSync, readFileSync } from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const read = (p) => readFileSync(path.join(root, p), 'utf8')
const issues = []
const fail = (msg) => issues.push(msg)

// ---------- 1. views.ts 动态 import 目标存在 ----------
const viewsSrc = read('src/shell/views.ts')
const importRe = /import\('(\.[^']+)'\)/g
let m
let importCount = 0
while ((m = importRe.exec(viewsSrc))) {
  importCount++
  const target = path.resolve(root, 'src/shell', m[1])
  const candidates = [
    target,
    target + '.ts',
    target + '.tsx',
    path.join(target, 'index.ts'),
    path.join(target, 'index.tsx'),
  ]
  if (!candidates.some((c) => existsSync(c))) fail(`views.ts 引用了不存在的模块：${m[1]}`)
}

// ---------- 2. 解析已注册路由 ----------
function keysOfBlock(src, startMarker) {
  const start = src.indexOf(startMarker)
  if (start < 0) return []
  let depth = 0
  let started = false
  let end = src.length
  for (let i = start; i < src.length; i++) {
    const ch = src[i]
    if (ch === '{') {
      depth++
      started = true
    } else if (ch === '}') {
      depth--
      if (started && depth === 0) {
        end = i
        break
      }
    }
  }
  const block = src.slice(start, end)
  return [...block.matchAll(/^\s*'([^']+)'\s*:\s*view\(/gm)].map((x) => x[1])
}
const viewKeys = keysOfBlock(viewsSrc, 'export const views')
const siteViewKeys = keysOfBlock(viewsSrc, 'export const siteViews')
if (!viewKeys.length) fail('views.ts 中没有解析到任何 views 路由')
if (!siteViewKeys.length) fail('views.ts 中没有解析到任何 siteViews 路由')
const registered = new Set([...viewKeys, ...siteViewKeys])

// ---------- 3. 收集合法路径来源：sites.json 菜单 + navigation pages + menuLinks + aliases ----------
const sites = JSON.parse(read('src/config/sites.json'))
const menuKeys = []
const walk = (items) => {
  for (const item of items || []) {
    if (item.children?.length) walk(item.children)
    else if (item.key) menuKeys.push(item.key)
  }
}
for (const site of Object.values(sites)) walk(site.groups)
const knownPaths = new Set(menuKeys.map((k) => '/' + k))

const navSrc = read('src/config/navigation.tsx')
for (const x of navSrc.matchAll(/^\s*\['(\/[^']*)',/gm)) knownPaths.add(x[1])
const menuLinks = {}
{
  const block = navSrc.match(/export const menuLinks[^=]*=\s*\{([\s\S]*?)\}/)
  if (block) {
    for (const x of block[1].matchAll(/'([^']+)'\s*:\s*'([^']+)'/g)) menuLinks[x[1]] = x[2]
  }
}
for (const x of navSrc.matchAll(/'@[^']+'\s*:\s*'([^']+)'/g)) knownPaths.add(x[1])

for (const key of registered) {
  if (!knownPaths.has(key)) fail(`路由 ${key} 在 sites.json 菜单和 navigation pages 中都不存在（疑似死链或拼写错误）`)
}
for (const [from, to] of Object.entries(menuLinks)) {
  if (!knownPaths.has(from)) fail(`menuLinks 的源路径 ${from} 不存在`)
  if (!knownPaths.has(to)) fail(`menuLinks 指向的路径 ${to} 不存在`)
}
for (const key of knownPaths) {
  if (!registered.has(key) && key !== '/' && !key.startsWith('/open/')) {
    // 其余路径由 IamPage（缺省目录配置）或 SitePage 兜底，不视为错误；仅记录数量便于排查
  }
}

// ---------- 4. 每个站点的 start 可达 ----------
const sitePageSrc = read('src/pages/SitePage.tsx')
const specKeys = new Set([...sitePageSrc.matchAll(/^\s{2}(\w+):\s*\{$/gm)].map((x) => x[1]))
for (const x of sitePageSrc.matchAll(/key === '(\w+)'/g)) specKeys.add(x[1])
for (const [id, site] of Object.entries(sites)) {
  const start = site.start
  if (registered.has(start)) continue
  if (start.startsWith('/open/')) continue
  if (id === 'iam') continue // IamPage 按 path 分支渲染，未知路径回退到目录配置
  const tail = start.split('/').pop()
  if (specKeys.has(tail)) continue // SitePage 的目录配置（如 /gateway/instances）
  fail(`站点 ${id} 的 start 路径 ${start} 没有对应的渲染入口`)
}

// ---------- 结果 ----------
if (issues.length) {
  console.error(`✗ 路由校验失败（${issues.length} 项）：`)
  for (const i of issues) console.error('  - ' + i)
  process.exit(1)
}
console.log(
  `✓ 路由校验通过：${registered.size} 个懒加载路由，${importCount} 个动态 import，${knownPaths.size} 个菜单路径，${Object.keys(sites).length} 个站点 start 均可达`,
)