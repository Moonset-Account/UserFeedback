import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createMemoizedLoader } from '../../src/scale-loader.js';
import { getScaleInfo, listScaleCatalog, SCALE_MODULE_VERSION } from '../../src/scale-panel.js';
import { SESSIONS } from '../../src/session-model.js';

test('刻度目录：每个有效场次都有唯一且格式稳定的刻度标识', () => {
  const catalog = listScaleCatalog();
  const ids = catalog.map((item) => item.scaleId);
  assert.equal(new Set(ids).size, ids.length, '刻度标识不得重复');
  assert.equal(catalog.length, SESSIONS.length, '刻度目录应覆盖全部场次');

  for (const session of SESSIONS) {
    const info = getScaleInfo(session.id);
    assert.ok(info, `场次 ${session.id} 缺少刻度信息`);
    assert.match(info.scaleId, /^SCALE-\d{4}-[A-Z]\d{2}-[0-9A-F]{4}$/,
      `刻度标识格式异常: ${info.scaleId}`);
    assert.ok(Array.isArray(info.ticks) && info.ticks.length >= 2, `${session.id} 刻度点不足`);
  }

  // 归一化查找。
  assert.equal(getScaleInfo('s-2026-02').scaleId, 'SCALE-2026-B02-2B91');
  assert.equal(getScaleInfo('  S-2026-03 ').scaleId, 'SCALE-2026-C03-C5D8');

  // 边界：未知/空场次返回 null，而不是返回其它场次的标识。
  assert.equal(getScaleInfo('S-2026-9999'), null);
  assert.equal(getScaleInfo(''), null);
  assert.equal(getScaleInfo(null), null);
  assert.equal(getScaleInfo(undefined), null);
});

test('刻度标识与发行标签按场次一一对应（防串场）', () => {
  const expected = {
    'S-2026-01': 'SCALE-2026-A01-7F3A',
    'S-2026-02': 'SCALE-2026-B02-2B91',
    'S-2026-03': 'SCALE-2026-C03-C5D8',
  };
  for (const [sessionId, scaleId] of Object.entries(expected)) {
    assert.equal(getScaleInfo(sessionId).scaleId, scaleId);
    const session = SESSIONS.find((s) => s.id === sessionId);
    assert.ok(session.releaseLabel.includes(session.releaseCode));
  }
  assert.equal(typeof SCALE_MODULE_VERSION, 'string');
});

test('记忆化加载器：并发与重复调用只触发一次 import', async () => {
  let calls = 0;
  const fakeModule = { name: 'fake-scale-panel' };
  const loader = createMemoizedLoader(async () => {
    calls += 1;
    await new Promise((resolve) => setTimeout(resolve, 20));
    return fakeModule;
  }, './scale-panel.js');

  const [a, b, c] = await Promise.all([loader.load(), loader.load(), loader.load()]);
  assert.equal(calls, 1, '并发打开面板只能触发一次模块加载');
  assert.equal(a, fakeModule);
  assert.equal(b, fakeModule);
  assert.equal(c, fakeModule);

  const again = await loader.load();
  assert.equal(again, fakeModule);
  assert.equal(calls, 1, '加载完成后再次打开必须复用模块，不再 import');
  assert.equal(loader.loadedModule, fakeModule);
});

test('记忆化加载器：加载失败后清除进行中状态，允许重试（成功后仍只一次）', async () => {
  let calls = 0;
  const loader = createMemoizedLoader(async () => {
    calls += 1;
    if (calls === 1) throw new Error('network timeout (synthetic)');
    return { ok: true };
  });

  await assert.rejects(() => loader.load(), /network timeout/);
  assert.equal(calls, 1);

  // 失败后重试：重新发起一次加载。
  const mod = await loader.load();
  assert.deepEqual(mod, { ok: true });
  assert.equal(calls, 2);

  // 成功后的后续调用复用。
  await loader.load();
  assert.equal(calls, 2);
});

test('加载器规格符固定指向可选刻度脚本，且不包含首页其它资源', async () => {
  const loader = createMemoizedLoader(async (specifier) => {
    assert.equal(specifier, './scale-panel.js');
    return {};
  });
  await loader.load();
});
