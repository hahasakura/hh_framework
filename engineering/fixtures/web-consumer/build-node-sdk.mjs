#!/usr/bin/env node
/** TASK-R04 将 Web SDK 核心打包为 Node 可执行 ESM，仅用于本地真实 BFF 契约检查。 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..', '..', '..');
const outFile = process.argv[2];
if (!outFile) throw new Error('用法：node build-node-sdk.mjs <输出mjs>');

function findEsbuild() {
  const pnpmDir = path.join(root, 'node_modules', '.pnpm');
  const dirs = fs.readdirSync(pnpmDir).filter((name) => name.startsWith('esbuild@')).sort();
  for (const dir of dirs) {
    const candidate = path.join(pnpmDir, dir, 'node_modules', 'esbuild', 'lib', 'main.js');
    if (fs.existsSync(candidate)) return candidate;
  }
  throw new Error('未找到 esbuild');
}
const mod = await import(pathToFileURL(findEsbuild()).href);
const esbuild = mod.default || mod;
fs.mkdirSync(path.dirname(path.resolve(outFile)), { recursive: true });
await esbuild.build({
  entryPoints: [path.join(root, 'foundation', 'web', 'platform-sdk', 'core.ts')],
  outfile: path.resolve(outFile),
  bundle: true,
  format: 'esm',
  platform: 'node',
  target: ['node22'],
  logLevel: 'warning',
});
process.stdout.write(`node sdk built: ${outFile}\n`);
