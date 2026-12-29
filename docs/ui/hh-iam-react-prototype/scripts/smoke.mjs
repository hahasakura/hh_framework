// 无额外依赖的冒烟测试：先执行 pnpm run build，然后用本机 Chrome/Edge 无头打开 dist 下每个站点入口，
// 断言 React 已挂载、工作台外壳与页面内容已渲染、懒加载回退文案已消失。
// 用法：pnpm run test:smoke
import { execFileSync } from 'node:child_process'
import { existsSync, mkdtempSync, rmSync } from 'node:fs'
import os from 'node:os'
import path from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const dist = path.join(root, 'dist')

function findBrowser() {
  const env = process.env
  const list =
    process.platform === 'win32'
      ? [
          env.CHROME_PATH,
          'C:/Program Files/Google/Chrome/Application/chrome.exe',
          'C:/Program Files (x86)/Google/Chrome/Application/chrome.exe',
          'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe',
          'C:/Program Files/Microsoft/Edge/Application/msedge.exe',
        ]
      : process.platform === 'darwin'
        ? [
            env.CHROME_PATH,
            '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
            '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
          ]
        : [env.CHROME_PATH, '/usr/bin/google-chrome', '/usr/bin/chromium', '/usr/bin/chromium-browser']
  const found = list.find((p) => p && existsSync(p))
  if (!found) throw new Error('未找到 Chrome/Edge，可通过环境变量 CHROME_PATH 指定')
  return found
}

const sites = ['index', 'iam', 'approval', 'gateway', 'messages', 'openplatform', 'tasks']
const browser = findBrowser()
const profile = mkdtempSync(path.join(os.tmpdir(), 'hh-smoke-'))
let failed = 0

try {
  for (const site of sites) {
    const html = path.join(dist, `${site}.html`)
    if (!existsSync(html)) {
      console.error(`✗ ${site}: 缺少 dist/${site}.html，请先执行 pnpm run build`)
      failed++
      continue
    }
    let dom = ''
    try {
      dom = execFileSync(
        browser,
        [
          '--headless=new',
          '--disable-gpu',
          '--no-first-run',
          '--hide-scrollbars',
          '--window-size=1440,900',
          '--virtual-time-budget=8000',
          `--user-data-dir=${profile}`,
          '--dump-dom',
          pathToFileURL(html).href,
        ],
        { encoding: 'utf8', maxBuffer: 32 * 1024 * 1024, timeout: 60000, stdio: ['ignore', 'pipe', 'ignore'] },
      )
    } catch (err) {
      console.error(`✗ ${site}: 浏览器执行失败 ${err.message}`)
      failed++
      continue
    }
    const problems = []
    if (!/<div id="root">[\s\S]*class="[^"]*hh-/.test(dom)) problems.push('React 内容未挂载')
    if (!dom.includes('ant-layout')) problems.push('工作台外壳未渲染')
    if (dom.includes('正在加载页面…')) problems.push('路由懒加载未完成')
    if (dom.includes('当前入口不可用') && site !== 'index') problems.push('渲染出 403 入口不可用')
    if (problems.length) {
      console.error(`✗ ${site}: ${problems.join('；')}`)
      failed++
    } else {
      console.log(`✓ ${site}: 渲染正常（DOM ${(dom.length / 1024).toFixed(0)} KB）`)
    }
  }
} finally {
  rmSync(profile, { recursive: true, force: true })
}

if (failed) {
  console.error(`\n${failed}/${sites.length} 个站点冒烟失败`)
  process.exit(1)
}
console.log(`\n全部 ${sites.length} 个站点冒烟通过`)