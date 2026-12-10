// 主题管理器行为测试：正常路径 + 交错/乱序/失败等边界条件。
// 全部使用合成输入（内存中的假 fetch/假 DOM 回调），不访问网络。
import test from 'node:test';
import assert from 'node:assert/strict';
import { createThemeManager } from '../site/theme-manager.js';

function deferred() {
  let resolve, reject;
  const promise = new Promise((res, rej) => { resolve = res; reject = rej; });
  return { promise, resolve, reject };
}

// 假宿主：记录每一次拉取与落色，fetch 何时返回由测试手动控制
function makeHost() {
  const fetches = [];            // [{ theme, d }]
  const appliedCss = [];         // [[theme, text]]
  const columnTheme = new Map(); // columnId -> 当前落色
  const host = {
    fetches,
    appliedCss,
    columnTheme,
    fetchText(theme) {
      const d = deferred();
      fetches.push({ theme, d });
      return d.promise;
    },
    applyCss(theme, text) { appliedCss.push([theme, text]); },
    applyColumn(columnId, theme) { columnTheme.set(columnId, theme); },
    lastFetch(theme) {
      const hit = [...fetches].reverse().find((f) => f.theme === theme);
      assert.ok(hit, `expected a fetch for ${theme}`);
      return hit.d;
    },
    fetchCount(theme) { return fetches.filter((f) => f.theme === theme).length; },
  };
  return host;
}

test('首屏只拉浅色包：双栏共享一次请求，即回即读，不预取深色', async () => {
  const host = makeHost();
  const m = createThemeManager(host);

  const p1 = m.switchColumn('col-left', 'light');
  const p2 = m.switchColumn('col-right', 'light');
  assert.equal(host.fetchCount('light'), 1, '两栏共享同一次浅色请求');
  assert.equal(host.fetchCount('dark'), 0, '首屏不得请求深色包');

  host.lastFetch('light').resolve('LIGHT_CSS');
  assert.deepEqual(await Promise.all([p1, p2]), [true, true]);
  assert.equal(host.columnTheme.get('col-left'), 'light');
  assert.equal(host.columnTheme.get('col-right'), 'light');
  assert.deepEqual(host.appliedCss, [['light', 'LIGHT_CSS']], '浅色包正文只挂载一次');
});

test('深色镜像迟迟不回：浅色栏保持可读，页面不空白', async () => {
  const host = makeHost();
  const m = createThemeManager(host);

  const pLight = m.switchColumn('col-left', 'light');
  host.lastFetch('light').resolve('LIGHT_CSS');
  await pLight;

  const pDark = m.switchColumn('col-right', 'dark'); // 深色响应被按住，先不 resolve
  await new Promise((r) => setTimeout(r, 20));
  assert.equal(host.columnTheme.get('col-left'), 'light', '左栏浅色不受影响');
  assert.equal(host.columnTheme.get('col-right'), undefined, '右栏在深色到达前保持基础样式，不落错色');

  host.lastFetch('dark').resolve('DARK_CSS');
  assert.equal(await pDark, true);
  assert.equal(host.columnTheme.get('col-right'), 'dark');
});

test('交错切换：旧颜色比新颜色晚到，也不得覆盖；恢复的栏呈现自己的颜色', async () => {
  const host = makeHost();
  const m = createThemeManager(host);

  // 首屏双栏浅色
  const pL1 = m.switchColumn('col-left', 'light');
  const pL2 = m.switchColumn('col-right', 'light');
  host.lastFetch('light').resolve('LIGHT_CSS');
  await Promise.all([pL1, pL2]);

  // 双栏同切深色（深色镜像慢，响应在途）
  const pD1 = m.switchColumn('col-left', 'dark');
  const pD2 = m.switchColumn('col-right', 'dark');
  assert.equal(host.fetchCount('dark'), 1, '两栏同切深色仍只发一次请求');

  // 深色尚未到达，左栏立刻退回浅色（浅色已缓存，同步可落）
  const pBack = m.switchColumn('col-left', 'light');
  assert.equal(await pBack, true);
  assert.equal(host.columnTheme.get('col-left'), 'light');

  // 此刻旧的深色响应才姗姗来迟：只允许落在仍想要深色的右栏
  host.lastFetch('dark').resolve('DARK_CSS');
  assert.equal(await pD1, false, '左栏的深色请求已被更新的浅色请求顶掉');
  assert.equal(await pD2, true);
  assert.equal(host.columnTheme.get('col-left'), 'light', '晚到的旧深色不得覆盖左栏');
  assert.equal(host.columnTheme.get('col-right'), 'dark', '右栏落自己的深色');
});

test('同一栏快速来回切换：以最后一次意图为准', async () => {
  const host = makeHost();
  const m = createThemeManager(host);

  const p1 = m.switchColumn('col-left', 'light');
  host.lastFetch('light').resolve('LIGHT_CSS');
  await p1;

  const p2 = m.switchColumn('col-left', 'dark');
  const p3 = m.switchColumn('col-left', 'light');
  const p4 = m.switchColumn('col-left', 'dark'); // 最终意图：深色
  host.lastFetch('dark').resolve('DARK_CSS');
  const results = await Promise.all([p2, p3, p4]);
  assert.deepEqual(results, [false, false, true], '只有最后一次请求落色');
  assert.equal(host.columnTheme.get('col-left'), 'dark');
  assert.equal(host.fetchCount('dark'), 1, '深色包全程只拉取一次');
});

test('主题包拉取失败：栏保持原色，不留毒缓存，可重试成功', async () => {
  const host = makeHost();
  const m = createThemeManager(host);

  const p1 = m.switchColumn('col-left', 'light');
  host.lastFetch('light').resolve('LIGHT_CSS');
  await p1;

  const pFail = m.switchColumn('col-left', 'dark');
  host.lastFetch('dark').reject(new Error('mirror timeout'));
  assert.equal(await pFail, false, '失败不抛给调用方，返回未落色');
  assert.equal(host.columnTheme.get('col-left'), 'light', '栏保持原色');

  const pRetry = m.switchColumn('col-left', 'dark');
  assert.equal(host.fetchCount('dark'), 2, '失败后允许重新拉取');
  host.lastFetch('dark').resolve('DARK_CSS');
  assert.equal(await pRetry, true);
  assert.equal(host.columnTheme.get('col-left'), 'dark');
});

test('黑墨签不归主题管理器染指：落色只按栏进行', async () => {
  const host = makeHost();
  const m = createThemeManager(host);
  const p = m.switchColumn('col-left', 'light');
  host.lastFetch('light').resolve('LIGHT_CSS');
  await p;
  // applyColumn 的粒度是栏（col-left），不存在针对 .ink 元素的任何调用通道
  for (const key of host.columnTheme.keys()) {
    assert.match(key, /^col-/, '主题落色的目标只能是栏目容器');
  }
});
