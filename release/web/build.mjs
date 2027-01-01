#!/usr/bin/env node
/**
 * TASK-V05 独立只读页构建脚本：不依赖平台管理端源码或 Umi 构建，
 * 使用工作区已安装的 esbuild 将 React 19 + Ant Design Pro 页面打包为静态资源。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..', '..');
const outdir = path.resolve(process.argv[2] || path.join(here, 'dist'));

function findEsbuild() {
  const pnpmDir = path.join(root, 'node_modules', '.pnpm');
  if (!fs.existsSync(pnpmDir)) throw new Error('缺少 node_modules/.pnpm，请先在仓库根目录安装前端依赖');
  const dirs = fs.readdirSync(pnpmDir).filter((name) => name.startsWith('esbuild@')).sort();
  for (const dir of dirs) {
    const candidate = path.join(pnpmDir, dir, 'node_modules', 'esbuild', 'lib', 'main.js');
    if (fs.existsSync(candidate)) return candidate;
  }
  throw new Error('未找到 esbuild，无法构建 V05 只读页');
}

const esbuildModule = await import(pathToFileURL(findEsbuild()).href);
const esbuild = esbuildModule.default || esbuildModule;
const nodePaths = [
  path.join(root, 'applications', 'sandbox-web', 'node_modules'),
  path.join(root, 'foundation', 'web', 'core', 'node_modules'),
].filter((item) => fs.existsSync(item));

fs.mkdirSync(outdir, { recursive: true });
await esbuild.build({
  entryPoints: [path.join(here, 'app.tsx')],
  outdir,
  entryNames: 'app',
  bundle: true,
  format: 'iife',
  platform: 'browser',
  target: ['es2020'],
  jsx: 'automatic',
  define: { 'process.env.NODE_ENV': '"production"' },
  nodePaths,
  loader: { '.png': 'dataurl', '.svg': 'dataurl', '.jpg': 'dataurl' },
  logLevel: 'warning',
});

const cssPath = path.join(outdir, 'app.css');
const cssLink = fs.existsSync(cssPath) ? '<link rel="stylesheet" href="/assets/app.css" />' : '';
const html = `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>HH Framework · 版本中心（只读）</title>
  ${cssLink}
</head>
<body>
  <div id="root"></div>
  <script src="/assets/app.js"></script>
</body>
</html>
`;
fs.writeFileSync(path.join(outdir, 'index.html'), html, 'utf8');
process.stdout.write(`V05 web built: ${outdir}\n`);
