/*
 * 层级浏览器真实 DOM 测试套件（合成数据，全部在 localhost / file 本机运行）。
 * 覆盖：正常路径、逐屏回放、同名不串选、反向滚动、展开/折叠、边界钳制、
 * 挂载行数上限 13、45×45 同上限验收。
 */
(function () {
  'use strict';

  const H = window.TestHarness;
  const T = window.HierTree;
  const ROW_H = T.ROW_HEIGHT;
  const VIEW = T.VIEWPORT_ROWS;
  const LIMIT = T.MAX_MOUNTED;

  /* ---------- 公共工具 ---------- */

  function makeHost() {
    const host = document.createElement('div');
    // 离屏但参与真实布局（不能 display:none，否则没有滚动几何）
    host.style.position = 'fixed';
    host.style.left = '-10000px';
    host.style.top = '0';
    host.style.width = '420px';
    document.body.appendChild(host);
    return host;
  }

  function createTree(groupCount, itemsPerGroup) {
    const host = makeHost();
    const model = new T.TreeModel(T.buildData(groupCount, itemsPerGroup));
    const tree = new T.VirtualTree(host, model);
    return { host: host, model: model, tree: tree };
  }

  function dispose(ctx) {
    ctx.host.parentNode && ctx.host.parentNode.removeChild(ctx.host);
  }

  function attachPeak(tree) {
    const state = { peak: 0, violations: [] };
    const count = function () {
      return tree.rowLayer.querySelectorAll(':scope > .vt-row').length;
    };
    state.peak = count();
    const observer = new MutationObserver(function () {
      const c = count();
      if (c > state.peak) {
        state.peak = c;
      }
      if (c > LIMIT) {
        state.violations.push(c);
      }
    });
    observer.observe(tree.rowLayer, { childList: true });
    state.disconnect = function () {
      observer.disconnect();
    };
    return state;
  }

  function press(tree, keyName) {
    // 真实派发 KeyboardEvent，走组件自己的 keydown 监听，不直接调用内部方法
    tree.container.dispatchEvent(new KeyboardEvent('keydown', {
      key: keyName,
      bubbles: true,
      cancelable: true
    }));
  }

  function domMountedRows(tree) {
    return Array.prototype.slice.call(
      tree.rowLayer.querySelectorAll(':scope > .vt-row')
    );
  }

  function domRowsInView(tree) {
    const st = tree.container.scrollTop;
    const vh = ROW_H * VIEW;
    return domMountedRows(tree).filter(function (el) {
      const top = parseFloat(el.style.top);
      return top + ROW_H > st && top < st + vh;
    });
  }

  function assertMountedWithinLimit(tree, note) {
    H.le(tree.mountedCount, LIMIT, '挂载行数超限（' + note + '）');
    H.le(domMountedRows(tree).length, LIMIT, 'DOM 行元素数超限（' + note + '）');
  }

  /* 逐屏核对：DOM 可见行的业务身份/名称/选中标记必须与模型逐行一致 */
  async function replayScreens(ctx, direction, note) {
    const { model, tree } = ctx;
    const rows = model.rows;
    const totalH = rows.length * ROW_H;
    const viewH = ROW_H * VIEW;
    const positions = [];
    for (let top = 0; top < totalH; top += viewH) {
      positions.push(Math.min(top, totalH - viewH));
    }
    if (positions[positions.length - 1] !== totalH - viewH && totalH > viewH) {
      positions.push(totalH - viewH);
    }
    if (direction === 'reverse') {
      positions.reverse();
    }

    for (const top of positions) {
      tree.container.scrollTop = top;
      tree.render();
      await H.flush(1);

      const expectedVisible = tree.visibleLogicalRows();
      const actualVisible = domRowsInView(tree);

      H.le(actualVisible.length, VIEW, note + '：单屏可见行超过视口容量 9');
      H.eq(actualVisible.length, expectedVisible.length,
        note + '：可见行数量与模型不一致（top=' + top + '）');

      actualVisible.forEach(function (el, i) {
        const row = expectedVisible[i];
        H.eq(el.getAttribute('data-biz-id'), row.id,
          note + '：可见行业务身份错位');
        H.eq(el.getAttribute('data-biz-name'), row.name,
          note + '：可见行业务名称错位');
        const wantSelected = model.selectedId === row.id;
        H.eq(el.getAttribute('aria-selected'), wantSelected ? 'true' : 'false',
          note + '：选中标记与业务身份不一致（' + row.id + '）');
      });

      // 任何一屏内，带选中标记的元素最多一个，且必须是当前选中 id
      const marked = domMountedRows(tree).filter(function (el) {
        return el.getAttribute('aria-selected') === 'true';
      });
      H.le(marked.length, 1, note + '：同时出现多个选中标记');
      marked.forEach(function (el) {
        H.eq(el.getAttribute('data-biz-id'), model.selectedId,
          note + '：选中标记挂到了错误身份');
      });

      assertMountedWithinLimit(tree, note);
    }
  }

  async function scrollThroughWholeTree(ctx) {
    const { tree } = ctx;
    const rows = ctx.model.rows;
    const totalH = rows.length * ROW_H;
    const viewH = ROW_H * VIEW;
    for (let top = 0; top <= totalH; top += ROW_H) {
      tree.container.scrollTop = Math.min(top, Math.max(0, totalH - viewH));
      tree.render();
      await H.flush(1);
    }
  }

  /* ---------- 常量与数据模型 ---------- */

  H.test('T01 常量：视口 9 行、行高 40、挂载上限 13', function () {
    H.eq(T.VIEWPORT_ROWS, 9);
    H.eq(T.ROW_HEIGHT, 40);
    H.eq(T.OVERSCAN, 2);
    H.eq(T.MAX_MOUNTED, 13);
  });

  H.test('T02 数据模型：32×32 合成数据，跨组同名但业务 id 全局唯一', function () {
    const data = T.buildData(32, 32);
    H.eq(data.groups.length, 32);
    H.eq(data.groups[0].items.length, 32);
    const ids = new Set();
    data.groups.forEach(function (g) {
      g.items.forEach(function (it) {
        ids.add(it.id);
      });
    });
    H.eq(ids.size, 32 * 32, 'id 必须全局唯一');
    // 同名：不同分组里的第 8 条都叫“条目 08”
    H.eq(data.groups[0].items[7].name, data.groups[15].items[7].name);
    H.eq(data.groups[0].items[7].name, '条目 08');
    // 身份不同
    H.ok(data.groups[0].items[7].id !== data.groups[15].items[7].id);
  });

  H.test('T03 非法维度参数被拒绝（边界）', function () {
    let threw = 0;
    try { T.buildData(0, 32); } catch (e) { threw++; }
    try { T.buildData(32, -1); } catch (e) { threw++; }
    try { T.buildData(1.5, 32); } catch (e) { threw++; }
    H.eq(threw, 3);
  });

  /* ---------- 题面主场景：32 组，展开 3 组，96 条子项 ---------- */

  H.test('T04 展开三组：数据区 96 条子项、逻辑行 128（32 头 + 96 项）', function () {
    const ctx = createTree(32, 32);
    ['g0', 'g1', 'g2'].forEach(function (id) {
      ctx.model.expand(id);
    });
    ctx.tree.render();

    const rows = ctx.model.rows;
    H.eq(rows.length, 32 + 96, '逻辑行总数应为 128');
    H.eq(rows.filter(function (r) { return r.type === 'item'; }).length, 96,
      '子项必须是 96 条');
    H.eq(rows.filter(function (r) { return r.type === 'group'; }).length, 32,
      '分组头始终 32 个');
    dispose(ctx);
  });

  H.test('T05 初始视口：顶部钳制为 11 行（9 可见+2 下方缓冲），中段恰好 13 行', function () {
    const ctx = createTree(32, 32);
    ['g0', 'g1', 'g2'].forEach(function (id) {
      ctx.model.expand(id);
    });
    ctx.model.select('g0');
    ctx.tree.render();

    // 顶部：上方 2 行缓冲被边界钳制，因此挂载 9 + 2 = 11 行（仍 ≤ 13）
    H.eq(ctx.tree.mountedCount, 11);
    let mountedIds = domMountedRows(ctx.tree).map(function (el) {
      return el.getAttribute('data-biz-id');
    });
    H.deepEq(mountedIds, ctx.model.rows.slice(0, 11).map(function (r) {
      return r.id;
    }));
    let selectedEls = domMountedRows(ctx.tree).filter(function (el) {
      return el.getAttribute('aria-selected') === 'true';
    });
    H.eq(selectedEls.length, 1);
    H.eq(selectedEls[0].getAttribute('data-biz-id'), 'g0');

    // 滚到中段：9 可见 + 上下各 2 缓冲 = 恰好 13 行，身份逐行对齐
    ctx.tree.scrollToIndex(50);
    H.eq(ctx.tree.mountedCount, 13, '中段必须恰好挂载 13 行');
    mountedIds = domMountedRows(ctx.tree).map(function (el) {
      return el.getAttribute('data-biz-id');
    });
    H.deepEq(mountedIds, ctx.model.rows.slice(48, 61).map(function (r) {
      return r.id;
    }));
    // 选中身份不受滚动影响；选中行不在窗口内时窗口里没有任何选中标记
    selectedEls = domMountedRows(ctx.tree).filter(function (el) {
      return el.getAttribute('aria-selected') === 'true';
    });
    H.eq(selectedEls.length, 0);
    H.eq(ctx.model.selectedId, 'g0');
    dispose(ctx);
  });

  H.test('T06 逐屏回放（正向）：每屏可见行身份与选中标记逐行核对', async function () {
    const ctx = createTree(32, 32);
    ['g0', 'g1', 'g2'].forEach(function (id) {
      ctx.model.expand(id);
    });
    ctx.model.select('g0/i0');
    ctx.tree.render();

    await replayScreens(ctx, 'forward', '正向回放');
    // 选中身份在整个滚动过程中不变
    H.eq(ctx.model.selectedId, 'g0/i0');
    dispose(ctx);
  });

  H.test('T07 逐屏回放（反向）：从底部回滚到顶部，身份与标记仍然正确', async function () {
    const ctx = createTree(32, 32);
    ['g0', 'g1', 'g2'].forEach(function (id) {
      ctx.model.expand(id);
    });
    ctx.model.select('g2/i31');
    ctx.tree.render();

    await replayScreens(ctx, 'reverse', '反向回放');
    H.eq(ctx.model.selectedId, 'g2/i31');
    dispose(ctx);
  });

  H.test('T08 挂载峰值：整树逐行滚动 + 反复展开/折叠，峰值 ≤ 13（32×32）', async function () {
    const ctx = createTree(32, 32);
    ctx.model.expand('g0');
    ctx.model.expand('g1');
    ctx.model.expand('g2');
    ctx.tree.render();
    const peak = attachPeak(ctx.tree);

    await scrollThroughWholeTree(ctx);

    // 滚动中再展开另一组、折叠先前组
    ctx.model.expand('g15');
    ctx.tree.render();
    await H.flush(1);
    ctx.model.collapse('g0');
    ctx.tree.render();
    await H.flush(1);
    ctx.model.expand('g31');
    ctx.model.collapse('g1');
    ctx.tree.render();
    await H.flush(1);
    await scrollThroughWholeTree(ctx);

    H.eq(peak.violations.length, 0,
      '存在超过 13 的瞬时挂载：' + JSON.stringify(peak.violations));
    H.le(peak.peak, 13, 'MutationObserver 观测到的挂载峰值超限');
    H.ge(peak.peak, 9, '峰值至少应覆盖视口 9 行');
    peak.disconnect();
    dispose(ctx);
  });

  /* ---------- 键盘：同名不串选 ---------- */

  H.test('T09 键盘跨组移动：三次遇到“条目 08”分别落在三个不同组身份上', function () {
    const ctx = createTree(32, 32);
    ['g0', 'g1', 'g2'].forEach(function (id) {
      ctx.model.expand(id);
    });
    ctx.model.select('g0');
    ctx.tree.render();

    const rows = ctx.model.rows;
    const hits = [];
    let steps = 0;
    // 从首行一路向下，覆盖 g0、g1、g2 三个展开分组的全部条目
    while (ctx.model.selectedId !== 'g2/i31' && steps < rows.length + 5) {
      const before = ctx.model.selectedId;
      press(ctx.tree, 'ArrowDown');
      steps++;
      const idx = ctx.model.indexOf(ctx.model.selectedId);
      // 每次移动必须严格前进一个逻辑行，身份来自模型而非名称匹配
      H.eq(ctx.model.selectedId, rows[idx].id);
      H.ok(idx === ctx.model.indexOf(before) + 1, '键盘移动必须逐行推进');
      if (ctx.model.selectedRow.name === '条目 08') {
        hits.push(ctx.model.selectedId);
      }
    }
    H.deepEq(hits, ['g0/i7', 'g1/i7', 'g2/i7'],
      '同名条目必须按业务 id 区分，不能串选');
    // 从首行到 g2/i31 共推进 (rows.length-1) 步，一步都不能多（末行不能越过）
    H.eq(steps, rows.length - 1);
    dispose(ctx);
  });

  H.test('T10 滚动回收后键盘仍按身份移动，不会跳到同名条目', async function () {
    const ctx = createTree(32, 32);
    ['g0', 'g1', 'g2'].forEach(function (id) {
      ctx.model.expand(id);
    });
    ctx.model.select('g0/i7'); // “条目 08”
    ctx.tree.render();

    // 把选中行彻底滚出挂载窗口（DOM 中已不存在该节点）
    ctx.tree.scrollToIndex(100);
    await H.flush(1);
    H.ok(!domMountedRows(ctx.tree).some(function (el) {
      return el.getAttribute('data-biz-id') === 'g0/i7';
    }), '前置条件：选中行已被回收');
    H.eq(ctx.model.selectedId, 'g0/i7', '回收不改变选中身份');

    // 键盘移动只依据逻辑序列，不会因为“条目 08”同名而跳回 g1/i7、g2/i7
    press(ctx.tree, 'ArrowDown');
    H.eq(ctx.model.selectedId, 'g0/i8');
    press(ctx.tree, 'ArrowUp');
    H.eq(ctx.model.selectedId, 'g0/i7');
    dispose(ctx);
  });

  H.test('T11 展开另一组/折叠先前组：选中身份不串到其它分组的同名项', function () {
    const ctx = createTree(32, 32);
    ctx.model.expand('g0');
    ctx.model.expand('g1');
    ctx.model.select('g0/i7'); // “条目 08”
    ctx.tree.render();

    // 展开完全不相干的另一组
    ctx.model.expand('g20');
    ctx.tree.render();
    H.eq(ctx.model.selectedId, 'g0/i7');

    // 折叠先前组：选中回落到该分组头，而不是 g20/i7 或 g1/i7
    ctx.model.collapse('g0');
    ctx.tree.render();
    H.eq(ctx.model.selectedId, 'g0');
    H.ok(ctx.model.selectedRow.type === 'group');

    // 重新展开后选中仍是分组头，身份未被同名项顶替
    ctx.model.expand('g0');
    ctx.tree.render();
    H.eq(ctx.model.selectedId, 'g0');

    // 折叠其它分组不影响当前选中
    ctx.model.select('g1/i3');
    ctx.model.collapse('g20');
    ctx.tree.render();
    H.eq(ctx.model.selectedId, 'g1/i3');
    dispose(ctx);
  });

  /* ---------- 键盘边界 ---------- */

  H.test('T12 键盘边界：首行↑、末行↓钳制，Home/End 跳转，左右键语义', function () {
    const ctx = createTree(32, 32);
    ctx.model.expand('g0');
    ctx.tree.render();
    const rows = ctx.model.rows;

    ctx.model.home();
    H.eq(ctx.model.selectedId, rows[0].id);
    press(ctx.tree, 'ArrowUp');
    H.eq(ctx.model.selectedId, rows[0].id, '首行继续向上必须钳制');

    ctx.model.end();
    const lastId = rows[rows.length - 1].id;
    H.eq(ctx.model.selectedId, lastId);
    press(ctx.tree, 'ArrowDown');
    H.eq(ctx.model.selectedId, lastId, '末行继续向下必须钳制');

    press(ctx.tree, 'Home');
    H.eq(ctx.model.selectedId, rows[0].id);
    press(ctx.tree, 'End');
    H.eq(ctx.model.selectedId, lastId);

    // 右键展开分组、左键折叠分组
    ctx.model.select('g5');
    press(ctx.tree, 'ArrowRight');
    H.ok(ctx.model.isExpanded('g5'), '右键应展开分组');
    press(ctx.tree, 'ArrowLeft');
    H.ok(!ctx.model.isExpanded('g5'), '左键应折叠分组');

    // 条目上左键回落到所属分组头（唯一身份，不跳同名项）
    ctx.model.expand('g5');
    ctx.model.select('g5/i10');
    press(ctx.tree, 'ArrowLeft');
    H.eq(ctx.model.selectedId, 'g5');

    // 条目上右键保持身份不变
    ctx.model.select('g5/i10');
    press(ctx.tree, 'ArrowRight');
    H.eq(ctx.model.selectedId, 'g5/i10');
    dispose(ctx);
  });

  H.test('T13 滚动位置钳制：scrollToIndex 越界不产生越界窗口', function () {
    const ctx = createTree(32, 32);
    ctx.model.expand('g0');
    ctx.tree.render();
    const maxScroll = Math.max(
      0,
      ctx.model.rows.length * ROW_H - ROW_H * VIEW
    );

    ctx.tree.scrollToIndex(99999);
    H.eq(ctx.tree.container.scrollTop, maxScroll);
    ctx.tree.scrollToIndex(-999);
    H.eq(ctx.tree.container.scrollTop, 0);
    assertMountedWithinLimit(ctx.tree, '越界滚动后');
    dispose(ctx);
  });

  /* ---------- 45×45 同上限验收 ---------- */

  H.test('T14 45×45：展开前三组 = 135 条子项，逻辑行 180，挂载仍 ≤ 13', function () {
    const ctx = createTree(45, 45);
    ['g0', 'g1', 'g2'].forEach(function (id) {
      ctx.model.expand(id);
    });
    ctx.tree.render();

    const rows = ctx.model.rows;
    H.eq(rows.length, 45 + 135);
    H.eq(rows.filter(function (r) { return r.type === 'item'; }).length, 135);
    assertMountedWithinLimit(ctx.tree, '45×45 初始');
    dispose(ctx);
  });

  H.test('T15 45×45 全展开（2070 逻辑行）：全量滚动峰值 ≤ 13', async function () {
    const ctx = createTree(45, 45);
    for (let i = 0; i < 45; i++) {
      ctx.model.expand('g' + i);
    }
    ctx.tree.render();
    H.eq(ctx.model.rows.length, 45 + 45 * 45);

    const peak = attachPeak(ctx.tree);
    await scrollThroughWholeTree(ctx);
    H.eq(peak.violations.length, 0,
      '45×45 存在超过 13 的瞬时挂载：' + JSON.stringify(peak.violations));
    H.le(peak.peak, 13, '45×45 挂载峰值必须与 32×32 同一上限');
    H.ge(peak.peak, 9);
    peak.disconnect();
    dispose(ctx);
  });

  H.test('T16 45×45 键盘全量遍历 2070 行：身份逐行唯一、同名不串', function () {
    const ctx = createTree(45, 45);
    for (let i = 0; i < 45; i++) {
      ctx.model.expand('g' + i);
    }
    ctx.tree.render();
    const rows = ctx.model.rows;
    const seen = new Set();

    ctx.model.home();
    H.eq(ctx.model.selectedId, rows[0].id);
    seen.add(ctx.model.selectedId);

    let guard = 0;
    while (ctx.model.selectedId !== rows[rows.length - 1].id && guard < rows.length + 2) {
      press(ctx.tree, 'ArrowDown');
      guard++;
      const id = ctx.model.selectedId;
      H.ok(!seen.has(id), '键盘遍历出现重复身份：' + id);
      seen.add(id);
      assertMountedWithinLimit(ctx.tree, '键盘遍历中');
    }

    H.eq(seen.size, rows.length, '必须遍历全部 2070 个唯一身份');
    // 每个条目名称在整树里恰好出现 45 次（每组各一次）
    const nameCounts = Object.create(null);
    rows.forEach(function (r) {
      if (r.type === 'item') {
        nameCounts[r.name] = (nameCounts[r.name] || 0) + 1;
      }
    });
    Object.keys(nameCounts).forEach(function (name) {
      H.eq(nameCounts[name], 45, name + ' 应跨 45 组同名出现 45 次');
    });

    // 反向全量遍历
    const reverseSeen = new Set();
    guard = 0;
    while (ctx.model.selectedId !== rows[0].id && guard < rows.length + 2) {
      press(ctx.tree, 'ArrowUp');
      guard++;
      reverseSeen.add(ctx.model.selectedId);
    }
    H.eq(reverseSeen.size, rows.length - 1, '反向遍历应覆盖除首行外全部身份');
    dispose(ctx);
  });

  /* ---------- 极小数据边界 ---------- */

  H.test('T17 极小数据：1 组 1 项，折叠/展开挂载数与键盘钳制', function () {
    const ctx = createTree(1, 1);
    H.eq(ctx.model.rows.length, 1);
    assertMountedWithinLimit(ctx.tree, '1×1 折叠');
    H.eq(ctx.tree.mountedCount, 1);

    ctx.model.expand('g0');
    ctx.tree.render();
    H.eq(ctx.model.rows.length, 2);
    H.eq(ctx.tree.mountedCount, 2, '数据不足 13 行时按实际行数挂载');

    ctx.model.home();
    press(ctx.tree, 'ArrowUp');
    H.eq(ctx.model.selectedId, 'g0');
    press(ctx.tree, 'ArrowDown');
    H.eq(ctx.model.selectedId, 'g0/i0');
    press(ctx.tree, 'ArrowDown');
    H.eq(ctx.model.selectedId, 'g0/i0', '末行钳制');
    dispose(ctx);
  });

  H.test('T18 全折叠态：仅 32 个分组头，滚动与键盘正常，挂载 ≤ 13', async function () {
    const ctx = createTree(32, 32);
    H.eq(ctx.model.rows.length, 32);
    const peak = attachPeak(ctx.tree);
    await scrollThroughWholeTree(ctx);
    H.le(peak.peak, 13);
    ctx.model.home();
    for (let i = 0; i < 31; i++) {
      press(ctx.tree, 'ArrowDown');
    }
    H.eq(ctx.model.selectedId, 'g31');
    press(ctx.tree, 'ArrowDown');
    H.eq(ctx.model.selectedId, 'g31', '末行钳制');
    peak.disconnect();
    dispose(ctx);
  });

  H.test('T19 鼠标点击：点行选中、点三角展开折叠，身份不串', function () {
    const ctx = createTree(32, 32);
    ctx.model.expand('g0');
    ctx.tree.render();

    const itemEl = domMountedRows(ctx.tree).filter(function (el) {
      return el.getAttribute('data-biz-id') === 'g0/i5';
    })[0];
    itemEl.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    H.eq(ctx.model.selectedId, 'g0/i5');

    const groupEl = domMountedRows(ctx.tree).filter(function (el) {
      return el.getAttribute('data-biz-id') === 'g3';
    })[0];
    const caret = groupEl.querySelector('.vt-caret');
    caret.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    H.ok(ctx.model.isExpanded('g3'), '点三角应展开分组');
    H.eq(ctx.model.selectedId, 'g3', '点三角同时选中该分组');
    caret.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    H.ok(!ctx.model.isExpanded('g3'), '再次点三角应折叠');
    dispose(ctx);
  });

  window.TreeTestsReady = true;
})();
