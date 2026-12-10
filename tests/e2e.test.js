import test from 'node:test';
import assert from 'node:assert/strict';
import { setTimeout as delay } from 'node:timers/promises';
import { launchChrome, newPage, evaluate, setViewport, mouseClick, mouseWheel, keyPress } from '../tools/cdp.js';
import { createServer } from '../tools/server-lib.js';

const ORIGIN = 'http://127.0.0.1';
const W = 268 + 2; // panel inner width fallback; 实际以 viewport 实测为准

let server;
let browser;
let origin;

test.before(async () => {
  server = await createServer();
  origin = `http://127.0.0.1:${server.port}`;
  browser = await launchChrome();
});

test.after(async () => {
  if (browser) await browser.close();
  if (server) await server.close();
});

async function openPage(width = 430, height = 640) {
  const { cdp, target } = await newPage(browser, origin + '/index.html');
  await setViewport(cdp, width, height, 1);
  await cdp.send('Page.reload', { ignoreCache: true });
  await delay(120);
  // 等自检接口就绪
  for (let i = 0; i < 100; i++) {
    const ready = await evaluate(cdp, 'typeof window.__calib === "object"');
    if (ready) break;
    await delay(30);
  }
  return { cdp, target };
}

async function closePage({ cdp, target }) {
  cdp.close();
  try { await fetch(`${browser.base}/json/close/${target.id}`); } catch { /* ignore */ }
}

async function rectOf(cdp, selector) {
  return evaluate(cdp, `(() => {
    const n = document.querySelector(${JSON.stringify(selector)});
    const r = n.getBoundingClientRect();
    return { left: r.left, top: r.top, right: r.right, bottom: r.bottom, width: r.width, height: r.height };
  })()`);
}

async function pageState(cdp) {
  return evaluate(cdp, 'window.__calib.state');
}

test('静态页面可加载且无脚本异常', async () => {
  const { cdp, target } = await openPage();
  try {
    const errors = await evaluate(cdp, 'window.__errors ? window.__errors.slice() : []');
    const ready = await evaluate(cdp, '!!window.__calib');
    assert.equal(ready, true, '自检接口应可用');
    assert.deepEqual(errors, [], '页面不应有未捕获异常');
    const cellCount = await evaluate(cdp, 'document.querySelectorAll(".cell").length');
    assert.equal(cellCount, 16 * 4 * 2, '两页共 128 个按钮');
    const snap = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.equal(snap.currentPageVisibleCells, 64);
  } finally {
    await closePage({ cdp, target });
  }
});

test('相邻按钮宽 24px，且盖片几何不因模式切换改变（无 24px 挤压）', async () => {
  const { cdp, target } = await openPage();
  try {
    const a = await rectOf(cdp, '.cell-layer[data-page="1"] .cell[data-hit="p1-c1-r1"]');
    const b = await rectOf(cdp, '.cell-layer[data-page="1"] .cell[data-hit="p1-c2-r1"]');
    assert.ok(Math.abs(a.width - 24) < 1e-6, `格宽应为 24，实际 ${a.width}`);
    assert.ok(Math.abs(b.left - a.right) < 1e-6, '相邻格应紧挨');

    const before = await evaluate(cdp, 'window.__calib.snapshot()');
    await evaluate(cdp, 'window.__calib.applyMode("pass")');
    const afterPass = await evaluate(cdp, 'window.__calib.snapshot()');
    await evaluate(cdp, 'window.__calib.applyMode("block")');
    const afterBlock = await evaluate(cdp, 'window.__calib.snapshot()');

    assert.equal(afterPass.trackLeft, before.trackLeft, '切穿透后 track 左缘不得改变');
    assert.equal(afterBlock.trackLeft, before.trackLeft, '切回拦截后 track 左缘不得改变');
    assert.equal(afterPass.trackWidth, before.trackWidth, 'track 宽度不得改变');
    assert.equal(afterPass.coverLeft, before.coverLeft, '盖片左缘不得被挤开');
    assert.equal(afterBlock.coverLeft, before.coverLeft, '盖片左缘不得被挤开');
    assert.equal(afterPass.coverWidth, before.coverWidth);
    assert.equal(afterPass.coverHeight, before.coverHeight);
    // 挤开 24px 的回归判据：任意切换前后 track 偏移差为 0，远小于 1px。
    assert.ok(Math.abs(afterBlock.trackLeft - before.trackLeft) <= 1, '偏移应 ≤ 1px');
  } finally {
    await closePage({ cdp, target });
  }
});

