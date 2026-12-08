#!/usr/bin/env node
/**
 * 由题面缺陷样例 release-bad 派生整改样例 release-clean：
 * 递归复制全部可达资源，并移除四个“本应缺席”的越界资源：
 *   - alpha/assets/shared/widget.js.map（同名内部定位包）
 *   - alpha/assets/lab/widget-experiment.js（未启用试验件）
 *   - beta/assets/shared/widget.js.map
 *   - beta/assets/lab/widget-experiment.js
 * 用法：node scripts/sync-clean.mjs
 * 仅操作工作区内 samples/ 目录，不访问网络。
 */
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const scriptDir = path.dirname(fileURLToPath(import.meta.url));
const samplesDir = path.resolve(scriptDir, '..', 'samples');
const src = path.join(samplesDir, 'release-bad');
const dst = path.join(samplesDir, 'release-clean');

const REMOVE = new Set([
  path.join('alpha', 'assets', 'shared', 'widget.js.map'),
  path.join('alpha', 'assets', 'lab', 'widget-experiment.js'),
  path.join('beta', 'assets', 'shared', 'widget.js.map'),
  path.join('beta', 'assets', 'lab', 'widget-experiment.js'),
]);

function rmrf(p) {
  if (fs.existsSync(p)) fs.rmSync(p, { recursive: true, force: true });
}

function copyDir(from, to, relPrefix) {
  fs.mkdirSync(to, { recursive: true });
  for (const name of fs.readdirSync(from)) {
    const rel = relPrefix ? path.join(relPrefix, name) : name;
    if (REMOVE.has(rel)) {
      console.log('移除越界资源：', path.relative(samplesDir, path.join(dst, rel)));
      continue;
    }
    const s = path.join(from, name);
    const t = path.join(to, name);
    const st = fs.statSync(s);
    if (st.isDirectory()) copyDir(s, t, rel);
    else fs.copyFileSync(s, t);
  }
}

rmrf(dst);
copyDir(src, dst, '');
console.log('已生成整改目录：', path.relative(process.cwd(), dst));
