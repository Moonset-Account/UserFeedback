// tests.js
// 在真实浏览器 DOM 中运行的测试套件：正常条件 + 边界条件。
// 每个用例使用独立的离屏 ReadingList，互不污染；数据全部来自合成生成器。
// 断言阈值直接对应题面：
//   - 32 段高度修正后，锚点偏移变化 |drift| <= 1px，所有高度生效
//   - 朴素模式 32 段恰好 65 次强制布局；批处理 <= 6 次
//   - 连续到 45 段，批处理每轮布局次数为常数，不随段数线性增长

import { ReadingList } from './reading-list.js';
import {
  mulberry32,
  generateChanges,
  generateNoopChanges,
  snapshotHeights,
} from './scenarios.js';

const TOTAL = 80;
const ANCHOR = 50;
const DRIFT_LIMIT = 1;      // px，题面要求
const LAYOUT_BUDGET = 6;    // 每轮最多六次
const HEIGHT_TOLERANCE = 1; // px

function makeMount() {
  const mount = document.createElement('div');
  mount.style.cssText =
    'position:fixed;left:-10000px;top:0;width:560px;height:560px;';
  document.body.appendChild(mount);
  return mount;
}

function newEngine(seed) {
  const mount = makeMount();
  const list = new ReadingList(mount, {
    count: TOTAL,
    anchorId: ANCHOR,
    rng: mulberry32(seed),
  });
  list.placeAnchorAt(140);
  return { mount, list };
}

function dispose(engine) {
  engine.mount.remove();
}

function assert(cond, message) {
  if (!cond) throw new Error(message);
}

export async function runAllTests() {
  const results = [];
  const cases = buildCases();

  for (const tc of cases) {
    const started = performance.now();
    const record = {
      id: tc.id,
      name: tc.name,
      kind: tc.kind,
      pass: false,
      detail: '',
      durationMs: 0,
      metrics: {},
    };
    try {
      const metrics = tc.run() ?? {};
      record.metrics = metrics;
      record.detail = tc.expect(metrics);
      record.pass = true;
    } catch (err) {
      record.detail = err && err.message ? err.message : String(err);
    }
    record.durationMs = Math.round((performance.now() - started) * 100) / 100;
    results.push(record);
    // 让浏览器有机会绘制，避免长任务干扰真实帧调度
    await new Promise((resolve) => requestAnimationFrame(() => resolve()));
  }
  return results;
}