test('盖片拦截时可点，穿透时命中原格', async () => {
  const { cdp, target } = await openPage();
  try {
    const cover = await rectOf(cdp, '#cover');
    const pt = { x: cover.left + 10, y: cover.top + 10 };

    // 拦截模式
    await evaluate(cdp, 'window.__calib.applyMode("block")');
    const blockHit = await evaluate(cdp, `document.elementFromPoint(${pt.x}, ${pt.y}).closest('#cover-surface') ? 'cover' : 'other'`);
    assert.equal(blockHit, 'cover');
    const modelBlock = await evaluate(cdp, `window.__calib.modelHit(${pt.x}, ${pt.y})`);
    assert.equal(modelBlock.kind, 'cover');

    // 穿透模式：应命中原格
    await evaluate(cdp, 'window.__calib.applyMode("pass")');
    const passHit = await evaluate(cdp, `(() => {
      const n = document.elementFromPoint(${pt.x}, ${pt.y});
      const c = n && n.closest('.cell');
      return c ? c.dataset.hit : (n ? n.id || n.className : 'null');
    })()`);
    assert.match(String(passHit), /^p\d-c\d+-r\d+$/, `穿透应命中原格，实际 ${passHit}`);
    const modelPass = await evaluate(cdp, `window.__calib.modelHit(${pt.x}, ${pt.y})`);
    assert.equal(modelPass.kind, 'cell');
    assert.equal(passHit, modelPass.id, '模型与实际应一致');
  } finally {
    await closePage({ cdp, target });
  }
});

test('盖片把手在两种模式下都保留可点击区域', async () => {
  const { cdp, target } = await openPage();
  try {
    for (const mode of ['block', 'pass']) {
      await evaluate(cdp, `window.__calib.applyMode(${JSON.stringify(mode)})`);
      const h = await rectOf(cdp, '#cover-handle');
      assert.ok(h.width > 0 && h.height > 0, '把手应有面积');
      const cx = h.left + h.width / 2;
      const cy = h.top + h.height / 2;
      const hit = await evaluate(cdp, `(() => {
        const n = document.elementFromPoint(${cx}, ${cy});
        return n && n.closest('#cover-handle') ? 'handle' : (n ? n.id || n.tagName : 'null');
      })()`);
      assert.equal(hit, 'handle', `模式 ${mode} 下把手中心应命中把手，实际 ${hit}`);
      const model = await evaluate(cdp, `window.__calib.modelHit(${cx}, ${cy})`);
      assert.equal(model.kind, 'handle');
    }
  } finally {
    await closePage({ cdp, target });
  }
});

test('翻页后旧按钮不残留一帧：立即查询元素可见性', async () => {
  const { cdp, target } = await openPage();
  try {
    const result = await evaluate(cdp, `(() => {
      const api = window.__calib;
      api.applyPage(1);
      api.applyPage(2);
      // 同步读取：若翻页依赖异步/过渡，此处会看到第 1 页仍在显示
      const p1 = document.querySelector('.cell-layer[data-page="1"]');
      const p2 = document.querySelector('.cell-layer[data-page="2"]');
      const vis = (n) => getComputedStyle(n).display !== 'none' && n.getClientRects().length > 0;
      return {
        p1: vis(p1), p2: vis(p2),
        page: api.state.page,
        topAtCover: (() => {
          const r = document.querySelector('#cover').getBoundingClientRect();
          return document.elementFromPoint(r.left + 8, r.top + 8)?.closest('[data-page]')?.dataset.page || null;
        })(),
      };
    })()`);
    assert.equal(result.page, 2);
    assert.equal(result.p1, false, '第 1 页按钮应立刻隐藏，不得残留');
    assert.equal(result.p2, true, '第 2 页按钮应立刻可见');
    assert.notEqual(result.topAtCover, '1', '盖片下的顶层不应仍是第 1 页');

    // 连续翻页 + 帧循环检查陈旧帧计数
    await delay(200);
    const state = await pageState(cdp);
    assert.equal(state.staleFrames, 0, '不应检测到陈旧帧');
  } finally {
    await closePage({ cdp, target });
  }
});

