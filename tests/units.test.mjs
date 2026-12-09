// 共享单位运行时的真实单元与边界测试（node --test，零依赖）。
// 运行：npm run test:unit  或  node --test tests/
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import {
  createUnitContext,
  listContexts,
  runtimeStats,
  RUNTIME_VERSION,
  RUNTIME_BUDGET_BYTES,
} from '../shared/units.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const runtimePath = join(root, 'shared', 'units.js');

test('验收硬约束：shared/units.js 响应正文 <= 1536 字节', () => {
  const bytes = Buffer.byteLength(readFileSync(runtimePath));
  assert.equal(RUNTIME_BUDGET_BYTES, 1536);
  assert.ok(bytes <= 1536, `运行时正文 ${bytes}B 超过预算 1536B`);
  console.log(`[budget] shared/units.js 实际 ${bytes} 字节 / 预算 ${RUNTIME_BUDGET_BYTES} 字节（余量 ${RUNTIME_BUDGET_BYTES - bytes}）`);
});

test('运行时版本号与导出面稳定（无全局当前单位 setter）', async () => {
  assert.equal(RUNTIME_VERSION, '1.0.0');
  const mod = await import('../shared/units.js');
  const exported = Object.keys(mod).sort();
  assert.deepEqual(exported, [
    'RUNTIME_BUDGET_BYTES',
    'RUNTIME_VERSION',
    'createUnitContext',
    'listContexts',
    'runtimeStats',
  ]);
  // 关键设计：不导出 setCurrentUnit / currentUnit 之类的全局可变状态。
  assert.equal('setCurrentUnit' in mod, false);
  assert.equal('currentUnit' in mod, false);
});

test('同一物理基准 0.0254m：公制 25.400 mm，英制 1.0000 in', () => {
  const jia = createUnitContext({ id: 'unit-jia', system: 'metric', unit: 'mm', version: '1.4.2' });
  const yi = createUnitContext({ id: 'unit-yi', system: 'imperial', unit: 'in', version: '2.0.7' });
  const jiaReading = jia.read(0.0254);
  const yiReading = yi.read(0.0254);
  assert.equal(jiaReading.text, '25.400 mm');
  assert.equal(yiReading.text, '1.0000 in');
  assert.ok(Math.abs(jia.convert(1, 'in', 'mm') - 25.4) < 1e-12);
  assert.ok(Math.abs(yi.convert(25.4, 'mm', 'in') - 1) < 1e-12);
  assert.equal(jia.convert(1, 'm', 'cm'), 100);
  assert.ok(Math.abs(yi.convert(1, 'ft', 'in') - 12) < 1e-12);
});

test('上下文隔离：先建甲、后建乙，各自格式与单位互不影响（顺序无关）', () => {
  const first = createUnitContext({ id: 'order-first', system: 'imperial', unit: 'in', version: '9.9.9' });
  const second = createUnitContext({ id: 'order-second', system: 'metric', unit: 'mm', version: '0.0.1' });
  assert.equal(first.format(1), '1.0000 in');
  assert.equal(second.format(25.4), '25.400 mm');
  // 再次读取先到者，值仍是英制 —— 模拟“第二个组件加入不能换掉先前单位”。
  assert.equal(first.read(0.0254).text, '1.0000 in');
  assert.equal(second.read(0.0254).text, '25.400 mm');
  // 上下文被冻结，外部无法篡改其绑定单位。
  assert.throws(() => { first.unit = 'mm'; }, TypeError);
  assert.equal(first.unit, 'in');
});

test('边界值：零值、默认基准、大量级与未知单位', () => {
  const ctx = createUnitContext({ id: 'edge', system: 'metric', unit: 'm' });
  assert.equal(ctx.format(0, 'm', 2), '0.00 m');
  assert.equal(ctx.read(0).text, '0.0000 m');
  // read() 不传参时使用合成校准基准 0.0254 m；m 单位默认保留 4 位小数。
  assert.equal(ctx.read().text, '0.0254 m');
  assert.equal(ctx.convert(1e9, 'm', 'mm'), 1e12);
  assert.throws(() => ctx.convert(1, 'parsec', 'm'), /unknown unit: parsec/);
  assert.throws(() => ctx.toMeters(1, 'bogus'), /unknown unit: bogus/);
  // format 只做展示格式化，未知单位不经过换算因子；换算入口必须拒绝未知单位。
  assert.equal(ctx.format(1, 'mm', 0), '1 mm');
});

test('注册表记录所有进入的组件上下文与版本', () => {
  createUnitContext({ id: 'reg-a', system: 'metric', unit: 'mm', version: '1.4.2' });
  createUnitContext({ id: 'reg-b', system: 'imperial', unit: 'in', version: '2.0.7' });
  const stats = runtimeStats();
  assert.equal(stats.runtimeVersion, '1.0.0');
  assert.equal(stats.budgetBytes, 1536);
  assert.ok(stats.ids.includes('reg-a') && stats.ids.includes('reg-b'));
  const ids = listContexts().map((c) => c.id);
  assert.ok(ids.includes('reg-a') && ids.includes('reg-b'));
  const regA = listContexts().find((c) => c.id === 'reg-a');
  assert.equal(regA.version, '1.4.2');
  assert.equal(regA.system, 'metric');
});
