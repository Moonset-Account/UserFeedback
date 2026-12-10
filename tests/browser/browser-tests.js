/* 浏览器真实 DOM 测试：拦截 textContent 写入，核验改写次数、原子性（无新旧拼合）与耗时。 */
(function () {
  'use strict';

  const results = [];
  const tbody = document.getElementById('results');
  const summary = document.getElementById('summary');

  function record(name, fn) {
    try {
      const evidence = fn() || '通过';
      results.push({ name, pass: true, evidence });
    } catch (err) {
      results.push({ name, pass: false, evidence: err && err.stack ? String(err.message) : String(err) });
    }
  }

  function assert(cond, message) {
    if (!cond) throw new Error(message);
  }

  /**
   * 在真实 DOM 元素上安装 textContent 写入拦截。
   * 每次写入记录 { el, r, c, value }，并立刻校验 value 是否为合法的完整标签。
   */
  function installTrap(cells, n) {
    const log = [];
    const proto = Object.getPrototypeOf(cells[0]);
    const desc = Object.getOwnPropertyDescriptor(proto, 'textContent');
    cells.forEach((el) => {
      Object.defineProperty(el, 'textContent', {
        configurable: true,
        enumerable: desc.enumerable,
        get() { return desc.get.call(el); },
        set(value) {
          const text = String(value);
          log.push({ el, r: Number(el.dataset.r), c: Number(el.dataset.c), value: text });
          if (!/^横-?\d+｜竖-?\d+$/.test(text)) {
            throw new Error('交叉点写入了非成对完整标签（疑似新旧拼合）: "' + text + '"');
          }
          desc.set.call(el, value);
        }
      });
    });
    return {
      log,
      restore() {
        cells.forEach((el) => { delete el.textContent; });
      }
    };
  }

  function snapshotLabels(app) {
    const map = new Map();
    const { n } = app.model;
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        map.set(r + ',' + c, app.view.cellAt(r, c).textContent);
      }
    }
    return map;
  }

  /** 核验一轮通知内：每个受影响格只写一次，且写入值只能是该格通知前或通知后的完整标签。 */
  function assertWritesAreWhole(app, trap, plan, before) {
    const perCell = new Map();
    for (const w of trap.log) {
      const key = w.r + ',' + w.c;
      perCell.set(key, (perCell.get(key) || 0) + 1);
      const allowed = [before.get(key), app.labelFor(w.r, w.c)];
      assert(allowed.includes(w.value),
        `格子 ${key} 的写入 "${w.value}" 既不是旧标签也不是新标签，出现拼合`);
    }
    assert(perCell.size === plan.affected.length,
      `实际写入格数 ${perCell.size} ≠ 计划受影响格数 ${plan.affected.length}`);
    for (const [, count] of perCell) {
      assert(count === 1, '同一格一轮内被写入多次');
    }
  }

  function freshHost() {
    const host = document.createElement('div');
    document.getElementById('grid-host').appendChild(host);
    return host;
  }

  /* ---------------- 用例 1：随附题面样例（3×3，首轮 5、二轮 0） ---------------- */
  record('样例：3×3 横1→10、竖2→20 首轮恰 5 次改写；重发同样通知为 0 次', () => {
    const app = CalGrid.createApp(freshHost(), 3);
    const trap = installTrap(app.view.cells, 3);
    const before = snapshotLabels(app);

    const first = app.sendNotification(1, 10, 2, 20);
    const firstIntercepted = trap.log.length;
    assert(first.writes === 5, `首轮改写 ${first.writes} ≠ 5`);
    assert(firstIntercepted === 5, `拦截到 ${firstIntercepted} 次 textContent 写入 ≠ 5`);
    assertWritesAreWhole(app, trap, first.plan, before);
    assert(app.view.cellAt(1, 2).textContent === '横10｜竖20', '交叉格未同时显示两条新坐标');
    assert(app.view.cellAt(0, 0).textContent === '横0｜竖0', '未受影响格被改写');

    trap.log.length = 0;
    const second = app.sendNotification(1, 10, 2, 20);
    const secondIntercepted = trap.log.length;
    assert(second.plan.noop === true, '重发同样通知未识别为停在原位');
    assert(second.writes === 0 && secondIntercepted === 0, '停在原位时出现了文本写入');
    trap.restore();
    return `首轮写入 5 次（拦截 ${firstIntercepted}），二轮写入 0（拦截 ${secondIntercepted}）；交叉格="横10｜竖20"`;
  });

  /* ---------------- 用例 2：所有受影响标签同时含两条线的新坐标 ---------------- */
  record('同步性：首轮 5 个受影响交叉点的标签都由两条线的当前坐标成对组成', () => {
    const app = CalGrid.createApp(freshHost(), 3);
    app.sendNotification(1, 10, 2, 20);
    const affected = new Set(['1,0', '1,1', '1,2', '0,2', '2,2']);
    let checked = 0;
    for (let r = 0; r < 3; r++) {
      for (let c = 0; c < 3; c++) {
        const text = app.view.cellAt(r, c).textContent;
        assert(/^横-?\d+｜竖-?\d+$/.test(text), `标签格式错误: ${text}`);
        if (affected.has(r + ',' + c)) {
          assert(text === app.labelFor(r, c), '标签与模型不一致');
          checked++;
        }
      }
    }
    assert(checked === 5, `受影响格核验数 ${checked} ≠ 5`);
    return '5 个受影响格全部为完整成对标签，且与模型一致';
  });

  /* ---------------- 用例 3：无新旧拼合（连续多轮 + 拦截器格式校验） ---------------- */
  record('无拼合：连续 6 轮通知中每次 textContent 写入都是完整旧标签或完整新标签', () => {
    const app = CalGrid.createApp(freshHost(), 5);
    const trap = installTrap(app.view.cells, 5);
    const rounds = [
      [2, 40, 3, 50], [2, 41, 3, 51], [0, -9, 4, 77],
      [4, 5, 0, 6], [2, 41, 3, 51], [1, 33, 1, 33]
    ];
    let totalWrites = 0;
    for (const [hi, ht, vi, vt] of rounds) {
      const before = snapshotLabels(app);
      trap.log.length = 0;
      const { plan, writes } = app.sendNotification(hi, ht, vi, vt);
      if (plan.noop) {
        assert(writes === 0 && trap.log.length === 0, 'noop 轮出现写入');
      } else {
        assertWritesAreWhole(app, trap, plan, before);
        totalWrites += writes;
      }
    }
    trap.restore();
    return `6 轮（含 1 轮 noop）累计写入 ${totalWrites} 次，无任何半旧半新文本`;
  });

  /* ---------------- 用例 4：17 边界 2n−1 ---------------- */
  record('下边界 n=17：双线位移写入恰为 2n−1 = 33，且不超限', () => {
    const n = 17;
    const app = CalGrid.createApp(freshHost(), n);
    const trap = installTrap(app.view.cells, n);
    const before = snapshotLabels(app);
    const t0 = performance.now();
    const { plan, writes } = app.sendNotification(3, 900, n - 4, -900);
    const ms = performance.now() - t0;
    assert(writes === 2 * n - 1, `写入 ${writes} ≠ ${2 * n - 1}`);
    assert(trap.log.length === 2 * n - 1, '拦截次数与写入数不一致');
    assertWritesAreWhole(app, trap, plan, before);
    trap.restore();
    return `写入 ${writes} 次（上限 ${2 * n - 1}），同步刷新耗时 ${ms.toFixed(2)} ms`;
  });

  /* ---------------- 用例 5：37 边界 2n−1 + 单线 n + noop 0 ---------------- */
  record('上边界 n=37：双线 73 次、单线 37 次、停在原位 0 次，均满足上界', () => {
    const n = 37;
    const app = CalGrid.createApp(freshHost(), n);
    const trap = installTrap(app.view.cells, n);

    trap.log.length = 0;
    const both = app.sendNotification(0, 500, n - 1, 600);
    assert(both.writes === 2 * n - 1, `双线写入 ${both.writes} ≠ ${2 * n - 1}`);
    assert(trap.log.length === 2 * n - 1, '拦截次数不符');

    trap.log.length = 0;
    const onlyH = app.sendNotification(1, 700, n - 1, 600); // 竖线目标=当前值
    assert(onlyH.writes === n, `单线写入 ${onlyH.writes} ≠ n`);
    assert(trap.log.length === n, '单线拦截次数不符');

    trap.log.length = 0;
    const none = app.sendNotification(1, 700, n - 1, 600);
    assert(none.plan.noop && none.writes === 0 && trap.log.length === 0, 'noop 未做到零写入');
    trap.restore();
    return `双线 ${both.writes}、单线 ${onlyH.writes}、noop 0；上限 2n−1 = ${2 * n - 1}`;
  });

  /* ---------------- 用例 6：停在原位的通知照常计数 ---------------- */
  record('停在原位：通知计数 +1，位移计数不变，全部标签文本保持原样', () => {
    const app = CalGrid.createApp(freshHost(), 4);
    const before = snapshotLabels(app);
    const trap = installTrap(app.view.cells, 4);
    const result = app.sendNotification(2, app.model.h[2], 3, app.model.v[3]);
    assert(result.plan.noop && result.writes === 0, 'noop 判定错误');
    assert(trap.log.length === 0, 'noop 发生了 DOM 写入');
    for (const [key, text] of before) {
      const [r, c] = key.split(',').map(Number);
      assert(app.view.cellAt(r, c).textContent === text, `格子 ${key} 被改动`);
    }
    assert(app.stats.notifications === 1 && app.stats.noops === 1 && app.stats.moves === 0,
      '统计计数错误');
    trap.restore();
    return '通知 1 次、noop 1 次、位移 0 次、写入 0 次，标签全部保持';
  });

  /* ---------------- 用例 7：性能计时（最大网格 100 轮连续通知） ---------------- */
  record('性能：n=37 连续 100 轮通知，每轮写入 ≤ 2n−1，测量总耗时与单轮均值', () => {
    const n = 37;
    const app = CalGrid.createApp(freshHost(), n);
    let maxWrites = 0;
    const t0 = performance.now();
    for (let i = 1; i <= 100; i++) {
      const result = app.sendNotification(i % n, 1000 + i, (i * 7) % n, 2000 + i);
      assert(result.writes <= 2 * n - 1, `第 ${i} 轮改写 ${result.writes} 超过上限`);
      maxWrites = Math.max(maxWrites, result.writes);
    }
    const total = performance.now() - t0;
    return `100 轮全部满足 ≤ ${2 * n - 1}（最大 ${maxWrites}）；总耗时 ${total.toFixed(2)} ms，均值 ${(total / 100).toFixed(3)} ms/轮`;
  });

  /* ---------------- 用例 8：终态一致性（视图与模型逐格比对） ---------------- */
  record('一致性：一系列通知后，全部 n² 个标签与模型坐标逐格一致', () => {
    const app = CalGrid.createApp(freshHost(), 6);
    app.sendNotification(0, 11, 5, 22);
    app.sendNotification(2, 33, 3, 44);
    app.sendNotification(0, 11, 5, 22); // noop
    let mismatches = 0;
    for (let r = 0; r < 6; r++) {
      for (let c = 0; c < 6; c++) {
        if (app.view.cellAt(r, c).textContent !== app.labelFor(r, c)) mismatches++;
      }
    }
    assert(mismatches === 0, `存在 ${mismatches} 个不一致标签`);
    return '36 个标签与模型完全一致（含 1 轮 noop）';
  });

  /* ---------------- 渲染结果 ---------------- */
  const passCount = results.filter((r) => r.pass).length;
  summary.textContent = `共 ${results.length} 个用例，通过 ${passCount}，失败 ${results.length - passCount}`;
  summary.style.color = passCount === results.length ? 'var(--ok)' : 'var(--warn)';
  results.forEach((r, i) => {
    const tr = document.createElement('tr');
    tr.innerHTML =
      `<td>${i + 1}</td><td><pre>${r.name}</pre></td>` +
      `<td class="${r.pass ? 'case-pass' : 'case-fail'}">${r.pass ? '通过' : '失败'}</td>` +
      `<td><pre>${r.evidence}</pre></td>`;
    tbody.appendChild(tr);
  });

  // 暴露给可能的 headless 自动化采集
  window.__CAL_GRID_TEST_RESULTS__ = results;

  // headless 模式（URL 带 ?headless）：把结论写入标题并打印到控制台，便于脚本采集
  if (new URLSearchParams(location.search).has('headless')) {
    document.title = (passCount === results.length ? 'ALL-PASS ' : 'FAIL ') +
      passCount + '/' + results.length;
    results.forEach((r, i) => {
      console.log((r.pass ? 'PASS' : 'FAIL') + ' [' + (i + 1) + '] ' + r.name +
        ' — ' + String(r.evidence).replace(/\s+/g, ' '));
    });
  }
})();