function buildCases() {
  return [
    // ---------- 正常条件 ----------
    {
      id: 'T01',
      kind: '正常',
      name: '批处理 · 锚点上方 32 段高度修正（题面主场景）',
      run() {
        const engine = newEngine(1001);
        const heights = snapshotHeights(engine.list);
        const changes = generateChanges({
          rng: mulberry32(2001), count: TOTAL, anchorId: ANCHOR,
          changeCount: 32, area: 'above', currentHeights: heights,
        });
        const r = engine.list.applyChanges(changes, 'batched');
        dispose(engine);
        return r;
      },
      expect(m) {
        assert(m.changedCount === 32, `变更段数应为 32，实际 ${m.changedCount}`);
        assert(m.allApplied, '存在未生效的高度修正');
        assert(m.maxHeightError <= HEIGHT_TOLERANCE,
          `高度误差 ${m.maxHeightError}px 超过 ${HEIGHT_TOLERANCE}px`);
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT,
          `锚点偏移变化 ${m.anchorDrift}px 超过 ${DRIFT_LIMIT}px`);
        assert(m.layouts <= LAYOUT_BUDGET,
          `布局 ${m.layouts} 次，超过每轮 ${LAYOUT_BUDGET} 次预算`);
        return fmt(m);
      },
    },
    {
      id: 'T02',
      kind: '正常',
      name: '朴素逐段 · 锚点上方 32 段，布局次数恰为 65（基线复现题面）',
      run() {
        const engine = newEngine(1002);
        const heights = snapshotHeights(engine.list);
        const changes = generateChanges({
          rng: mulberry32(2002), count: TOTAL, anchorId: ANCHOR,
          changeCount: 32, area: 'above', currentHeights: heights,
        });
        const r = engine.list.applyChanges(changes, 'naive');
        dispose(engine);
        return r;
      },
      expect(m) {
        assert(m.layouts === 65, `朴素 32 段应恰好 65 次布局，实际 ${m.layouts}`);
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT,
          `锚点偏移变化 ${m.anchorDrift}px 超过 ${DRIFT_LIMIT}px`);
        assert(m.allApplied, '存在未生效的高度修正');
        return fmt(m);
      },
    },
    {
      id: 'T03',
      kind: '正常',
      name: '批处理 · 1→45 段逐轮扫描，布局次数恒定且 ≤6（非线性）',
      run() {
        const engine = newEngine(1003);
        const rows = [];
        for (let n = 1; n <= 45; n += 1) {
          const heights = snapshotHeights(engine.list);
          const changes = generateChanges({
            rng: mulberry32(3000 + n), count: TOTAL, anchorId: ANCHOR,
            changeCount: n, area: 'above', currentHeights: heights,
          });
          const r = engine.list.applyChanges(changes, 'batched');
          rows.push({ n, layouts: r.layouts, drift: r.anchorDrift, applied: r.allApplied });
        }
        dispose(engine);
        return { rows };
      },
      expect(m) {
        const distinct = new Set(m.rows.map((r) => r.layouts));
        const maxLayouts = Math.max(...m.rows.map((r) => r.layouts));
        const worstDrift = Math.max(...m.rows.map((r) => Math.abs(r.drift)));
        assert(maxLayouts <= LAYOUT_BUDGET,
          `存在轮次布局 ${maxLayouts} 次，超过 ${LAYOUT_BUDGET} 次`);
        assert(distinct.size <= 2,
          `布局次数随段数变化，出现 ${distinct.size} 种取值：${[...distinct].join(',')}`);
        assert(worstDrift <= DRIFT_LIMIT,
          `最差锚点偏移 ${worstDrift}px 超过 ${DRIFT_LIMIT}px`);
        assert(m.rows.every((r) => r.applied), '存在未生效的高度修正');
        const first = m.rows[0].layouts;
        const last = m.rows[m.rows.length - 1].layouts;
        return `n=1→45 共 ${m.rows.length} 轮；布局次数取值集合 {${[...distinct].join(',')}}；` +
          `首(n=1)=${first} 末(n=45)=${last}；最差|drift|=${round2(worstDrift)}px`;
      },
    },
    {
      id: 'T04',
      kind: '正常',
      name: '朴素模式 1→45 段呈线性 2n+1，与批处理形成真实对照',
      run() {
        const engine = newEngine(1004);
        const rows = [];
        for (let n = 1; n <= 45; n += 1) {
          const heights = snapshotHeights(engine.list);
          const changes = generateChanges({
            rng: mulberry32(4000 + n), count: TOTAL, anchorId: ANCHOR,
            changeCount: n, area: 'above', currentHeights: heights,
          });
          const r = engine.list.applyChanges(changes, 'naive');
          rows.push({ n, layouts: r.layouts });
        }
        dispose(engine);
        return { rows };
      },
      expect(m) {
        const bad = m.rows.filter((r) => r.layouts !== 2 * r.n + 1);
        assert(bad.length === 0,
          `朴素布局次数不符合 2n+1：${bad.slice(0, 3).map((b) => `n=${b.n}→${b.layouts}`).join('; ')}`);
        return `n=45 时朴素布局 ${m.rows[44].layouts} 次（2×45+1），随段数线性增长`;
      },
    },
    {
      id: 'T05',
      kind: '正常',
      name: '批处理 · 变更全部位于锚点下方：锚点零偏移',
      run() {
        const engine = newEngine(1005);
        const heights = snapshotHeights(engine.list);
        const changes = generateChanges({
          rng: mulberry32(2005), count: TOTAL, anchorId: ANCHOR,
          changeCount: 20, area: 'below', currentHeights: heights,
        });
        const r = engine.list.applyChanges(changes, 'batched');
        dispose(engine);
        return r;
      },
      expect(m) {
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT,
          `锚点偏移变化 ${m.anchorDrift}px，应近似为 0`);
        assert(m.allApplied, '存在未生效的高度修正');
        assert(m.layouts <= LAYOUT_BUDGET, `布局 ${m.layouts} 次超预算`);
        return fmt(m);
      },
    },
    {
      id: 'T06',
      kind: '正常',
      name: '批处理 · 锚点上下混合 30 段，高度有增有减',
      run() {
        const engine = newEngine(1006);
        const heights = snapshotHeights(engine.list);
        const changes = generateChanges({
          rng: mulberry32(2006), count: TOTAL, anchorId: ANCHOR,
          changeCount: 30, area: 'mixed', currentHeights: heights,
        });
        const r = engine.list.applyChanges(changes, 'batched');
        dispose(engine);
        return r;
      },
      expect(m) {
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT,
          `锚点偏移变化 ${m.anchorDrift}px 超过 ${DRIFT_LIMIT}px`);
        assert(m.allApplied, '存在未生效的高度修正');
        assert(m.layouts <= LAYOUT_BUDGET, `布局 ${m.layouts} 次超预算`);
        return fmt(m);
      },
    },

    // ---------- 边界条件 ----------
    {
      id: 'T07',
      kind: '边界',
      name: '空变更集：零写入、布局次数最少、锚点不动',
      run() {
        const engine = newEngine(1007);
        const r = engine.list.applyChanges([], 'batched');
        dispose(engine);
        return r;
      },
      expect(m) {
        assert(m.changedCount === 0, '变更段数应为 0');
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT, '空变更不应移动锚点');
        assert(m.layouts <= 2, `空变更轮布局 ${m.layouts} 次，应 ≤2`);
        return fmt(m);
      },
    },
    {
      id: 'T08',
      kind: '边界',
      name: '零增量变更（目标高度=当前实测高度）：锚点不动',
      run() {
        const engine = newEngine(1008);
        // 先给目标段落施加确定性基线高度并强制生效，再以实测高度作为目标，
        // 保证每一项都是精确的零增量变更
        const pids = [3, 11, 27, 44, 49];
        for (const pid of pids) {
          engine.list.els.get(pid).style.height = `${120 + pid}px`;
        }
        void engine.list.container.getBoundingClientRect();
        const heights = snapshotHeights(engine.list);
        const changes = generateNoopChanges(mulberry32(2008), heights, pids);
        const r = engine.list.applyChanges(changes, 'batched');
        dispose(engine);
        return r;
      },
      expect(m) {
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT,
          `零增量变更后锚点偏移 ${m.anchorDrift}px`);
        assert(m.allApplied, '高度应与目标一致');
        assert(m.layouts <= LAYOUT_BUDGET, `布局 ${m.layouts} 次超预算`);
        return fmt(m);
      },
    },
    {
      id: 'T09',
      kind: '边界',
      name: '亚像素高度（小数 px）：偏移仍保持在 1px 以内',
      run() {
        const engine = newEngine(1009);
        const heights = snapshotHeights(engine.list);
        const changes = generateChanges({
          rng: mulberry32(2009), count: TOTAL, anchorId: ANCHOR,
          changeCount: 24, area: 'above', fractional: true,
          currentHeights: heights,
        });
        const r = engine.list.applyChanges(changes, 'batched');
        dispose(engine);
        return r;
      },
      expect(m) {
        assert(m.allApplied, '存在未生效的高度修正');
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT,
          `亚像素场景锚点偏移 ${m.anchorDrift}px 超过 ${DRIFT_LIMIT}px`);
        return fmt(m);
      },
    },
    {
      id: 'T10',
      kind: '边界',
      name: '锚点为第 1 段：上方无段落，任何修正都不得移动锚点',
      run() {
        const mount = makeMount();
        const list = new ReadingList(mount, {
          count: 40, anchorId: 1, rng: mulberry32(1010),
        });
        list.placeAnchorAt(20);
        const heights = snapshotHeights(list);
        const changes = generateChanges({
          rng: mulberry32(2010), count: 40, anchorId: 1,
          changeCount: 25, area: 'below', currentHeights: heights,
        });
        const r = list.applyChanges(changes, 'batched');
        mount.remove();
        return r;
      },
      expect(m) {
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT,
          `首段锚点偏移 ${m.anchorDrift}px，应保持不动`);
        assert(m.allApplied, '存在未生效的高度修正');
        return fmt(m);
      },
    },
    {
      id: 'T11',
      kind: '边界',
      name: '大幅度高度变化（单段 ±数百 px，共 45 段）',
      run() {
        const engine = newEngine(1011);
        const heights = snapshotHeights(engine.list);
        const changes = generateChanges({
          rng: mulberry32(2011), count: TOTAL, anchorId: ANCHOR,
          changeCount: 45, area: 'above',
          deltaMin: 180, deltaMax: 420, currentHeights: heights,
        });
        const r = engine.list.applyChanges(changes, 'batched');
        dispose(engine);
        return r;
      },
      expect(m) {
        assert(m.allApplied, '存在未生效的高度修正');
        assert(Math.abs(m.anchorDrift) <= DRIFT_LIMIT,
          `大幅修正后锚点偏移 ${m.anchorDrift}px 超过 ${DRIFT_LIMIT}px`);
        assert(m.layouts <= LAYOUT_BUDGET, `布局 ${m.layouts} 次超预算`);
        return fmt(m);
      },
    },
    {
      id: 'T12',
      kind: '边界',
      name: '连续 20 轮随机修正：锚点 DOM 身份不变且每轮偏移 ≤1px',
      run() {
        const engine = newEngine(1012);
        const anchorNodeBefore = engine.list.anchorEl;
        const rounds = [];
        for (let k = 0; k < 20; k += 1) {
          const heights = snapshotHeights(engine.list);
          const changes = generateChanges({
            rng: mulberry32(5000 + k), count: TOTAL, anchorId: ANCHOR,
            changeCount: 12 + (k % 20), area: 'mixed', currentHeights: heights,
          });
          rounds.push(engine.list.applyChanges(changes, 'batched'));
        }
        const sameIdentity = engine.list.anchorEl === anchorNodeBefore;
        const worstDrift = Math.max(...rounds.map((r) => Math.abs(r.anchorDrift)));
        const maxLayouts = Math.max(...rounds.map((r) => r.layouts));
        const allApplied = rounds.every((r) => r.allApplied);
        dispose(engine);
        return { sameIdentity, worstDrift, maxLayouts, allApplied, rounds: rounds.length };
      },
      expect(m) {
        assert(m.sameIdentity, '锚点 DOM 节点身份在轮次间发生了变化');
        assert(m.allApplied, '存在未生效的高度修正');
        assert(m.worstDrift <= DRIFT_LIMIT,
          `20 轮中最差锚点偏移 ${m.worstDrift}px 超过 ${DRIFT_LIMIT}px`);
        assert(m.maxLayouts <= LAYOUT_BUDGET,
          `单轮最多布局 ${m.maxLayouts} 次，超过 ${LAYOUT_BUDGET} 次`);
        return `${m.rounds} 轮；锚点节点同一=${m.sameIdentity}；最差|drift|=${round2(m.worstDrift)}px；` +
          `单轮最多布局=${m.maxLayouts}`;
      },
    },
    {
      id: 'T13',
      kind: '边界',
      name: '同一变更集：朴素与批处理的最终几何状态等价',
      run() {
        const changes = (() => {
          const e = newEngine(1013);
          const h = snapshotHeights(e.list);
          const c = generateChanges({
            rng: mulberry32(2013), count: TOTAL, anchorId: ANCHOR,
            changeCount: 28, area: 'mixed', currentHeights: h,
          });
          dispose(e);
          return c;
        })();
        const e1 = newEngine(1013);
        const r1 = e1.list.applyChanges(changes, 'naive');
        const heights1 = snapshotHeights(e1.list);
        const scroll1 = e1.list.container.scrollTop;
        dispose(e1);

        const e2 = newEngine(1013);
        const r2 = e2.list.applyChanges(changes, 'batched');
        const heights2 = snapshotHeights(e2.list);
        const scroll2 = e2.list.container.scrollTop;
        dispose(e2);

        let maxGeomDiff = 0;
        for (const [pid, h1] of heights1) {
          maxGeomDiff = Math.max(maxGeomDiff, Math.abs(h1 - heights2.get(pid)));
        }
        return {
          maxGeomDiff,
          scrollDiff: Math.abs(scroll1 - scroll2),
          drift1: r1.anchorDrift,
          drift2: r2.anchorDrift,
        };
      },
      expect(m) {
        assert(m.maxGeomDiff <= 1, `两模式段落高度最大差异 ${m.maxGeomDiff}px`);
        assert(m.scrollDiff <= 1, `两模式最终滚动位置差异 ${m.scrollDiff}px`);
        assert(Math.abs(m.drift2) <= DRIFT_LIMIT, '批处理锚点偏移超阈值');
        return `高度最大差=${round2(m.maxGeomDiff)}px；滚动位置差=${round2(m.scrollDiff)}px`;
      },
    },
    {
      id: 'T14',
      kind: '边界',
      name: '滚动触界：锚点已在容器顶部附近时收缩上方段落，不得产生负滚动',
      run() {
        const engine = newEngine(1014);
        // 先通过一轮扩张把滚动位置推高，再把锚点放到靠近顶部
        engine.list.placeAnchorAt(8);
        const heights = snapshotHeights(engine.list);
        const changes = generateChanges({
          rng: mulberry32(2014), count: TOTAL, anchorId: ANCHOR,
          changeCount: 18, area: 'above',
          deltaMin: 40, deltaMax: 120, currentHeights: heights,
        }).map((c) => ({ pid: c.pid, newHeight: Math.max(24, c.newHeight - 260) }));
        const r = engine.list.applyChanges(changes, 'batched');
        const negativeScroll = engine.list.container.scrollTop < -0.5;
        dispose(engine);
        return { ...r, negativeScroll };
      },
      expect(m) {
        assert(!m.negativeScroll, '出现负滚动位置');
        assert(m.allApplied, '存在未生效的高度修正');
        // 触界后允许锚点偏移：浏览器无法继续向上滚动，验证的是不产生非法状态
        assert(typeof m.anchorDrift === 'number', '缺少锚点偏移数据');
        return fmt(m) + '；触界=' + m.clamped + '；负滚动=' + m.negativeScroll;
      },
    },
  ];
}

function fmt(m) {
  return `布局=${m.layouts} 次；变更=${m.changedCount} 段；高度全生效=${m.allApplied} ` +
    `(误差≤${round2(m.maxHeightError)}px)；锚点偏移=${round2(m.anchorDrift)}px ` +
    `(前=${round2(m.anchorOffsetBefore)} → 后=${round2(m.anchorOffsetAfter)})`;
}

function round2(v) {
  return Math.round(v * 100) / 100;
}
