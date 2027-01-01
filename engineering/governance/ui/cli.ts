/**
 * U09 UI 约束 CLI：按目录白名单扫描仓库并可选校验变更集基准。
 * 用法：node engineering/governance/ui/cli.ts [--root <repo>] [--changes <changes.json>]
 */
import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { evaluateRepository, type ChangeEntry } from './rules.ts';

function argValue(args: string[], flag: string, fallback: string | null): string | null {
  const index = args.indexOf(flag);
  if (index < 0) return fallback;
  const value = args[index + 1];
  return value && !value.startsWith('--') ? value : fallback;
}

function loadChanges(path: string | null): ChangeEntry[] {
  if (!path) return [];
  const abs = resolve(path);
  if (!existsSync(abs)) throw new Error(`changes 文件不存在: ${abs}`);
  const parsed = JSON.parse(readFileSync(abs, 'utf8')) as unknown;
  if (Array.isArray(parsed)) return parsed as ChangeEntry[];
  if (parsed && typeof parsed === 'object' && Array.isArray((parsed as { changes?: unknown }).changes)) {
    return (parsed as { changes: ChangeEntry[] }).changes;
  }
  throw new Error('changes 文件必须是数组或 {"changes": []}');
}

const args = process.argv.slice(2);
const root = resolve(argValue(args, '--root', process.cwd()) || process.cwd());
const changesFile = argValue(args, '--changes', null);
try {
  const changes = loadChanges(changesFile);
  const result = evaluateRepository(root, { changes });
  const report = {
    task: 'U09',
    ok: result.ok,
    scannedFiles: result.scannedFiles.length,
    violationCount: result.violations.length,
    violations: result.violations,
  };
  process.stdout.write(JSON.stringify(report, null, 2));
  process.exitCode = result.ok ? 0 : 1;
} catch (error) {
  process.stdout.write(JSON.stringify({
    task: 'U09',
    ok: false,
    error: error instanceof Error ? error.message : String(error),
    violations: [],
  }, null, 2));
  process.exitCode = 2;
}
