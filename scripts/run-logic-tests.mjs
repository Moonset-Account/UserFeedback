#!/usr/bin/env node
/**
 * scripts/run-logic-tests.mjs
 *
 * 无浏览器、无网络、无依赖的核心规则核验：
 * 直接在 Node 的 vm 沙箱中执行真实的 assets/engine.js 源码（不是复制实现），
 * 运行与 tests/tests.html 中 A 组一致的边界用例 + 2000 组随机交叉验证，
 * 并校验 32 个合成高度不变量。
 *
 * 用法： node scripts/run-logic-tests.mjs
 * 退出码 0 = 全部通过；非 0 = 有失败。
 *
 * 说明：真实 DOM 顶边（±1px）与真实 LayoutCount ≤ 8 由
 * scripts/run-browser-tests.mjs（系统 Chrome + CDP）核验。
 */
import fs from 'node:fs';
import path from 'node:path';
import vm from 'node:vm';
import { fileURLToPath } from 'node:url';

const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');

const source = fs.readFileSync(path.join(ROOT, 'assets', 'engine.js'), 'utf8');
const sandbox = {};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.createContext(sandbox);
vm.runInContext(source, sandbox, { filename: 'assets/engine.js' });
const E = sandbox.PopoverEngine;

let failures = 0;
let count = 0;
function check(name, cond, detail) {
  count++;
  if (cond) {
    console.log('  ✓ ' + name);
  } else {
    failures++;
    console.error('  ✗ ' + name + (detail ? ' — ' + detail : ''));
  }
}
function eq(actual, expected, name) {
  check(name + '（期望 ' + JSON.stringify(expected) + '，实际 ' + JSON.stringify(actual) + '）',
    actual === expected);
}
function approx(actual, expected, eps, name) {
  check(name + '（期望 ' + expected + ' ±' + eps + '，实际 ' + actual + '）',
    Math.abs(actual - expected) <= eps);
}
function referenceTop(o) {
  const gap = o.gap || 0;
  const h = o.popoverHeight;
  const belowTop = o.triggerBottom + gap;
  if (belowTop + h <= o.containerBottom) return { top: belowTop, placement: 'below' };
  const aboveTop = o.triggerTop - gap - h;
  if (aboveTop >= o.containerTop) return { top: aboveTop, placement: 'above' };
  const minTop = o.containerTop;
  const maxTop = Math.max(o.containerTop, o.containerBottom - h);
  return { top: Math.min(Math.max(aboveTop, minTop), maxTop), placement: 'clamped' };
}

console.log('A. computeTop 边界用例（执行真实 assets/engine.js）');
let r = E.computeTop({ triggerTop: 100, triggerBottom: 130, popoverHeight: 100, containerTop: 0, containerBottom: 500 });
eq(r.placement, 'below', 'A1 下方充足分支'); eq(r.top, 130, 'A1 紧贴下沿 top=130');

r = E.computeTop({ triggerTop: 370, triggerBottom: 400, popoverHeight: 100, containerTop: 0, containerBottom: 500 });
eq(r.placement, 'below', 'A2 等号边界仍下方'); eq(r.top, 400, 'A2 top=400');

r = E.computeTop({ triggerTop: 371, triggerBottom: 401, popoverHeight: 100, containerTop: 0, containerBottom: 500 });
eq(r.placement, 'above', 'A3 差 1px 翻转'); eq(r.top, 271, 'A3 top=271');

r = E.computeTop({ triggerTop: 420, triggerBottom: 450, popoverHeight: 420, containerTop: 0, containerBottom: 500 });
eq(r.placement, 'above', 'A4 上方等号边界'); eq(r.top, 0, 'A4 top=0');

r = E.computeTop({ triggerTop: 200, triggerBottom: 230, popoverHeight: 280, containerTop: 0, containerBottom: 500 });
eq(r.placement, 'clamped', 'A5 双侧放不下钳制'); eq(r.top, 0, 'A5 钳到容器顶');

