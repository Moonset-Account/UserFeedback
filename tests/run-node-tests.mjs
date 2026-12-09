// run-node-tests.mjs — 零依赖 Node 测试（Node >= 16，仅用内置 assert/fs）
// 运行：node tests/run-node-tests.mjs   （或 npm test）
//
// 覆盖：
//   A. 题面夹具：45 组批注、30 已批准 / 15 内部、标记分布、署名完整性
//   B. 导出字节最小化：标记零出现、仅含已批准组、强调/段落顺序/署名原样保留、确定性
//   C. 打印前后核验流程（注入打印桩，含打印抛错边界）
//   D. 边界条件：空批注、单组、污染数据 fail-closed、字节编码、全批准、旧版整页序列化回归对照
//   E. 静态壳层与源码标记基数（屏幕源侧 20 个标记 vs 导出 0）
//   F. 性能：45 组真实构建 + 5000 组压力构建与扫描

import assert from 'node:assert/strict';
import { readFileSync, existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { performance } from 'node:perf_hooks';

import {
  DOCUMENT_MODEL,
  ANNOTATIONS,
  BODY_PARAGRAPHS,
  BODY_SIGNATURES,
  INTERNAL_SUPPLEMENT,
  collectPrivateSourceText,
} from '../js/data.js';
import {
  scanOutboundBytes,
  assertPublicBytesClean,
  PRIVATE_MARKER_RE,
  PRIVATE_LABEL,
} from '../js/markers.js';
import {
  buildPublicPrintHtml,
  runPrintByteChecks,
  renderInlineRuns,
} from '../js/export-core.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const readRoot = (rel) => readFileSync(path.join(ROOT, rel), 'utf8');
const freshMarkerMatches = (text) => text.match(new RegExp(PRIVATE_MARKER_RE.source, 'g')) ?? [];

// ---------- 迷你测试框架（注册后由 run() 顺序执行） ----------
const suites = [];
let currentSuite = null;
function describe(name, fn) {
  currentSuite = { name, tests: [] };
  suites.push(currentSuite);
  fn();
  currentSuite = null;
}
function test(name, fn) {
  currentSuite.tests.push({ name, fn });
}

// ================= A. 题面夹具 =================
describe('A. 题面夹具：45 组批注与状态分布', () => {
  test('A1 批注组总数恰好为 45（题面 32 → 45）', () => {
    assert.equal(ANNOTATIONS.length, 45);
    assert.equal(DOCUMENT_MODEL.annotations.length, 45);
  });

  test('A2 组 ID 为 A-001…A-045，唯一且连续有序', () => {
    const ids = ANNOTATIONS.map((g) => g.id);
    const expected = Array.from({ length: 45 }, (_, i) => `A-${String(i + 1).padStart(3, '0')}`);
    assert.deepEqual(ids, expected);
    assert.equal(new Set(ids).size, 45);
  });

  test('A3 状态分布：30 组已批准、15 组内部审阅', () => {
    const approved = ANNOTATIONS.filter((g) => g.status === 'approved');
    const internal = ANNOTATIONS.filter((g) => g.status === 'internal');
    assert.equal(approved.length, 30);
    assert.equal(internal.length, 15);
    const internalIds = internal.map((g) => g.id);
    const expectedInternal = Array.from({ length: 15 }, (_, k) => `A-${String((k + 1) * 3).padStart(3, '0')}`);
    assert.deepEqual(internalIds, expectedInternal);
  });

  test('A4 每个内部组恰好携带 1 个标准私密标记；批准组不带标记', () => {
    for (const g of ANNOTATIONS) {
      const markerHits = g.privateMarker ? freshMarkerMatches(g.privateMarker) : [];
      if (g.status === 'internal') {
        assert.equal(markerHits.length, 1, `${g.id} 应有 1 个完整标记`);
        assert.ok(g.privateMarker.includes(PRIVATE_LABEL));
        assert.equal(g.privateMarker, `[[私密标记:PRIV-20261108-${String(Number(g.id.slice(2)) / 3).padStart(4, '0')}]]`);
      } else {
        assert.equal(g.privateMarker, null, `${g.id} 批准组不应有 privateMarker 字段值`);
        assert.ok(!g.body.includes(PRIVATE_LABEL), `${g.id} 批准正文不得含标记词面`);
      }
    }
  });

  test('A5 每组都有锚点、正文、署名、角色与时间；署名与作者一致', () => {
    for (const g of ANNOTATIONS) {
      assert.ok(g.anchor.length >= 2, `${g.id} 缺锚点`);
      assert.ok(g.body.length >= 12, `${g.id} 正文过短`);
      assert.ok(g.signature.length >= 2, `${g.id} 缺署名`);
      assert.ok(g.authorRole.length >= 2, `${g.id} 缺角色`);
      assert.match(g.signedAt, /^2026-11-0[78] \d{2}:\d{2}$/);
      assert.equal(g.signature, g.authorName, `${g.id} 署名应与作者姓名一致`);
    }
  });

  test('A6 正文为 5 个有序段落，含 6 处 strong 与 3 处 em 强调', () => {
    assert.equal(BODY_PARAGRAPHS.length, 5);
    assert.deepEqual(BODY_PARAGRAPHS.map((p) => p.id), ['p1', 'p2', 'p3', 'p4', 'p5']);
    const strongCount = BODY_PARAGRAPHS.reduce((n, p) => n + p.runs.filter((r) => r.t === 'strong').length, 0);
    const emCount = BODY_PARAGRAPHS.reduce((n, p) => n + p.runs.filter((r) => r.t === 'em').length, 0);
    assert.equal(strongCount, 6);
    assert.equal(emCount, 3);
    assert.equal(BODY_SIGNATURES.length, 2);
  });

  test('A7 模型源侧私密标记基数为 18（15 批注 + 3 补充区）', () => {
    const sourceText = collectPrivateSourceText(DOCUMENT_MODEL);
    const report = scanOutboundBytes(sourceText);
    assert.equal(report.markerCount, 18);
    assert.equal(report.labelCount, 18);
    assert.equal(INTERNAL_SUPPLEMENT.markers.length, 3);
  });
});

// ================= B. 导出字节最小化 =================
describe('B. 公开导出 HTML 的字节最小化与保真', () => {
  const html = buildPublicPrintHtml(DOCUMENT_MODEL);

  test('B1 导出字节扫描：标准标记 0、“私密标记”词面 0、整体 clean', () => {
    const report = scanOutboundBytes(html);
    assert.equal(report.markerCount, 0);
    assert.equal(report.labelCount, 0);
    assert.equal(report.clean, true);
    const guarded = assertPublicBytesClean(html);
    assert.equal(guarded.clean, true);
  });

  test('B2 导出是完整 HTML 文档且为 UTF-8 可解码字节', () => {
    assert.ok(html.startsWith('<!DOCTYPE html>'));
    assert.ok(html.includes('<html lang="zh-CN">'));
    assert.ok(html.includes('<meta charset="utf-8">'));
    const bytes = new TextEncoder().encode(html);
    const decoded = new TextDecoder('utf-8').decode(bytes);
    assert.equal(decoded, html);
    assert.ok(bytes.length > 5000);
  });

  test('B3 导出恰好包含 30 个已批准组，且不含任何内部组 ID', () => {
    const idHits = html.match(/data-annotation-id="(A-\d{3})"/g) ?? [];
    assert.equal(idHits.length, 30);
    const exportedIds = idHits.map((m) => m.match(/A-\d{3}/)[0]);
    const approvedIds = ANNOTATIONS.filter((g) => g.status === 'approved').map((g) => g.id);
    assert.deepEqual(exportedIds, approvedIds);
    for (const g of ANNOTATIONS.filter((x) => x.status === 'internal')) {
      assert.ok(!html.includes(g.id), `内部组 ${g.id} 不得出现在导出中`);
      assert.ok(!html.includes(g.body), `内部组 ${g.id} 正文不得出现在导出中`);
      assert.ok(!html.includes(g.privateMarker), `内部组 ${g.id} 标记不得出现在导出中`);
    }
  });

  test('B4 导出中不存在模板、脚本、注释与内部通道英文痕迹（不可恢复面）', () => {
    assert.ok(!html.includes('<template'), '不得含 <template>');
    assert.ok(!html.includes('</script>') && !html.includes('<script'), '不得含 script');
    assert.ok(!html.includes('<!--'), '不得含 HTML 注释');
    assert.ok(!/private|internal|template|secret|marker/i.test(html), '不得含内部通道英文词');
    assert.ok(!html.includes('[[私密标记'));
  });

  test('B5 正文强调原样保留：每段渲染 HTML 逐字出现且段落顺序递增', () => {
    let cursor = -1;
    for (const p of BODY_PARAGRAPHS) {
      const expected = renderInlineRuns(p.runs);
      const at = html.indexOf(expected);
      assert.ok(at !== -1, `段落 ${p.id} 的渲染内容未原样出现在导出中`);
      assert.ok(at > cursor, `段落 ${p.id} 顺序被改变`);
      cursor = at;
    }
    assert.equal((html.match(/<strong>/g) ?? []).length, 6);
    assert.equal((html.match(/<\/strong>/g) ?? []).length, 6);
    assert.equal((html.match(/<em>/g) ?? []).length, 3);
    assert.equal((html.match(/<\/em>/g) ?? []).length, 3);
    const order = BODY_PARAGRAPHS.map((p) => html.indexOf(`data-paragraph-id="${p.id}"`));
    assert.deepEqual(order, [...order].sort((a, b) => a - b));
  });

  test('B6 正文已批准署名行逐字保留', () => {
    for (const sig of BODY_SIGNATURES) {
      assert.ok(html.includes(sig.line), `署名行未原样保留：${sig.line}`);
      assert.ok(html.includes(`data-approved-signature="${sig.name}"`));
    }
  });

  test('B7 每组已批准批注的锚点、正文、署名、角色、时间均原样保留', () => {
    for (const g of ANNOTATIONS.filter((x) => x.status === 'approved')) {
      assert.ok(html.includes(g.anchor), `${g.id} 锚点丢失`);
      assert.ok(html.includes(g.body), `${g.id} 正文丢失`);
      assert.ok(html.includes(`署名：${g.signature}`), `${g.id} 署名丢失`);
      assert.ok(html.includes(g.authorRole), `${g.id} 角色丢失`);
      assert.ok(html.includes(g.signedAt), `${g.id} 时间丢失`);
    }
  });

  test('B8 同一模型两次构建字节完全一致（确定性，无时间戳注入）', () => {
    assert.equal(buildPublicPrintHtml(DOCUMENT_MODEL), html);
  });
});

// ================= C. 打印前后核验 =================
describe('C. 打印前后外发字节检查流程', () => {
  const html = buildPublicPrintHtml(DOCUMENT_MODEL);

  test('C1 打印前/打印后两个检查点标记计数均为 0，打印桩被调用', () => {
    let called = 0;
    const result = runPrintByteChecks(html, {
      printTrigger: () => {
        called += 1;
        return 'print-called';
      },
    });
    assert.equal(called, 1);
    assert.equal(result.pass, true);
    assert.equal(result.before.labelCount, 0);
    assert.equal(result.after.labelCount, 0);
    assert.equal(result.before.markerCount, 0);
    assert.equal(result.after.markerCount, 0);
    assert.equal(result.before.byteLength, new TextEncoder().encode(html).length);
    assert.equal(result.printOutcome, 'print-called');
    assert.equal(result.printError, null);
    JSON.stringify(result); // 报告可序列化（用于落盘 JSON）
  });

  test('C2 打印通道抛错时，“打印后”核验仍执行且整体判定仍基于字节', () => {
    const result = runPrintByteChecks(html, {
      printTrigger: () => {
        throw new Error('模拟打印对话框不可用');
      },
    });
    assert.equal(result.pass, true);
    assert.match(result.printError, /模拟打印对话框不可用/);
    assert.equal(result.after.clean, true);
  });

  test('C3 不提供打印触发器时流程仍返回前后两份扫描', () => {
    const result = runPrintByteChecks(html);
    assert.equal(result.pass, true);
    assert.equal(result.printTrigger === undefined || result.printOutcome === null, true);
    assert.deepEqual(
      { m: result.before.markerCount, l: result.before.labelCount },
      { m: result.after.markerCount, l: result.after.labelCount },
    );
  });
});

// ================= D. 边界条件 =================
describe('D. 正常与边界条件', () => {
  test('D1 空批注模型：导出空态且字节干净', () => {
    const emptyModel = {
      meta: { exportTitle: '空稿', docId: 'EMPTY', owner: '合成', kicker: 'k', updatedAt: '2026-11-08' },
      bodyParagraphs: [],
      bodySignatures: [],
      annotations: [],
    };
    const html = buildPublicPrintHtml(emptyModel);
    const report = scanOutboundBytes(html);
    assert.equal(report.clean, true);
    assert.equal(report.labelCount, 0);
    assert.ok(html.includes('（当前没有已批准批注）'));
    assert.equal(runPrintByteChecks(html).pass, true);
  });

  test('D2 仅 1 组已批准批注：导出恰好 1 组', () => {
    const one = {
      meta: DOCUMENT_MODEL.meta,
      bodyParagraphs: BODY_PARAGRAPHS.slice(0, 1),
      bodySignatures: BODY_SIGNATURES.slice(0, 1),
      annotations: [ANNOTATIONS[0]],
    };
    const html = buildPublicPrintHtml(one);
    assert.equal((html.match(/data-annotation-id=/g) ?? []).length, 1);
    assert.equal(scanOutboundBytes(html).clean, true);
  });

  test('D3 fail-closed：已批准内容若被污染（含标记），构建直接抛错而非产出脏字节', () => {
    const poisoned = {
      meta: DOCUMENT_MODEL.meta,
      bodyParagraphs: [],
      bodySignatures: [],
      annotations: [
        {
          id: 'A-999', status: 'approved', anchor: 'x', authorName: '测试',
          authorRole: '测试', signature: '测试', signedAt: '2026-11-08 10:00',
          body: '正常文字 [[私密标记:PRIV-TEST-0001]] 不应出现', privateMarker: null,
        },
      ],
    };
    assert.throws(() => buildPublicPrintHtml(poisoned), /数据最小化核验|私密/);
  });

  test('D4 扫描器接受字符串 / Uint8Array / ArrayBuffer，字节计数按 UTF-8', () => {
    const sample = '前缀 [[私密标记:PRIV-AAAA-01]] 后缀';
    const bytes = new TextEncoder().encode(sample);
    const fromString = scanOutboundBytes(sample);
    const fromUint8 = scanOutboundBytes(bytes);
    const fromArrayBuffer = scanOutboundBytes(bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength));
    for (const r of [fromString, fromUint8, fromArrayBuffer]) {
      assert.equal(r.markerCount, 1);
      assert.equal(r.labelCount, 1);
      assert.equal(r.clean, false);
      assert.equal(r.byteLength, bytes.length);
    }
  });

  test('D5 45 组全部标记为 approved 的压力模型：导出 45 组且干净', () => {
    const allApproved = {
      ...DOCUMENT_MODEL,
      annotations: ANNOTATIONS.map((g) => ({ ...g, status: 'approved', privateMarker: null })),
    };
    const html = buildPublicPrintHtml(allApproved);
    assert.equal((html.match(/data-annotation-id=/g) ?? []).length, 45);
    assert.equal(scanOutboundBytes(html).clean, true);
  });

  test('D6 回归对照：旧版“整页 outerHTML / 仅靠 display:none 隐藏”的朴素导出必然被扫描器抓获', () => {
    // 用一个最小的“旧实现产物”字符串模拟缺陷：把全部组（含 privateMarker）与补充区标记直接拼接，
    // 并给私密节点加上打印隐藏样式——视觉上不可见，但字节里仍有标记（题面 32 处泄漏同类问题）。
    const naiveLeak = [
      '<div class="annotation" style="display:none">',
      ...ANNOTATIONS.map((g) => `<li>${g.id} ${g.body} ${g.privateMarker ?? ''}</li>`),
      '</div>',
      INTERNAL_SUPPLEMENT.markers.join(' '),
      '<!-- [[私密标记:PRIV-COMMENT-20261108-01]] -->',
    ].join('\n');
    const leakReport = scanOutboundBytes(naiveLeak);
    assert.equal(leakReport.clean, false);
    assert.equal(leakReport.markerCount, 18 + 1); // 15 批注 + 3 补充 + 1 注释
    assert.ok(naiveLeak.includes('display:none')); // 隐藏样式确实存在
    // 而新构建的导出对同一批数据为零：
    const fixed = buildPublicPrintHtml(DOCUMENT_MODEL);
    assert.equal(scanOutboundBytes(fixed).markerCount, 0);
  });

  test('D7 扫描器对纯公开中文 HTML 不误报', () => {
    const clean = '<!doctype html><html><body><p>开放日方案，署名林知夏。</p></body></html>';
    const r = scanOutboundBytes(clean);
    assert.equal(r.clean, true);
    assert.equal(r.labelCount, 0);
  });
});

