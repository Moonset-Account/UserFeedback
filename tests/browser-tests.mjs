// 浏览器端真实测试：Canvas measureText + 16px 等宽字体栈。
// 作为 ES module 在 tests/browser-tests.html 中加载，结果渲染到页面，
// 并把机器可读汇总挂到 window.__TEST_RESULT__（便于 headless 抓取）。

import { segmentGraphemes } from '../src/grapheme.js';
import { truncateLabel, binaryBudget } from '../src/truncate.js';
import { canvasMeasure, FONT_STACK } from '../src/measurer-browser.js';
import { allSampleVariants } from '../src/samples.js';

const results = [];
function check(name, fn) {
  try {
    fn();
    results.push({ name, ok: true });
  } catch (err) {
    results.push({ name, ok: false, message: String(err && err.message || err) });
  }
}
function assert(cond, msg) {
  if (!cond) throw new Error(msg || 'assertion failed');
}
function assertEq(a, b, msg) {
  if (a !== b) throw new Error(`${msg || 'not equal'}: got ${JSON.stringify(a)}, want ${JSON.stringify(b)}`);
}

const SUFFIX = '…/07';

function run() {
  // 0. 环境自检
  check('Intl.Segmenter 可用', () => {
    assert(typeof Intl !== 'undefined' && typeof Intl.Segmenter === 'function');
  });
  check('字体已应用 16px 等宽栈', () => {
    assert(FONT_STACK.startsWith('16px '));
  });

  // 1. 真实测宽的单调性自检（所有字素前缀宽度非递减）
  const variants = allSampleVariants();
  for (const v of variants) {
    check(`单调自检 ${v.name}`, () => {
      let prev = 0;
      for (let k = 1; k <= v.clusters.length; k += 1) {
        const w = canvasMeasure(v.clusters.slice(0, k).join(''));
        assert(w >= prev - 1e-9, `prefix ${k} width ${w} < prev ${prev}`);
        prev = w;
      }
    });
  }

  // 2. 预算：37 -> 总测量 <= 7；24 -> <= 6（全宽度扫描取最大值）
  for (const v of variants) {
    check(`测量预算 ${v.name} (n=${v.clusters.length})`, () => {
      const limit = v.clusters.length === 37 ? 7 : 6;
      const prefixLimit = limit - 1;
      const fullWidth = canvasMeasure(v.clusters.join('')) + canvasMeasure(SUFFIX) + 4;
      let maxTotal = 0;
      let maxPrefix = 0;
      for (let w = 0; w <= Math.ceil(fullWidth); w += 1) {
        const r = truncateLabel({
          text: v.clusters.join(''), columnWidth: w, suffix: SUFFIX,
          measureWidth: canvasMeasure, mode: 'binary',
        });
        maxTotal = Math.max(maxTotal, r.measurements);
        maxPrefix = Math.max(maxPrefix, r.prefixMeasurements);
        assert(r.measurements <= limit, `width=${w} measurements=${r.measurements} > ${limit}`);
        assert(r.prefixMeasurements <= prefixLimit);
        assert(r.visible.endsWith(SUFFIX));
      }
      assertEq(maxTotal, limit, 'worst-case total should reach the budget');
      assertEq(maxPrefix, prefixLimit, 'worst-case prefix probes');
    });
  }

  // 3. 二分 vs 穷举：逐像素扫描，可见文本必须完全相同
  for (const v of variants) {
    check(`二分=穷举 ${v.name} 逐像素`, () => {
      const fullWidth = canvasMeasure(v.clusters.join('')) + canvasMeasure(SUFFIX) + 2;
      for (let w = 0; w <= Math.ceil(fullWidth); w += 1) {
        const common = {
          text: v.clusters.join(''), columnWidth: w, suffix: SUFFIX, measureWidth: canvasMeasure,
        };
        const bin = truncateLabel({ ...common, mode: 'binary' });
        const exh = truncateLabel({ ...common, mode: 'exhaustive' });
        assertEq(bin.visible, exh.visible, `width=${w}`);
        assertEq(bin.graphemeCount, exh.graphemeCount, `width=${w} count`);
        // 前缀必须由完整字素簇拼成
        assertEq(bin.prefix, v.clusters.slice(0, bin.graphemeCount).join(''), `width=${w} cluster boundary`);
      }
    });
  }

  // 4. 边界：每个候选前缀“恰好放下”与“再窄 1px”。
  //    若第 k 个字素严格变宽，再窄 1px 必须退回 k-1；
  //    若宽度与前一前缀相等（亚像素/零宽平台），则要求退回“上一个更窄的完整前缀”，
  //    且两种算法给出的字素数一致。
  for (const v of variants) {
    check(`恰好放下/再窄1px ${v.name}`, () => {
      const suffixWidth = canvasMeasure(SUFFIX);
      const prefixWidths = [0];
      for (let k = 1; k <= v.clusters.length; k += 1) {
        prefixWidths.push(canvasMeasure(v.clusters.slice(0, k).join('')));
      }
      for (let k = 1; k <= v.clusters.length; k += 1) {
        const prefixK = v.clusters.slice(0, k).join('');
        const exact = suffixWidth + prefixWidths[k];
        const atExact = truncateLabel({
          text: v.clusters.join(''), columnWidth: exact, suffix: SUFFIX, measureWidth: canvasMeasure,
        });
        const oneNarrow = truncateLabel({
          text: v.clusters.join(''), columnWidth: exact - 1, suffix: SUFFIX, measureWidth: canvasMeasure,
        });
        const oneNarrowRef = truncateLabel({
          text: v.clusters.join(''), columnWidth: exact - 1, suffix: SUFFIX, measureWidth: canvasMeasure,
          mode: 'exhaustive',
        });

        // 恰好放下时，k 一定可行 => 结果至少保留 k 个完整字素
        assert(atExact.graphemeCount >= k, `exact-fit k=${k} got ${atExact.graphemeCount}`);
        assertEq(atExact.visible, v.clusters.slice(0, atExact.graphemeCount).join('') + SUFFIX);

        if (prefixWidths[k] > prefixWidths[k - 1]) {
          // 严格变宽：再窄 1px 必须恰好退回 k-1
          assertEq(oneNarrow.graphemeCount, k - 1, `strict-width one-px-narrower k=${k}`);
        } else {
          // 等宽平台：退回到上一个严格更窄的完整前缀 j（j < k）
          let j = k - 1;
          while (j > 0 && prefixWidths[j] === prefixWidths[k]) j -= 1;
          assertEq(oneNarrow.graphemeCount, j, `plateau one-px-narrower k=${k}`);
        }
        // 任何情况下二分必须与穷举一致
        assertEq(oneNarrow.graphemeCount, oneNarrowRef.graphemeCount, `binary=exhaustive at k=${k}`);
        assertEq(oneNarrow.visible, oneNarrowRef.visible);
      }
    });
  }

  // 5. 实际 DOM 渲染：容器内文本不溢出、尾标在盒内、截断点与算法一致
  check('DOM 渲染不溢出且尾标可见', () => {
    const host = document.getElementById('dom-render-host');
    host.innerHTML = '';
    const v = variants[0];
    const suffixWidth = canvasMeasure(SUFFIX);
    const prefixWidths = [0];
    for (let k = 1; k <= v.clusters.length; k += 1) {
      prefixWidths.push(canvasMeasure(v.clusters.slice(0, k).join('')));
    }
    // 在 0..n 的每个字素临界宽度上各渲染一次
    for (let k = 0; k <= v.clusters.length; k += 1) {
      const width = suffixWidth + (k === 0 ? 2 : prefixWidths[k]);
      const r = truncateLabel({
        text: v.clusters.join(''), columnWidth: width, suffix: SUFFIX, measureWidth: canvasMeasure,
      });
      // 临界宽度下 k 必然可行（等宽平台时可能装得更多）
      assert(r.graphemeCount >= k, `algorithm count at k=${k}`);

      const box = document.createElement('div');
      box.className = 'specimen-box';
      box.style.width = `${width}px`;
      box.textContent = r.visible;
      host.appendChild(box);

      assert(box.textContent.endsWith(SUFFIX), `suffix visible at k=${k}`);
      // 渲染内容不得超出盒宽（留 0.5px 亚像素容差）
      assert(
        box.scrollWidth <= box.clientWidth + 0.5,
        `overflow at k=${k}: scrollWidth=${box.scrollWidth} clientWidth=${box.clientWidth}`,
      );
      // 再窄 1px：严格变宽则少一个完整字素；等宽平台则与穷举一致
      if (k > 0) {
        const r2 = truncateLabel({
          text: v.clusters.join(''), columnWidth: width - 1, suffix: SUFFIX, measureWidth: canvasMeasure,
        });
        const r2ref = truncateLabel({
          text: v.clusters.join(''), columnWidth: width - 1, suffix: SUFFIX, measureWidth: canvasMeasure,
          mode: 'exhaustive',
        });
        if (prefixWidths[k] > prefixWidths[k - 1]) {
          assertEq(r2.graphemeCount, k - 1, `one-px-narrower count at k=${k}`);
        }
        assertEq(r2.graphemeCount, r2ref.graphemeCount, `one-px binary=exhaustive at k=${k}`);
      }
    }
  });

  // 6. 故事复现：穷举 26 次 vs 二分 <= 7（真实测宽下找一个 25/26 临界宽度）
  check('故事复现：穷举高探测次数，二分仍在预算内', () => {
    const v = variants[0];
    const suffixWidth = canvasMeasure(SUFFIX);
    const w25 = suffixWidth + canvasMeasure(v.clusters.slice(0, 25).join(''));
    const w26 = suffixWidth + canvasMeasure(v.clusters.slice(0, 26).join(''));
    // 取两临界之间的宽度，使穷举恰好试到第 26 个候选才失败
    const mid = (w25 + w26) / 2;
    const common = { text: v.clusters.join(''), columnWidth: mid, suffix: SUFFIX, measureWidth: canvasMeasure };
    const exh = truncateLabel({ ...common, mode: 'exhaustive' });
    const bin = truncateLabel({ ...common, mode: 'binary' });
    assertEq(exh.graphemeCount, 25, 'exhaustive stops at 25');
    assertEq(exh.prefixMeasurements, 26, 'exhaustive probes 26 prefixes');
    assertEq(bin.graphemeCount, 25, 'binary stops at 25');
    assert(bin.measurements <= 7, `binary total ${bin.measurements}`);
    assertEq(bin.visible, exh.visible);
  });

  // 汇总
  const passed = results.filter((r) => r.ok).length;
  const failed = results.length - passed;
  const summary = {
    font: FONT_STACK,
    userAgent: navigator.userAgent,
    total: results.length,
    passed,
    failed,
    results,
    timestamp: new Date().toISOString(),
  };
  window.__TEST_RESULT__ = summary;
  render(summary);
}

function render(summary) {
  const root = document.getElementById('results');
  const head = document.createElement('div');
  head.className = summary.failed === 0 ? 'summary pass' : 'summary fail';
  head.textContent = `${summary.failed === 0 ? 'ALL PASS' : 'FAILED'} — ${summary.passed}/${summary.total}`;
  root.appendChild(head);

  const meta = document.createElement('pre');
  meta.className = 'meta';
  meta.textContent = `font: ${summary.font}\nua:   ${summary.userAgent}`;
  root.appendChild(meta);

  const ul = document.createElement('ul');
  for (const r of summary.results) {
    const li = document.createElement('li');
    li.className = r.ok ? 'ok' : 'fail';
    li.textContent = `${r.ok ? 'ok  ' : 'FAIL'} ${r.name}${r.ok ? '' : ` — ${r.message}`}`;
    ul.appendChild(li);
  }
  root.appendChild(ul);
}

export { run };
