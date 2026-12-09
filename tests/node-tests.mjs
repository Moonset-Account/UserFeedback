// Node 侧测试：使用合成测宽函数（不依赖浏览器），验证
//   1. 字素切分；
//   2. 二分探测次数预算（37 -> 含尾标 7、24 -> 6）；
//   3. 二分结果与逐字素穷举在所有宽度下完全一致；
//   4. 恰好放下 / 再窄 1px / 乱序混排三类边界；
//   5. 尾标、空前缀、零宽、平台宽度等边角。
// 运行：node tests/node-tests.mjs

import assert from 'node:assert/strict';
import { segmentGraphemes } from '../src/grapheme.js';
import { truncateLabel, binaryBudget } from '../src/truncate.js';
import {
  SAMPLE_37,
  SAMPLE_24,
  allSampleVariants,
  mulberry32,
} from '../src/samples.js';

let passed = 0;
const failures = [];

function test(name, fn) {
  try {
    fn();
    passed += 1;
    console.log(`  ok - ${name}`);
  } catch (err) {
    failures.push({ name, err });
    console.log(`  FAIL - ${name}: ${err.message}`);
  }
}

function group(name, fn) {
  console.log(`\n# ${name}`);
  fn();
}

// ---- 合成测宽：给每个字素簇一个非负宽度，前缀宽度为前缀和，天然单调不减 ----
// 适配 truncateLabel 的 measureWidth 签名（只收 text）。
function monotonicMeasurer(clusters, perCluster) {
  const prefix = [0];
  for (let i = 0; i < clusters.length; i += 1) prefix.push(prefix[i] + perCluster[i]);
  return (text) => {
    const k = segmentGraphemes(text).length;
    return prefix[Math.min(k, prefix.length - 1)] ?? 0;
  };
}

function uniformWidths(n, w) {
  return new Array(n).fill(w);
}

function variableWidths(n, seed) {
  const rand = mulberry32(seed);
  return Array.from({ length: n }, () => 4 + Math.floor(rand() * 21)); // 4..24
}

function plateauWidths(n, seed) {
  const rand = mulberry32(seed);
  return Array.from({ length: n }, () => (rand() < 0.4 ? 0 : 8 + Math.floor(rand() * 8)));
}

function runPair(clusters, columnWidth, suffix, measure) {
  const common = { text: clusters.join(''), columnWidth, suffix, measureWidth: measure };
  const bin = truncateLabel({ ...common, mode: 'binary' });
  const exh = truncateLabel({ ...common, mode: 'exhaustive' });
  return { bin, exh };
}

// ================= 1. 字素切分 =================
group('grapheme segmentation', () => {
  test('组合重音 e 是单个字素簇', () => {
    assert.deepEqual(segmentGraphemes('é'), ['é']);
    assert.deepEqual(segmentGraphemes('éè'), ['é', 'è']);
  });

  test('国旗 regional indicator 对是单个字素簇', () => {
    assert.deepEqual(segmentGraphemes('🇨🇳'), ['🇨🇳']);
    assert.equal(segmentGraphemes('🇨🇳🇯🇵').length, 2);
  });

  test('ZWJ 家庭 emoji 是单个字素簇', () => {
    const family = '👨‍👩‍👧‍👦';
    assert.deepEqual(segmentGraphemes(family), [family]);
  });

  test('肤色修饰不拆开 emoji', () => {
    assert.deepEqual(segmentGraphemes('👋🏽'), ['👋🏽']);
  });

  test('键位帽序列是单个字素簇', () => {
    assert.deepEqual(segmentGraphemes('7️⃣'), ['7️⃣']);
  });

  test('样本长度为 37 / 24，且可往返切分', () => {
    assert.equal(SAMPLE_37.length, 37);
    assert.equal(SAMPLE_24.length, 24);
    assert.deepEqual(segmentGraphemes(SAMPLE_37.join('')), SAMPLE_37);
    assert.deepEqual(segmentGraphemes(SAMPLE_24.join('')), SAMPLE_24);
  });

  test('空串与非字符串安全处理', () => {
    assert.deepEqual(segmentGraphemes(''), []);
    assert.deepEqual(segmentGraphemes(undefined), []);
  });
});