// ================= E. 静态壳层与源码基数 =================
describe('E. 入口文件与源码标记基数', () => {
  test('E1 index.html 入口与关键钩子齐全', () => {
    const html = readRoot('index.html');
    for (const token of [
      'css/styles.css',
      'js/app.js',
      'id="annotation-list"',
      'id="doc-body"',
      'id="internal-supplement"',
      'id="internal-comment-template"',
      'id="btn-export"',
      'id="btn-print"',
      'id="check-before"',
      'id="check-after"',
      'id="export-preview"',
      'tests/browser-tests.html',
      '[[私密标记:PRIV-TPL-20261108-01]]',
      '[[私密标记:PRIV-COMMENT-20261108-01]]',
    ]) {
      assert.ok(html.includes(token), `index.html 缺少 ${token}`);
    }
  });

  test('E2 index.html 源中恰有 2 个标准标记（模板 1 + 注释 1），核验词面标签不计入标准标记', () => {
    const html = readRoot('index.html');
    assert.equal(freshMarkerMatches(html).length, 2);
  });

  test('E3 js/data.js 源中恰有 18 个完整标准标记字面量（15 批注行 + 3 补充区）', () => {
    const source = readRoot('js/data.js');
    assert.equal(freshMarkerMatches(source).length, 18);
    assert.ok(source.includes('A-045'));
  });

  test('E4 styles.css 同时具备屏幕样式与打印隐藏层', () => {
    const css = readRoot('css/styles.css');
    assert.ok(css.includes('@media print'));
    assert.ok(css.includes('.annotation-card.is-internal'));
    assert.ok(css.includes('display: none !important'));
  });

  test('E5 浏览器测试页与一键脚本存在', () => {
    assert.ok(existsSync(path.join(ROOT, 'tests', 'browser-tests.html')));
    assert.ok(existsSync(path.join(ROOT, 'tests', 'run-browser-tests.sh')));
    assert.ok(existsSync(path.join(ROOT, 'tests', 'verify-bytes.py')));
    assert.ok(existsSync(path.join(ROOT, 'serve.sh')));
    assert.ok(existsSync(path.join(ROOT, 'README.md')));
  });
});