test('窄屏横向可滚动，滚动内容宽度大于视口', async () => {
  const { cdp, target } = await openPage(300, 640);
  try {
    const snap = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.ok(snap.scrollWidth > snap.clientWidth + 30, '载尺内容应超出窄屏视口，可横向滚动');
    await evaluate(cdp, 'window.__calib.setScroll(120)');
    await delay(60);
    const after = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.ok(after.scrollLeft > 0, '滚轮/滑块应能移动内容');
    const max = after.scrollWidth - after.clientWidth;
    await evaluate(cdp, `window.__calib.setScroll(${max + 50})`);
    await delay(40);
    const clamped = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.ok(Math.abs(clamped.scrollLeft - max) <= 1, '滚动应被夹在最大范围内');
  } finally {
    await closePage({ cdp, target });
  }
});

test('滚动与模式切换交错：载尺左缘相对滚动内容漂移 ≤ 1 CSS px', async () => {
  const { cdp, target } = await openPage(300, 640);
  try {
    const steps = [];
    const max = await evaluate(cdp, 'window.__calib.snapshot().scrollWidth - window.__calib.snapshot().clientWidth');
    const modes = ['pass', 'block', 'pass', 'block'];
    for (let i = 0; i < 8; i++) {
      const x = Math.round((max / 7) * i);
      await evaluate(cdp, `window.__calib.setScroll(${x})`);
      await evaluate(cdp, `window.__calib.applyMode(${JSON.stringify(modes[i % modes.length])})`);
      const snap = await evaluate(cdp, 'window.__calib.snapshot()');
      steps.push({ x, mode: snap.mode, drift: snap.rulerDrift, trackLeft: snap.trackLeft, coverLeft: snap.coverLeft, scrollLeft: snap.scrollLeft });
    }
    for (const s of steps) {
      assert.ok(Math.abs(s.drift) <= 1, `漂移超限 ${JSON.stringify(s)}`);
    }
    // track 与载尺同步移动：几何偏移在所有交错状态中应保持恒定。
    const trackDeltas = steps.map((s) => +(s.coverLeft - s.trackLeft).toFixed(3));
    assert.ok(new Set(trackDeltas).size === 1, `盖片相对 track 偏移应恒定，实际 ${trackDeltas}`);
    const state = await pageState(cdp);
    assert.ok(state.maxDrift <= 1, `记录的最大漂移应 ≤ 1px，实际 ${state.maxDrift}`);
  } finally {
    await closePage({ cdp, target });
  }
});

