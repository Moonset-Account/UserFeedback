/**
 * 32 组目录项端到端回放测试（node:test）。
 * 覆盖题面硬性验收：错指 = 0、失效可点击链接 = 0、内部地址残留 = 0。
 * 若已执行 npm run build，还会对 dist/public 磁盘产物做同样的残留扫描。
 */
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync, existsSync, readdirSync, statSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, join, relative } from 'node:path';
import { verifyExport, scanResidue } from '../src/verify.js';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const bundle = JSON.parse(readFileSync(join(root, 'data', 'sample-export.json'), 'utf8'));
const expectationsDoc = JSON.parse(readFileSync(join(root, 'test', 'expectations.json'), 'utf8'));
const expectations = expectationsDoc.expectations;
const distDir = join(root, 'dist', 'public');

const report = verifyExport(bundle, expectations);
const byNo = new Map(report.rows.map((r) => [r.no, r]));

test('样例结构：恰好 32 组目录项、3 份文档、6 个裁撤章节', () => {
  assert.equal(bundle.toc.length, 32);
  assert.deepEqual(bundle.toc.map((e) => e.no), Array.from({ length: 32 }, (_, i) => i + 1));
  assert.equal(expectations.length, 32);
  assert.equal(bundle.documents.length, 3);
  assert.equal(bundle.removedSections.length, 6);
  const cutNos = bundle.toc.filter((e) => e.cutSectionId).map((e) => e.no).sort((a, b) => a - b);
  assert.deepEqual(cutNos, [11, 12, 23, 24, 31, 32]);
});

test('核心验收：三零计数全部为 0，且 32 行逐行命中预言机', () => {
  const failures = report.rows.filter((r) => !r.match);
  assert.equal(failures.length, 0, failures.map((r) => `#${r.no} ${r.mismatchReason}`).join('\n'));
  assert.deepEqual(report.totals, {
    entries: 32,
    linked: 26,
    cut: 6,
    misdirected: 0,
    brokenClickable: 0,
    internalAddressResidue: 0,
  });
});

test('三条难点轴的原业务目标逐一锁定', () => {
  // 不同文档里的同名锚点「概述」：三个不同正文块，且裸片段 #14 靠目录组作用域命中 HR 文档。
  assert.equal(byNo.get(2).resolvedTarget.blockId, 'blk-a-ov');
  assert.equal(byNo.get(2).resolvedTarget.docId, 'dh-handbook');
  assert.equal(byNo.get(14).resolvedTarget.blockId, 'blk-b-ov');
  assert.equal(byNo.get(14).scopeBy, 'toc-group');
  assert.equal(byNo.get(26).resolvedTarget.blockId, 'blk-c-ov');
  assert.deepEqual(
    [2, 14, 26].map((n) => byNo.get(n).resolvedTarget.blockId).sort(),
    ['blk-a-ov', 'blk-b-ov', 'blk-c-ov'],
  );

  // 同文档重复标题「考勤制度」：相同原始 href，按 tocPath 分别指向两个块。
  assert.equal(byNo.get(18).resolvedTarget.blockId, 'blk-b-kq1');
  assert.equal(byNo.get(18).matchedBy, 'path-disambiguated');
  assert.equal(byNo.get(21).resolvedTarget.blockId, 'blk-b-kq2');
  assert.equal(byNo.get(21).matchedBy, 'path-disambiguated');
  assert.equal(byNo.get(18).rawHref, byNo.get(21).rawHref);

  // 百分号编码中文（单码/小写/双码/正文编码不一致）均回到正确块。
  const encodingTargets = {
    4: 'blk-a-04', // 小写十六进制 vs 正文大写编码
    6: 'blk-a-08', // 书签双次编码 vs 正文单次编码
    7: 'blk-a-12', // 书签编码 vs 正文原始中文
    16: 'blk-b-05', // 小写编码
    28: 'blk-c-03', // 中文编码
  };
  for (const [no, blockId] of Object.entries(encodingTargets)) {
    assert.equal(byNo.get(Number(no)).resolvedTarget.blockId, blockId, `#${no}`);
  }

  // 绝对导出地址 / 文档令牌被改写为同导出相对链接，但目标不变。
  assert.equal(byNo.get(8).resolvedTarget.blockId, 'blk-a-16');
  assert.equal(byNo.get(8).scopeBy, 'file:employee-handbook.html');
  assert.equal(byNo.get(9).resolvedTarget.blockId, 'blk-a-21');
  assert.equal(byNo.get(9).scopeBy, 'token:DOCTOKEN-HB-0001');
});

test('26 条保留链接：全部是同导出相对锚点且在序列化 HTML 中可命中', () => {
  assert.equal(report.linkCheck.total, 26);
  assert.deepEqual(report.linkCheck.broken, []);
  for (const item of report.repaired.tocItems.filter((i) => i.kind === 'link')) {
    assert.match(item.href, /^documents\/[A-Za-z0-9._-]+\.html#/, `#${item.no} href 形态`);
    assert.ok(item.href.includes('%') || /#[\w-]+$/.test(item.href), `#${item.no} 片段存在`);
  }
  // 公开 HTML 中不得出现任何绝对协议地址。
  for (const file of report.repaired.files) {
    assert.doesNotMatch(file.content, /(?:https?|file|feishu|ftp):\/\//, `产物 ${file.path} 含绝对地址`);
  }
});

test('6 个裁撤条目：公开模型只有文字、没有 href，原始地址不进入任何内存产物', () => {
  for (const no of [11, 12, 23, 24, 31, 32]) {
    const item = report.repaired.tocItems.find((i) => i.no === no);
    assert.equal(item.kind, 'text', `#${no}`);
    assert.equal(item.href, null, `#${no}`);
  }
  for (const entry of bundle.toc.filter((e) => e.cutSectionId)) {
    for (const file of report.repaired.files) {
      assert.ok(
        !file.content.includes(entry.rawHref),
        `#${entry.no} 的裁撤地址泄漏到 ${file.path}`,
      );
    }
    // 裁撤条目文字仍必须保留在公开目录中。
    const indexHtml = report.repaired.files.find((f) => f.path === 'index.html').content;
    assert.ok(indexHtml.includes(entry.text), `裁撤条目文字必须保留: ${entry.text}`);
  }
});

test('残留扫描（内存产物）：内部地址残留数为 0 且无发现项', () => {
  assert.equal(report.residue.count, 0);
  assert.deepEqual(report.residue.findings, []);
  assert.equal(report.residue.cutAddresses.length, 6);
});

function walkTextFiles(dir) {
  const out = [];
  for (const name of readdirSync(dir)) {
    const full = join(dir, name);
    const st = statSync(full);
    if (st.isDirectory()) out.push(...walkTextFiles(full));
    else if (/\.(html|css|js|json|txt|svg|map)$/i.test(name)) {
      out.push({ path: relative(distDir, full), content: readFileSync(full, 'utf8') });
    }
  }
  return out;
}

test(
  '磁盘 dist/public 产物残留扫描为 0（需先 npm run build）',
  { skip: !existsSync(distDir) ? 'dist/public 不存在，跳过磁盘扫描；执行 npm run build 后覆盖' : false },
  () => {
    const files = walkTextFiles(distDir);
    assert.ok(files.length >= 4, `公开产物文件数异常: ${files.length}`);
    const disk = scanResidue(files, bundle);
    assert.equal(disk.count, 0, JSON.stringify(disk.findings, null, 2));
  },
);