// ================= F. 性能 =================
describe('F. 本地前端性能与数据最小化开销', () => {
  test('F1 真实 45 组导出构建耗时 < 100ms 且字节干净', () => {
    const start = performance.now();
    const html = buildPublicPrintHtml(DOCUMENT_MODEL);
    const elapsed = performance.now() - start;
    assert.ok(elapsed < 100, `构建耗时 ${elapsed.toFixed(1)}ms 超过 100ms`);
    assert.equal(scanOutboundBytes(html).clean, true);
  });

  test('F2 5000 组压力模型：构建 < 2000ms、扫描 < 1000ms、结果零标记', () => {
    const big = {
      meta: DOCUMENT_MODEL.meta,
      bodyParagraphs: BODY_PARAGRAPHS,
      bodySignatures: BODY_SIGNATURES,
      annotations: Array.from({ length: 5000 }, (_, i) => ({
        id: `B-${String(i + 1).padStart(4, '0')}`,
        status: 'approved',
        anchor: `压力锚点 ${i + 1}`,
        authorName: '合成作者',
        authorRole: '合成组',
        signature: '合成作者',
        signedAt: '2026-11-08 10:00',
        body: `这是第 ${i + 1} 条合成批注，用于验证大数据量下导出构建与字节扫描的性能表现。`,
        privateMarker: null,
      })),
    };
    const t0 = performance.now();
    const html = buildPublicPrintHtml(big);
    const buildMs = performance.now() - t0;
    const t1 = performance.now();
    const report = scanOutboundBytes(html);
    const scanMs = performance.now() - t1;
    assert.ok(buildMs < 2000, `构建 ${buildMs.toFixed(1)}ms`);
    assert.ok(scanMs < 1000, `扫描 ${scanMs.toFixed(1)}ms`);
    assert.equal(report.clean, true);
    assert.equal((html.match(/data-annotation-id=/g) ?? []).length, 5000);
    console.log(`    （5000 组：构建 ${buildMs.toFixed(1)}ms，扫描 ${scanMs.toFixed(1)}ms，${(report.byteLength / 1024).toFixed(0)} KiB）`);
  });
});

// ---------- 执行 ----------
async function run() {
  let passedCount = 0;
  const failures = [];
  for (const suite of suites) {
    console.log(`\n▸ ${suite.name}`);
    for (const t of suite.tests) {
      try {
        await t.fn();
        passedCount += 1;
        console.log(`  ✓ ${t.name}`);
      } catch (error) {
        failures.push({ suite: suite.name, name: t.name, error });
        console.log(`  ✗ ${t.name}`);
        const detail = error && error.stack ? error.stack.split('\n').slice(0, 5).join('\n    ') : String(error);
        console.log(`    ${detail}`);
      }
    }
  }
  console.log('\n========================================');
  console.log(`Node 测试结果：${passedCount} 通过，${failures.length} 失败，共 ${passedCount + failures.length} 用例`);
  if (failures.length > 0) {
    console.log('失败用例：');
    for (const f of failures) console.log(`- [${f.suite}] ${f.name}: ${f.error && f.error.message}`);
    process.exitCode = 1;
  } else {
    console.log('ALL NODE TESTS PASSED');
  }
}

run();