test('边缘按钮：拦截时被盖片挡住，穿透时可由盖片区域透过去命中', async () => {
  const { cdp, target } = await openPage(300, 640);
  try {
    // 滚动到最左，让第一列完全可见；第一列即“边缘按钮”
    await evaluate(cdp, 'window.__calib.setScroll(0)');
    await delay(40);
    const cover = await rectOf(cdp, '#cover');
    const leftCell = await rectOf(cdp, '.cell-layer[data-page="1"] .cell[data-hit="p1-c1-r1"]');
    const probe = { x: Math.max(cover.left, leftCell.left) + 2, y: Math.max(cover.top, leftCell.top) + 2 };

    await evaluate(cdp, 'window.__calib.applyMode("block")');
    const blockHit = await evaluate(cdp, `(() => {
      const n = document.elementFromPoint(${probe.x}, ${probe.y});
      return n && n.closest('#cover-surface') ? 'cover' : (n ? n.id : 'other');
    })()`);
    assert.equal(blockHit, 'cover', '拦截模式下边缘按钮应被盖片拦住');

    await evaluate(cdp, 'window.__calib.applyMode("pass")');
    const passHit = await evaluate(cdp, `(() => {
      const n = document.elementFromPoint(${probe.x}, ${probe.y});
      const c = n && n.closest('.cell');
      return c ? c.dataset.hit : (n ? n.id : 'null');
    })()`);
    assert.equal(passHit, 'p1-c1-r1', '穿透后应命中原边缘格');
  } finally {
    await closePage({ cdp, target });
  }
});

test('真实鼠标连点：逐点命中与屏幕最上层可操作目标一致', async () => {
  const { cdp, target } = await openPage(300, 640);
  try {
    await evaluate(cdp, 'window.__calib.applyMode("block")');
    await evaluate(cdp, 'window.__calib.setScroll(0)');
    await delay(50);

    const sample = await evaluate(cdp, `(() => {
      const api = window.__calib;
      const vr = document.getElementById('viewport').getBoundingClientRect();
      const pts = [];
      // 盖片区域 4 点
      const cover = document.getElementById('cover').getBoundingClientRect();
      for (const [dx, dy] of [[6,6],[18,6],[6,18],[18,18]]) pts.push([cover.left+dx, cover.top+dy]);
      // 盖片外的格点
      for (const [dx, dy] of [[30,6],[54,6],[78,18],[150,6]]) pts.push([vr.left+dx, vr.top+18+dy]);
      // 把手
      const h = document.getElementById('cover-handle').getBoundingClientRect();
      pts.push([h.left+h.width/2, h.top+h.height/2]);
      return pts.map(([x,y]) => ({ x, y, expect: api.actualHit(x,y) }));
    })()`);

    // 逐点真实点击，比较每次点击后 app 记录的“最近命中”
    for (const p of sample) {
      await mouseClick(cdp, p.x, p.y);
      await delay(25);
    }
    const state = await pageState(cdp);
    const total = state.coverHits + state.cellHits + state.handleHits;
    assert.ok(total >= sample.length, `点击记录数应覆盖采样点，实际 ${total}`);
    assert.equal(state.auditFail, 0, `不应出现模型/实际不一致，实际 ${state.auditFail}`);

    // 再逐点用 elementFromPoint 与模型对比（更密的网格）
    const sweep = await evaluate(cdp, 'window.__calib.auditSweep(3)');
    assert.equal(sweep.bad.length, 0, `逐点扫描不应有不一致: ${JSON.stringify(sweep.bad.slice(0,3))}`);
  } finally {
    await closePage({ cdp, target });
  }
});

test('宽屏与超窄屏边界：布局不溢出、盖片仍贴住左上两格', async () => {
  for (const width of [240, 1280]) {
    const { cdp, target } = await openPage(width, 800);
    try {
      const snap = await evaluate(cdp, 'window.__calib.snapshot()');
      assert.equal(snap.coverWidth, 48, '盖片宽应为 2 格 = 48px');
      assert.equal(snap.coverHeight, 60, '盖片高应为 2 排 = 60px');
      assert.ok(Math.abs(snap.rulerDrift) <= 1);
      const hOverflow = await evaluate(cdp, 'document.documentElement.scrollWidth <= document.documentElement.clientWidth + 1');
      assert.equal(hOverflow, true, `宽 ${width} 时页面不应整体横向溢出`);
      const cover = await rectOf(cdp, '#cover');
      const viewport = await rectOf(cdp, '#viewport');
      assert.ok(cover.left >= viewport.left - 1 && cover.left <= viewport.left + 1, '盖片应贴视口左缘');
    } finally {
      await closePage({ cdp, target });
    }
  }
});

