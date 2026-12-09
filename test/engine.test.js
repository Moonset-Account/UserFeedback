/**
 * 引擎单元与边界条件测试（node:test，零依赖）。
 * 运行：node --test test/engine.test.js  或  npm test
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join } from 'node:path';
import {
  normalizeAnchorKey,
  decodePercentTolerant,
  parseBookmarkHref,
  extractHtmlFileName,
  buildAnchorIndex,
  resolveEntry,
  scorePathMatch,
  repairExport,
  escapeHtml,
} from '../src/anchor-repair.js';
import { scanResidue } from '../src/verify.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const bundle = JSON.parse(readFileSync(join(root, 'data', 'sample-export.json'), 'utf8'));

test('归一化：ASCII 锚点大小写与空白', () => {
  assert.equal(normalizeAnchorKey('manual-purpose'), 'manual-purpose');
  assert.equal(normalizeAnchorKey('Manual-Purpose'), 'manual-purpose');
  assert.equal(normalizeAnchorKey('  chapter-1 \n'), 'chapter-1');
  assert.equal(normalizeAnchorKey(''), '');
  assert.equal(normalizeAnchorKey(null), '');
  assert.equal(normalizeAnchorKey(undefined), '');
});

test('归一化：百分号编码中文（单码 / 小写十六进制 / 原始中文等价）', () => {
  assert.equal(normalizeAnchorKey('%E6%9C%AF%E8%AF%AD'), '术语');
  assert.equal(normalizeAnchorKey('%e6%9c%af%e8%af%ad'), '术语');
  assert.equal(normalizeAnchorKey('术语'), '术语');
  assert.equal(normalizeAnchorKey('%E6%A6%82%E8%BF%B0'), '概述');
  assert.equal(normalizeAnchorKey('  考勤 制度 '), '考勤制度');
});

test('归一化：双次百分号编码可还原', () => {
  // %25E6... 先还原成字面 %E6...，第二轮再还原为中文。
  assert.equal(
    decodePercentTolerant('%25E6%25A6%2582%25E8%25BF%25B0'),
    '%E6%A6%82%E8%BF%B0',
  );
  assert.equal(
    normalizeAnchorKey('%25E6%25A6%2582%25E8%25BF%25B0'),
    '概述',
  );
  assert.equal(
    normalizeAnchorKey('%25E8%25AF%2595%25E7%2594%25A8%25E6%259C%259F'),
    '试用期',
  );
});

test('归一化：畸形百分号序列不抛异常且保留可判定内容', () => {
  assert.doesNotThrow(() => normalizeAnchorKey('%E0%ZZ'));
  const out = normalizeAnchorKey('%E0%ZZ');
  assert.equal(typeof out, 'string');
  assert.match(out, /%zz/);
  assert.doesNotThrow(() => normalizeAnchorKey('%'));
  assert.equal(normalizeAnchorKey('%'), '%');
});

test('href 解析与文件名提取', () => {
  assert.deepEqual(parseBookmarkHref('#概述'), { href: '#概述', beforeHash: '', fragmentRaw: '概述' });
  const p = parseBookmarkHref('https://h.example/p/hr-policy-compendium.html?x=1#hr-home');
  assert.equal(p.fragmentRaw, 'hr-home');
  assert.equal(extractHtmlFileName(p.beforeHash), 'hr-policy-compendium.html');
  assert.equal(extractHtmlFileName('employee-handbook.html#x'.split('#')[0]), 'employee-handbook.html');
  assert.equal(extractHtmlFileName(''), null);
});

test('路径评分：完整同路径显著高于仅末段相同', () => {
  const a = ['第三编 考勤与休假', '考勤制度'];
  const exact = scorePathMatch(a, ['第三编 考勤与休假', '考勤制度']);
  const otherParent = scorePathMatch(a, ['第七编 外包与驻场管理', '考勤制度']);
  assert.ok(exact > 10);
  assert.ok(otherParent > 0);
  assert.ok(exact > otherParent * 2);
  assert.equal(scorePathMatch([], ['x']), 0);
});

/** 内联合成小夹具：专门覆盖重复标题消歧、裸片段作用域、歧义与缺片段边界。 */
function miniBundle() {
  return {
    export: { bundleId: 'mini' },
    docAliases: [{ file: 'a.html', docId: 'd1' }],
    docRefs: [],
    removedSections: [{ id: 'cut-x', docId: 'd1', path: ['裁撤章'], reason: 'test' }],
    documents: [
      {
        docId: 'd1',
        title: 'D1',
        fileName: 'a.html',
        blocks: [
          { type: 'doc-title', blockId: 't1', text: 'D1', anchor: 'home', path: ['D1'] },
          { type: 'heading', level: 1, blockId: 'h-ov', text: '概述', anchor: '概述', path: ['概述'] },
          { type: 'heading', level: 2, blockId: 'dup-1', text: '考勤制度', anchor: '%E8%80%83%E5%8B%A4%E5%88%B6%E5%BA%A6', path: ['第三章 考勤', '考勤制度'] },
          { type: 'heading', level: 2, blockId: 'dup-2', text: '考勤制度', anchor: '考勤制度', path: ['第七章 驻场', '考勤制度'] },
        ],
      },
    ],
    toc: [],
  };
}