// ================= 2. 探测预算 =================
group('measurement budget (incl. one suffix measurement)', () => {
  test('binaryBudget 等于 ceil(log2(n+1))', () => {
    for (let n = 0; n <= 64; n += 1) {
      const expected = n === 0 ? 0 : Math.ceil(Math.log2(n + 1));
      assert.equal(binaryBudget(n), expected, `n=${n}`);
    }
  });

  test('37 字素：前缀探测 <= 6，含尾标 <= 7', () => {
    const clusters = SAMPLE_37;
    const measure = monotonicMeasurer(clusters, variableWidths(37, 7));
    let maxTotal = 0;
    let maxPrefix = 0;
    for (let w = 0; w <= 700; w += 1) {
      const { bin } = runPair(clusters, w, '…/07', measure);
      maxTotal = Math.max(maxTotal, bin.measurements);
      maxPrefix = Math.max(maxPrefix, bin.prefixMeasurements);
      assert.ok(bin.measurements <= 7, `width=${w} total=${bin.measurements}`);
      assert.ok(bin.prefixMeasurements <= 6, `width=${w} prefix=${bin.prefixMeasurements}`);
    }
    assert.equal(maxTotal, 7);
    assert.equal(maxPrefix, 6);
  });

  test('24 字素：前缀探测 <= 5，含尾标 <= 6', () => {
    const clusters = SAMPLE_24;
    const measure = monotonicMeasurer(clusters, variableWidths(24, 11));
    let maxTotal = 0;
    let maxPrefix = 0;
    for (let w = 0; w <= 500; w += 1) {
      const { bin } = runPair(clusters, w, '…/07', measure);
      maxTotal = Math.max(maxTotal, bin.measurements);
      maxPrefix = Math.max(maxPrefix, bin.prefixMeasurements);
      assert.ok(bin.measurements <= 6, `width=${w} total=${bin.measurements}`);
      assert.ok(bin.prefixMeasurements <= 5, `width=${w} prefix=${bin.prefixMeasurements}`);
    }
    assert.equal(maxTotal, 6);
    assert.equal(maxPrefix, 5);
  });

  test('故事复现：穷举在某个宽度下探测 26 次，而二分仍 <= 7', () => {
    const clusters = SAMPLE_37;
    const widths = uniformWidths(37, 16);
    const measure = monotonicMeasurer(clusters, widths);
    // 均匀宽度：让前 25 个字素放得下、第 26 个放不下 => 穷举探测 26 次前缀。
    const columnWidth = 25 * 16 + 40; // 40px 给尾标
    const { bin, exh } = runPair(clusters, columnWidth, '…/07', measure);
    assert.equal(exh.prefixMeasurements, 26);
    assert.equal(exh.graphemeCount, 25);
    assert.equal(bin.graphemeCount, 25);
    assert.ok(bin.measurements <= 7);
    assert.equal(bin.visible, exh.visible);
  });
});

// ================= 3. 全宽度扫描：二分 == 穷举 =================
group('binary vs exhaustive equivalence over every integer width', () => {
  const profiles = [
    (n) => uniformWidths(n, 16),
    (n) => variableWidths(n, 1),
    (n) => variableWidths(n, 2),
    (n) => plateauWidths(n, 3),
    (n) => new Array(n).fill(0), // 全部零宽
  ];

  for (const variant of allSampleVariants()) {
    for (let p = 0; p < profiles.length; p += 1) {
      test(`${variant.name} / profile-${p}：全宽度可见文本一致`, () => {
        const clusters = variant.clusters;
        const perCluster = profiles[p](clusters.length);
        const measure = monotonicMeasurer(clusters, perCluster);
        const totalMax = clusters.reduce((a, b) => a + b, 0);
        for (let w = 0; w <= totalMax + 80; w += 1) {
          const { bin, exh } = runPair(clusters, w, '…/07', measure);
          assert.equal(bin.visible, exh.visible, `width=${w}`);
          assert.equal(bin.graphemeCount, exh.graphemeCount, `width=${w}`);
          assert.equal(bin.visible.endsWith('…/07'), true);
        }
      });
    }
  }
});