test('滚轮与方向键滚动后，载尺刻度与格点严格对齐', async () => {
  const { cdp, target } = await openPage(300, 640);
  try {
    await setViewport(cdp, 300, 640, 1);
    const vr = await rectOf(cdp, '#viewport');
    await mouseWheel(cdp, vr.left + 100, vr.top + 30, 0, 96);
    await delay(120);
    let snap = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.ok(snap.scrollLeft > 0, `滚轮应产生横向滚动，实际 ${snap.scrollLeft}`);

    await evaluate(cdp, 'document.getElementById("viewport").focus()');
    await keyPress(cdp, 'ArrowRight', 'ArrowRight', 39);
    await delay(120);

    const align = await evaluate(cdp, `(() => {
      const ruler = document.getElementById('ruler').getBoundingClientRect();
      const cell = document.querySelector('.cell-layer[data-page="1"] .cell[data-hit="p1-c1-r1"]').getBoundingClientRect();
      return { rulerLeft: ruler.left, cellLeft: cell.left, delta: cell.left - ruler.left };
    })()`);
    assert.ok(Math.abs(align.delta) <= 1, `载尺左缘与首格应重合，实际差 ${align.delta}`);
    snap = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.ok(Math.abs(snap.rulerDrift) <= 1);
  } finally {
    await closePage({ cdp, target });
  }
});

test('把手拖动：载尺不动，命中判定跟随盖片新位置', async () => {
  const { cdp, target } = await openPage(300, 640);
  try {
    await evaluate(cdp, 'window.__calib.applyMode("block")');
    await evaluate(cdp, 'window.__calib.setScroll(0)');
    await delay(40);
    const before = await evaluate(cdp, 'window.__calib.snapshot()');
    const handle = await evaluate(cdp, 'window.__calib.snapshot()');
    const hx = handle.handleLeft + 8;
    const hy = handle.handleTop + 8;

    // 用 CDP 真实拖动把手 48px 向右。
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: hx, y: hy });
    await cdp.send('Input.dispatchMouseEvent', { type: 'mousePressed', x: hx, y: hy, button: 'left', clickCount: 1 });
    for (let i = 1; i <= 6; i++) {
      await cdp.send('Input.dispatchMouseEvent', { type: 'mouseMoved', x: hx + i * 8, y: hy, button: 'left', buttons: 1 });
    }
    await cdp.send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: hx + 48, y: hy, button: 'left', clickCount: 1 });
    await delay(80);

    const after = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.ok(Math.abs(after.coverLeft - before.coverLeft) >= 40, `盖片应被拖动，位移 ${after.coverLeft - before.coverLeft}`);
    assert.equal(after.trackLeft, before.trackLeft, '拖动不得推动载尺');
    assert.equal(after.trackWidth, before.trackWidth, '拖动不得改变载尺宽度');
    assert.ok(Math.abs(after.rulerDrift) <= 1, '拖动时载尺漂移仍应 ≤ 1px');

    // 新位置下：盖片中心应命中盖片，模型与实际一致。
    const cr = await evaluate(cdp, '(() => { const r = document.getElementById("cover").getBoundingClientRect(); return { x: r.left + r.width/2, y: r.top + r.height/2 }; })()');
    const hit = await evaluate(cdp, `(() => {
      const a = window.__calib.actualHit(${cr.x}, ${cr.y});
      const m = window.__calib.modelHit(${cr.x}, ${cr.y});
      return { a, m };
    })()`);
    assert.equal(hit.m.kind, 'cover');
    assert.equal(hit.a.kind, 'cover');

    // 复位后几何回到初始。
    await evaluate(cdp, 'window.__calib.resetCover()');
    await delay(40);
    const reset = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.equal(reset.coverLeft, before.coverLeft);
  } finally {
    await closePage({ cdp, target });
  }
});

