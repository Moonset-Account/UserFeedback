/* 应用行为测试: 在 DOM 桩 + vm 沙箱中运行真实的视图脚本。
 * 覆盖题面全部可观察结果: 独立展示、按需加载、历史恢复、迟到视图判废、总量上限。 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { boot } from './harness.mjs';

const KIB = 1024;

test('冷开普通回执: 只加载 4 KiB 普通视图, 不请求核对视图, 回执可读', async () => {
  const app = await boot();
  await app.tick();
  assert.deepEqual(app.scriptRequests, [], '普通回执不得请求核对视图脚本');
  assert.deepEqual(app.fetch.requests, ['data/R7-jia.json']);
  assert.equal(await app.scriptBytes(), 4 * KIB, '冷首屏视图脚本正文至多 4 KiB');

  app.fetch.resolve('data/R7-jia.json');
  await app.tick();
  assert.equal(app.el('num').textContent, 'R7');
  assert.equal(app.el('ver').textContent, '甲');
  assert.equal(app.el('signer').textContent, '沈观澜');
});

test('核对视图资源一直不响应时, 普通回执仍可读', async () => {
  const app = await boot({ scripts: { 'assets/check-view.js': 'hang' } });
  app.el('open-check').click();          // 用户点了核对页, 但资源永远不到
  await app.tick();
  app.fetch.resolve('data/R7-jia.json');
  await app.tick();
  assert.equal(app.el('signer').textContent, '沈观澜', '回执必须可读');
  assert.equal(app.el('num').textContent, 'R7');
});

test('同一会话多次打开核对页: 18 KiB 脚本只取一次, 总量不超过 22 KiB', async () => {
  const app = await boot();
  await app.tick();

  app.el('open-check').click();          // R7 核对页
  await app.tick();
  app.el('close-check').click();
  await app.tick();

  // 换一笔回执再开核对页
  for (const b of app.win.document.querySelectorAll('[data-open]')) {
    if (b.dataset.open === 'R2') b.click();
  }
  await app.tick();
  app.el('open-check').click();
  await app.tick();

  const loads = app.scriptRequests.filter((s) => s === 'assets/check-view.js');
  assert.equal(loads.length, 1, '核对视图脚本每会话至多加载一次');
  assert.equal(await app.scriptBytes(), 4 * KIB + 18 * KIB,
    '总视图脚本正文 4 KiB + 18 KiB = 22 KiB');
  assert.ok(await app.scriptBytes() <= 22 * KIB);
});

test('慢网: 离开核对页后, 迟到的视图脚本不得覆盖后退恢复的签收人和编号', async () => {
  const app = await boot({ scripts: { 'assets/check-view.js': 'manual' } });
  await app.tick();
  app.fetch.resolve('data/R7-jia.json');
  await app.tick();
  assert.equal(app.el('signer').textContent, '沈观澜');

  app.el('open-check').click();          // 核对视图脚本在慢网上迟迟不到
  await app.tick();
  assert.deepEqual(app.scriptRequests, ['assets/check-view.js']);

  app.win.history.back();                // 用户等不及, 后退回普通回执
  await app.tick();
  assert.equal(app.el('num').textContent, 'R7');
  assert.equal(app.el('signer').textContent, '沈观澜');

  app.releaseScript('assets/check-view.js'); // 迟到的视图此刻才到达
  await app.tick();
  assert.equal(app.el('num').textContent, 'R7', '编号不得被迟到视图盖掉');
  assert.equal(app.el('signer').textContent, '沈观澜', '签收人不得被迟到视图盖掉');
  assert.equal(app.el('check-host').hidden, true, '核对面板不得弹出');
});

test('慢网: 离开核对页后, 迟到的列数据不得写回当前页', async () => {
  const app = await boot();
  await app.tick();
  app.fetch.resolve('data/R7-jia.json');
  await app.tick();

  app.el('open-check').click();          // 核对页: 左甲右乙, 乙的数据很慢
  await app.tick();
  app.el('switch-ver').click();          // 同号 R7 切到乙版(第二条历史记录)
  await app.tick();
  app.win.history.back();                // 退回甲版核对
  await app.tick();
  app.win.history.back();                // 退回普通回执
  await app.tick();
  assert.equal(app.el('check-host').hidden, true);

  app.fetch.resolve('data/R7-yi.json');  // 迟到的乙版数据此刻才返回
  await app.tick();
  assert.equal(app.el('signer').textContent, '沈观澜', '普通回执不得被迟到数据改写');
  const cols = app.win.document.querySelectorAll('.col-signer');
  for (const c of cols) {
    assert.notEqual(c.textContent, '陆既明', '已离开的核对列不得被迟到数据填充');
  }
});

test('历史: 每条记录恢复该笔的编号与双栏选择; 同号不同版别仍是两条记录', async () => {
  const app = await boot();
  await app.tick();
  app.fetch.resolveAll();
  await app.tick();

  app.el('open-check').click();          // 记录2: R7 甲 核对 [甲|乙]
  await app.tick();
  app.el('switch-ver').click();          // 记录3: R7 乙 核对 [甲|乙] —— 同号不同版别
  await app.tick();
  assert.equal(app.win.history.length, 3, '同号不同版别必须各占一条记录');
  assert.equal(app.win.history.entries[1].state.num, 'R7');
  assert.equal(app.win.history.entries[2].state.num, 'R7');
  assert.notEqual(app.win.history.entries[1].state.ver,
    app.win.history.entries[2].state.ver);

  // 改右栏版别: 双栏选择进入历史
  const sel1 = app.el('col-select-1');
  sel1.value = 'jia';
  sel1.dispatch('change');               // 记录4: 双栏选择 [甲|甲]
  await app.tick();
  assert.equal(app.win.history.length, 4);

  app.win.history.back();                // 恢复记录3: 双栏选择 [甲|乙]
  await app.tick();
  assert.equal(app.el('col-select-0').value, 'jia');
  assert.equal(app.el('col-select-1').value, 'yi', '双栏选择必须随记录恢复');
  assert.equal(app.el('ver').textContent, '乙');

  app.win.history.back();                // 恢复记录2: R7 甲 核对
  await app.tick();
  assert.equal(app.el('num').textContent, 'R7');
  assert.equal(app.el('ver').textContent, '甲');
  assert.equal(app.el('check-host').hidden, false);

  app.win.history.back();                // 恢复记录1: 普通回执
  await app.tick();
  assert.equal(app.el('check-host').hidden, true);
  assert.equal(app.el('signer').textContent, '沈观澜');
});

test('切换回执时, 旧回执的签收人不得在新页短暂残留', async () => {
  const app = await boot();
  await app.tick();
  app.fetch.resolve('data/R7-jia.json');
  await app.tick();
  assert.equal(app.el('signer').textContent, '沈观澜');

  const openR2 = app.win.document.querySelectorAll('[data-open]')
    .find((b) => b.dataset.open === 'R2');
  openR2.click();                        // R2 数据尚未返回
  assert.equal(app.el('signer').textContent, '…',
    '新状态一生效就必须清掉旧签收人, 不得短暂显示沈观澜');
  assert.equal(app.el('num').textContent, 'R2');

  // R2 未返回时又切到 R1, 随后 R2 的迟到数据不得写回
  const openR1 = app.win.document.querySelectorAll('[data-open]')
    .find((b) => b.dataset.open === 'R1');
  openR1.click();
  await app.tick();
  app.fetch.resolve('data/R2-jia.json');
  await app.tick();
  assert.equal(app.el('num').textContent, 'R1');
  assert.notEqual(app.el('signer').textContent, '祁放', '迟到的 R2 数据必须判废');

  app.fetch.resolve('data/R1-jia.json');
  await app.tick();
  assert.equal(app.el('signer').textContent, '闻笛');
});
