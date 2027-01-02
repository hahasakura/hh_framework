#!/usr/bin/env node
/**
 * TASK-R04 发布包构建脚本：把 foundation/web/platform-sdk 打成独立 ESM 静态包，
 * React/antd/ProComponents 保持 peer 外部引用，确保消费入口只加载一份 React 运行时。
 */
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..', '..', '..');
const sdkDir = path.join(root, 'foundation', 'web', 'platform-sdk');

function arg(name, fallback = '') {
  const index = process.argv.indexOf(name);
  return index >= 0 && process.argv[index + 1] ? process.argv[index + 1] : fallback;
}

const outDir = path.resolve(arg('--out', ''));
if (!process.argv.includes('--out')) {
  throw new Error('用法：node build-sdk.mjs --out <发布包目录>');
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

const distDir = path.join(outDir, 'dist');
fs.mkdirSync(distDir, { recursive: true });
const result = await esbuild.build({
  entryPoints: [path.join(sdkDir, 'index.ts')],
  outdir: distDir,
  entryNames: 'hh-platform-sdk',
  bundle: true,
  format: 'esm',
  platform: 'browser',
  target: ['es2020'],
  jsx: 'automatic',
  define: { 'process.env.NODE_ENV': '"production"' },
  external: [
    'react', 'react/*', 'react-dom', 'react-dom/*',
    'antd', 'antd/*', '@ant-design/pro-components', '@ant-design/pro-components/*',
  ],
  nodePaths,
  loader: { '.png': 'dataurl', '.svg': 'dataurl', '.jpg': 'dataurl' },
  metafile: true,
  logLevel: 'warning',
});

fs.copyFileSync(path.join(sdkDir, 'package.json'), path.join(outDir, 'package.json'));
fs.copyFileSync(path.join(sdkDir, 'README.md'), path.join(outDir, 'README.md'));
const files = {};
for (const name of ['hh-platform-sdk.js', 'hh-platform-sdk.css']) {
  const filePath = path.join(distDir, name);
  if (!fs.existsSync(filePath)) throw new Error(`发布包缺少产物：${name}`);
  const data = fs.readFileSync(filePath);
  files[`dist/${name}`] = { bytes: data.byteLength, sha256: crypto.createHash('sha256').update(data).digest('hex') };
}
fs.writeFileSync(
  path.join(outDir, 'release-manifest.json'),
  JSON.stringify({ name: '@hh/web-platform-sdk', version: '0.1.0', entry: 'foundation/web/platform-sdk/index.ts', files, inputs: Object.keys(result.metafile.inputs).sort() }, null, 2) + '\n',
  'utf8',
);
process.stdout.write(`SDK built: ${outDir}\n`);