test('性能与布局稳定：滚轮 + 模式切换不触发整页重排式抖动', async () => {
  const { cdp, target } = await openPage(300, 640);
  try {
    const res = await evaluate(cdp, `(() => {
      const api = window.__calib;
      const track = document.getElementById('track');
      const cells = document.getElementById('cells');
      const sizes = [];
      const sample = () => {
        const t = track.getBoundingClientRect();
        const c = cells.getBoundingClientRect();
        sizes.push([t.width, t.height, c.width, c.height].map((v) => +v.toFixed(2)).join(','));
      };

      const t0 = performance.now();
      for (let i = 0; i < 200; i++) {
        api.applyMode(i % 2 === 0 ? 'pass' : 'block');
        api.applyPage(i % 2 === 0 ? 1 : 2);
        api.setScroll((i * 7) % 200);
        if (i % 20 === 0) sample();
      }
      const dt = performance.now() - t0;

      // 滚动读写循环：验证几何在持续重排中仍恒定。
      const t1 = performance.now();
      for (let i = 0; i < 100; i++) {
        document.getElementById('viewport').scrollLeft = (i * 13) % 200;
        void track.getBoundingClientRect();
      }
      const dtLayout = performance.now() - t1;

      return { dt, dtLayout, distinctSizes: Array.from(new Set(sizes)), finalMode: api.state.mode };
    })()`);

    assert.ok(res.dt < 1000, `200 次交错操作耗时 ${res.dt.toFixed(1)}ms`);
    assert.equal(res.distinctSizes.length, 1, `尺寸应恒定，实际出现 ${JSON.stringify(res.distinctSizes)}`);
    const snap = await evaluate(cdp, 'window.__calib.snapshot()');
    assert.ok(Math.abs(snap.rulerDrift) <= 1);
    assert.equal(await evaluate(cdp, 'window.__calib.state.staleFrames'), 0);
  } finally {
    await closePage({ cdp, target });
  }
});

test('故障注入自证：24px 挤压与旧帧残留都能被判据识别', async () => {
  const { cdp, target } = await openPage();
  try {
    // 1) 注入“开关盖片挤开 24px”：给 track 加 margin-left。
    const squeezed = await evaluate(cdp, `(() => {
      const track = document.getElementById('track');
      const before = track.getBoundingClientRect().left;
      track.style.marginLeft = '24px';
      const after = track.getBoundingClientRect().left;
      track.style.marginLeft = '';
      return { shift: after - before };
    })()`);
    assert.equal(squeezed.shift, 24, '注入应确实产生 24px 位移');
    assert.equal(Math.abs(squeezed.shift) > 1, true, '1px 阈值必须能拒绝 24px 位移');

    // 2) 注入“旧页残留一帧”：让第 1 页保持可见，翻页检查应报陈旧。
    const stale = await evaluate(cdp, `(() => {
      const p1 = document.querySelector('.cell-layer[data-page="1"]');
      window.__calib.applyPage(2);
      const clean = getComputedStyle(p1).display === 'none';
      p1.style.display = ''; // 人为制造残留
      const dirty = getComputedStyle(p1).display !== 'none';
      p1.style.display = '';
      window.__calib.applyPage(2); // 恢复现场
      return { clean, dirty };
    })()`);
    assert.equal(stale.clean, true, '正常翻页应立即隐藏旧页');
    assert.equal(stale.dirty, true, '注入残留后应能被检测到');

    // 3) 盖片是绝对定位：即便改宽也不得推动载尺（布局隔离的直接判据）。
    const displayFault = await evaluate(cdp, `(() => {
      const track = document.getElementById('track');
      const before = track.getBoundingClientRect().left;
      const cover = document.getElementById('cover');
      const prev = cover.style.cssText;
      cover.style.width = '96px';
      const shift = track.getBoundingClientRect().left - before;
      cover.style.cssText = prev;
      return { shift };
    })()`);
    assert.equal(displayFault.shift, 0, '盖片变宽不得推动载尺');
  } finally {
    await closePage({ cdp, target });
  }
});
