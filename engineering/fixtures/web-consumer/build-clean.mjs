#!/usr/bin/env node
/**
 * TASK-R04 干净消费应用构建脚本：只允许解析发布包与公共 peer 依赖，禁止引用平台后台内部文件。
 */
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..', '..', '..');

function arg(name, fallback = '') {
  const index = process.argv.indexOf(name);
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
}

const packageDir = path.resolve(arg('--package', ''));
const entry = path.resolve(arg('--entry', ''));
const outDir = path.resolve(arg('--out', ''));
if (!arg('--package') || !arg('--entry') || !arg('--out')) {
  throw new Error('用法：node build-clean.mjs --package <发布包目录> --entry <入口tsx> --out <输出目录>');
}

function findEsbuild() {
  const pnpmDir = path.join(root, 'node_modules', '.pnpm');
  if (!fs.existsSync(pnpmDir)) throw new Error('缺少 node_modules/.pnpm，请先安装前端依赖');
  const dirs = fs.readdirSync(pnpmDir).filter((name) => name.startsWith('esbuild@')).sort();
  for (const dir of dirs) {
    const candidate = path.join(pnpmDir, dir, 'node_modules', 'esbuild', 'lib', 'main.js');
    if (fs.existsSync(candidate)) return candidate;
  }
  throw new Error('未找到 esbuild');
}

const esbuildModule = await import(pathToFileURL(findEsbuild()).href);
const esbuild = esbuildModule.default || esbuildModule;
const nodePaths = [
  path.join(root, 'applications', 'sandbox-web', 'node_modules'),
  path.join(root, 'foundation', 'web', 'core', 'node_modules'),
].filter((item) => fs.existsSync(item));
const sdkEntry = path.join(packageDir, 'dist', 'hh-platform-sdk.js');
if (!fs.existsSync(sdkEntry)) throw new Error('发布包缺少 dist/hh-platform-sdk.js');

const assetsDir = path.join(outDir, 'assets');
fs.mkdirSync(assetsDir, { recursive: true });
const result = await esbuild.build({
  entryPoints: [entry],
  outdir: assetsDir,
  entryNames: 'app',
  bundle: true,
  format: 'iife',
  platform: 'browser',
  target: ['es2020'],
  jsx: 'automatic',
  define: { 'process.env.NODE_ENV': '"production"' },
  alias: { '@hh/web-platform-sdk': sdkEntry },
  nodePaths,
  loader: { '.png': 'dataurl', '.svg': 'dataurl', '.jpg': 'dataurl' },
  metafile: true,
  logLevel: 'warning',
});
fs.copyFileSync(path.join(packageDir, 'dist', 'hh-platform-sdk.css'), path.join(assetsDir, 'hh-platform-sdk.css'));
fs.writeFileSync(
  path.join(outDir, 'index.html'),
  `<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>接入方 A 与 B</title>
  <link rel="stylesheet" href="/assets/hh-platform-sdk.css" />
</head>
<body>
  <div id="root"></div>
  <script src="/assets/app.js"></script>
</body>
</html>
`,
  'utf8',
);
const appData = fs.readFileSync(path.join(assetsDir, 'app.js'));
const meta = {
  packageDir,
  entry,
  outDir,
  appSha256: crypto.createHash('sha256').update(appData).digest('hex'),
  appBytes: appData.byteLength,
  inputs: Object.keys(result.metafile.inputs).sort(),
  outputs: Object.fromEntries(Object.entries(result.metafile.outputs).map(([key, value]) => [key, { bytes: value.bytes, inputs: Object.keys(value.inputs || {}).sort() }])),
};
fs.writeFileSync(path.join(outDir, 'build-meta.json'), JSON.stringify(meta, null, 2) + '\n', 'utf8');
process.stdout.write(`Consumer built: ${outDir}\n`);