test('边界：裸片段按目录组作用域解析到本文档同名锚点', () => {
  const bundle = miniBundle();
  const idx = buildAnchorIndex(bundle);
  const r = resolveEntry(
    { no: 1, text: '概述', groupDocId: 'd1', tocPath: ['概述'], rawHref: '#%E6%A6%82%E8%BF%B0' },
    bundle,
    idx,
  );
  assert.equal(r.status, 'linked');
  assert.equal(r.target.blockId, 'h-ov');
  assert.equal(r.scopeBy, 'toc-group');
});

test('边界：同文档重复标题按 tocPath 分别命中两个业务块', () => {
  const bundle = miniBundle();
  const idx = buildAnchorIndex(bundle);
  const common = { text: '考勤制度', groupDocId: 'd1', rawHref: 'a.html#%E8%80%83%E5%8B%A4%E5%88%B6%E5%BA%A6' };
  const r1 = resolveEntry({ no: 2, ...common, tocPath: ['第三章 考勤', '考勤制度'] }, bundle, idx);
  const r2 = resolveEntry({ no: 3, ...common, tocPath: ['第七章 驻场', '考勤制度'] }, bundle, idx);
  assert.equal(r1.status, 'linked');
  assert.equal(r1.target.blockId, 'dup-1');
  assert.equal(r1.matchedBy, 'path-disambiguated');
  assert.equal(r2.target.blockId, 'dup-2');
});

test('边界：路径无法区分重复项时返回 ambiguous 而不是乱指', () => {
  const bundle = miniBundle();
  const idx = buildAnchorIndex(bundle);
  const r = resolveEntry(
    { no: 4, text: '考勤制度', groupDocId: 'd1', tocPath: ['未知章节', '考勤制度'], rawHref: 'a.html#%E8%80%83%E5%8B%A4%E5%88%B6%E5%BA%A6' },
    bundle,
    idx,
  );
  assert.equal(r.status, 'ambiguous');
  assert.deepEqual(r.candidates.sort(), ['dup-1', 'dup-2']);
});

test('边界：未知锚点与未知文档作用域显式 unresolved', () => {
  const bundle = miniBundle();
  const idx = buildAnchorIndex(bundle);
  const missing = resolveEntry(
    { no: 5, text: '不存在', groupDocId: 'd1', tocPath: ['不存在'], rawHref: 'a.html#no-such-anchor' },
    bundle,
    idx,
  );
  assert.equal(missing.status, 'unresolved');
  assert.match(missing.diagnostics[0], /找不到归一化锚点键/);

  const noScope = resolveEntry(
    { no: 6, text: 'x', groupDocId: 'ghost', tocPath: ['x'], rawHref: '#x' },
    bundle,
    idx,
  );
  assert.equal(noScope.status, 'unresolved');
  assert.match(noScope.diagnostics[0], /文档作用域/);
});