r = E.computeTop({ triggerTop: 200, triggerBottom: 230, popoverHeight: 600, containerTop: 0, containerBottom: 500 });
eq(r.placement, 'clamped', 'A6 超高浮层钳制'); eq(r.top, 0, 'A6 top=0 且有限');
check('A6 top 为有限数', Number.isFinite(r.top));

r = E.computeTop({ triggerTop: 100, triggerBottom: 130, popoverHeight: 100, containerTop: 0, containerBottom: 500, gap: 6 });
eq(r.top, 136, 'A7 gap=6 下方 top=136');

r = E.computeTop({ triggerTop: 426, triggerBottom: 456, popoverHeight: 420, containerTop: 0, containerBottom: 500, gap: 6 });
eq(r.placement, 'above', 'A8 gap=6 翻转边界'); eq(r.top, 0, 'A8 top=0');

r = E.computeTop({ triggerTop: 180, triggerBottom: 210, popoverHeight: 80, containerTop: 120, containerBottom: 620 });
eq(r.top, 210, 'A9 视口绝对坐标不偏移');
r = E.computeTop({ triggerTop: 600, triggerBottom: 630, popoverHeight: 400, containerTop: 120, containerBottom: 620 });
eq(r.placement, 'above', 'A9b 偏移容器翻转'); eq(r.top, 200, 'A9b top=200');

console.log('B. computeLeft 横向钳制');
const lb = { popoverWidth: 224, containerLeft: 100, containerRight: 1060, margin: 8 };
eq(E.computeLeft({ triggerLeft: 300, ...lb }), 300, 'B1 常规左对齐');
eq(E.computeLeft({ triggerLeft: 1000, ...lb }), 828, 'B2 右侧钳制 828');
eq(E.computeLeft({ triggerLeft: 40, ...lb }), 108, 'B3 左侧钳制 108');

console.log('C. 32 个合成高度不变量');
const h = E.POPOVER_HEIGHTS;
eq(h.length, 32, 'C1 数量 32');
eq(new Set(h).size, 32, 'C2 两两不同');
eq(Math.min(...h), 40, 'C3 最小 40');
eq(Math.max(...h), 195, 'C4 最大 195');
eq(E.TRIGGER_COUNT, 32, 'C5 TRIGGER_COUNT=32');
eq(E.SCENARIO.adjust1Height, 520, 'C6 第一次调整 520');
eq(E.SCENARIO.adjust2Height, 200, 'C7 第二次调整 200');

console.log('D. 2000 组确定性随机交叉验证（引擎 vs 测试参考公式）');
let seed = 20261209;
const rnd = () => { seed = (seed * 1664525 + 1013904223) % 4294967296; return seed / 4294967296; };
let fuzzBad = 0;
for (let n = 0; n < 2000; n++) {
  const cTop = Math.round(rnd() * 200);
  const cH = 160 + Math.round(rnd() * 600);
  const cBottom = cTop + cH;
  const tH = 24 + Math.round(rnd() * 20);
  const tTop = cTop + Math.round(rnd() * Math.max(1, cH - tH));
  const tBottom = tTop + tH;
  const hgt = 20 + Math.round(rnd() * 400);
  const input = { triggerTop: tTop, triggerBottom: tBottom, popoverHeight: hgt, containerTop: cTop, containerBottom: cBottom };
  const a = E.computeTop(input);
  const b = referenceTop(input);
  if (a.placement !== b.placement || Math.abs(a.top - b.top) > 1e-9) {
    fuzzBad++;
    if (fuzzBad <= 3) console.error('  ✗ 第 ' + n + ' 组不一致 ' + JSON.stringify(input) +
      ' engine=' + JSON.stringify(a) + ' ref=' + JSON.stringify(b));
  }
}
check('D1 2000 组分支与顶边全部一致', fuzzBad === 0, fuzzBad + ' 组不一致');

console.log('\n========================================');
console.log('逻辑核验: ' + (count - failures) + '/' + count + ' 通过' + (failures ? '，' + failures + ' 项失败' : ''));
if (failures) { process.exit(1); }
console.log('✅ 核心规则逻辑全部通过');
console.log('下一步（真实浏览器 + 布局计数）: node scripts/run-browser-tests.mjs');