// ================= 4. 边界：恰好放下 / 再窄 1px =================
group('boundary: exact fit vs one pixel narrower', () => {
  test('每个候选前缀的临界点：exact 保留该字素，-1px 退回上一个', () => {
    const clusters = SAMPLE_37;
    const perCluster = variableWidths(37, 99);
    const measure = monotonicMeasurer(clusters, perCluster);
    const suffix = '…/07';
    const suffixWidth = measure(suffix);
    const prefix = [0];
    for (let i = 0; i < clusters.length; i += 1) prefix.push(prefix[i] + perCluster[i]);

    for (let k = 1; k <= clusters.length; k += 1) {
      const exactWidth = suffixWidth + prefix[k]; // 恰好放下 k 个字素
      const atExact = truncateLabel({
        text: clusters.join(''), columnWidth: exactWidth, suffix, measureWidth: measure,
      });
      const oneLess = truncateLabel({
        text: clusters.join(''), columnWidth: exactWidth - 1, suffix, measureWidth: measure,
      });
      assert.equal(atExact.graphemeCount, k, `exact k=${k}`);
      assert.equal(oneLess.graphemeCount, k - 1, `one-less k=${k}`);
      assert.equal(atExact.visible, clusters.slice(0, k).join('') + suffix);
      assert.equal(oneLess.visible, clusters.slice(0, k - 1).join('') + suffix);
      // 二分预算在边界上同样成立
      assert.ok(atExact.measurements <= 7);
      assert.ok(oneLess.measurements <= 7);
    }
  });

  test('等宽 16px 场景（贴近题面）下逐像素扫描边界', () => {
    const clusters = SAMPLE_24;
    const measure = monotonicMeasurer(clusters, uniformWidths(24, 16));
    const suffix = '…/07';
    const suffixWidth = measure(suffix);
    for (let k = 0; k <= 24; k += 1) {
      const exact = suffixWidth + k * 16;
      const a = truncateLabel({ text: clusters.join(''), columnWidth: exact, suffix, measureWidth: measure });
      const b = truncateLabel({ text: clusters.join(''), columnWidth: exact - 1, suffix, measureWidth: measure });
      assert.equal(a.graphemeCount, k);
      assert.equal(b.graphemeCount, Math.max(0, k - 1));
    }
  });
});

// ================= 5. 乱序混排 =================
group('shuffled grapheme order', () => {
  test('乱序变体与原序列在相同宽度下都停在完整字素边界，且二分=穷举', () => {
    for (const variant of allSampleVariants()) {
      const clusters = variant.clusters;
      const measure = monotonicMeasurer(clusters, variableWidths(clusters.length, 55));
      for (let w = 0; w <= 600; w += 3) {
        const { bin, exh } = runPair(clusters, w, '…/07', measure);
        assert.equal(bin.visible, exh.visible);
        // 可见前缀必须是字素数组的合法前缀（完整字素）
        assert.ok(clusters.slice(0, bin.graphemeCount).join('') === bin.prefix);
      }
    }
  });
});

// ================= 6. 边角 =================
group('edge cases', () => {
  test('空文本仍输出尾标', () => {
    const r = truncateLabel({
      text: '', columnWidth: 100, suffix: '…/07',
      measureWidth: () => 10,
    });
    assert.equal(r.visible, '…/07');
    assert.equal(r.graphemeCount, 0);
    assert.equal(r.measurements, 1);
  });

  test('栏宽小于尾标宽度：overflow 标记且前缀为空', () => {
    const r = truncateLabel({
      text: SAMPLE_37.join(''), columnWidth: 5, suffix: '…/07',
      measureWidth: (t) => (t === '…/07' ? 30 : t.length * 8),
    });
    assert.equal(r.prefix, '');
    assert.equal(r.visible, '…/07');
    assert.equal(r.overflow, true);
  });

  test('零宽字素簇不会制造伪边界', () => {
    const clusters = ['a', 'b', 'c'];
    const measure = monotonicMeasurer(clusters, [10, 0, 10]);
    const r = truncateLabel({
      text: 'abc', columnWidth: 10 + 8, suffix: '…/07', measureWidth: measure,
    });
    // b 零宽，放下 a 时 b 也必然能放下 => 至少 2 个
    assert.ok(r.graphemeCount >= 2);
    const r2 = truncateLabel({
      text: 'abc', columnWidth: 9 + 8, suffix: '…/07', measureWidth: measure,
    });
    assert.equal(r2.graphemeCount, 0);
  });

  test('自定义尾标与默认尾标', () => {
    const measure = monotonicMeasurer(SAMPLE_24, uniformWidths(24, 16));
    const r = truncateLabel({
      text: SAMPLE_24.join(''), columnWidth: 200, suffix: '>>', measureWidth: measure,
    });
    assert.ok(r.visible.endsWith('>>'));
  });

  test('非法入参抛错', () => {
    assert.throws(() => truncateLabel({ text: 'a', columnWidth: 10 }), TypeError);
    assert.throws(() => truncateLabel({
      text: 'a', columnWidth: -1, measureWidth: () => 0,
    }), RangeError);
  });
});

// ================= 汇总 =================
console.log(`\n${'='.repeat(60)}`);
if (failures.length) {
  console.log(`FAILED: ${failures.length} / ${passed + failures.length}`);
  for (const f of failures) console.log(`- ${f.name}: ${f.err.stack}`);
  process.exit(1);
} else {
  console.log(`ALL PASS: ${passed} tests`);
}