test('边界：无片段文档级链接落到文档标题块', () => {
  const bundle = miniBundle();
  const idx = buildAnchorIndex(bundle);
  const r = resolveEntry({ no: 7, text: 'D1', groupDocId: 'd1', tocPath: ['D1'], rawHref: 'a.html#' }, bundle, idx);
  assert.equal(r.status, 'linked');
  assert.equal(r.target.blockId, 't1');
});

test('边界：裁撤条目短路为 cut，不解析地址、不产生 href', () => {
  const bundle = miniBundle();
  const idx = buildAnchorIndex(bundle);
  const r = resolveEntry(
    { no: 8, text: '裁撤章', groupDocId: 'd1', tocPath: ['裁撤章'], rawHref: 'https://internal.example.test/secret#x', cutSectionId: 'cut-x' },
    bundle,
    idx,
  );
  assert.equal(r.status, 'cut');
  assert.equal(r.href, null);
  assert.equal(r.target, null);
});

test('转义：序列化文本中的 HTML 特殊字符被转义', () => {
  assert.equal(escapeHtml('<a href="x">&</a>'), '&lt;a href=&quot;x&quot;&gt;&amp;&lt;/a&gt;');
});

test('完整样例 repairExport 结构与公开 id 唯一性', () => {
  const repaired = repairExport(bundle);
  assert.equal(repaired.tocItems.length, 32);
  const idsByDoc = new Map();
  for (const doc of bundle.documents) {
    const ids = [];
    for (const block of doc.blocks) {
      if ((block.visibility ?? 'public') === 'cut') continue;
      const pub = repaired.publicIdByBlock.get(block.blockId);
      if (block.type === 'heading' || block.type === 'doc-title') ids.push(pub);
    }
    assert.equal(new Set(ids).size, ids.length, `${doc.docId} 公开锚点 id 必须唯一`);
    idsByDoc.set(doc.docId, ids);
  }
  // 重复标题的第二个「考勤制度」获得 occ 后缀
  assert.equal(repaired.publicIdByBlock.get('blk-b-kq1'), '考勤制度');
  assert.equal(repaired.publicIdByBlock.get('blk-b-kq2'), '考勤制度--occ2');
});

test('残留扫描：精确裁撤地址与内部形态能被发现，干净文本为 0', () => {
  const dirty = [{ path: 'x.html', content: 'see https://intranet.starlan.test/secret?token=DOC-TOKEN-X#f here' }];
  const hit = scanResidue(dirty, bundle);
  assert.ok(hit.count >= 2); // 绝对 URL + 内部令牌
  const clean = [{ path: 'x.html', content: '<a href="documents/a.html#概述">概述</a>' }];
  const ok = scanResidue(clean, bundle);
  assert.equal(ok.count, 0);
});

test('性能：32 组完整修复流水线重复 2000 次耗时充足（本地前端规模）', () => {
  const iterations = 2000;
  const start = performance.now();
  let sink = 0;
  for (let i = 0; i < iterations; i += 1) {
    const repaired = repairExport(bundle);
    sink += repaired.tocItems.length;
  }
  const ms = performance.now() - start;
  console.log(`[perf] repairExport x${iterations}: ${ms.toFixed(1)} ms total, ${(ms / iterations).toFixed(3)} ms/次, sink=${sink}`);
  assert.equal(sink, iterations * 32);
  // 单次回放应在毫秒级；2000 次上限 5 秒（宽松的 CI 阈值，实际远低于此）。
  assert.ok(ms < 5000, `性能阈值被突破: ${ms.toFixed(1)}ms`);
});
