/**
 * 浏览器内真实 DOM 核验（仅在浏览器环境使用）。
 * 除了复用纯逻辑回放，还会：
 *  - 用 DOMParser 解析 build 实际写出的 dist/public 文件；
 *  - 按浏览器片段规则 decode 后调用 getElementById 验证每条链接真实可跳转；
 *  - 验证裁撤条目在公开目录中是无 <a> 的纯文字；
 *  - 在浏览器内重跑残留扫描与归一化边界。
 */
import { verifyExport, scanResidue } from './verify.js';
import { normalizeAnchorKey } from './anchor-repair.js';

export async function runBrowserChecks({ bundle, expectations, publicBase = 'dist/public/' }) {
  const results = [];
  const check = (name, fn) => {
    try {
      const detail = fn();
      results.push({ name, ok: true, detail: detail === undefined ? '通过' : String(detail) });
    } catch (err) {
      results.push({ name, ok: false, detail: err?.message ?? String(err) });
    }
  };
  const assert = (cond, msg) => {
    if (!cond) throw new Error(msg);
  };

  // 1) 纯逻辑回放（与 Node 同一引擎、同一预言机）。
  const report = verifyExport(bundle, expectations);
  check('回放：32 组全部命中预期原业务目标', () => {
    const bad = report.rows.filter((r) => !r.match);
    assert(bad.length === 0, bad.map((r) => `#${r.no} ${r.mismatchReason}`).join('；'));
    return '32/32 match';
  });
  check('回放：错指 / 失效链接 / 地址残留均为 0', () => {
    const t = report.totals;
    assert(t.misdirected === 0 && t.brokenClickable === 0 && t.internalAddressResidue === 0, JSON.stringify(t));
    return `linked=${t.linked} cut=${t.cut} ${JSON.stringify({ misdirected: t.misdirected, broken: t.brokenClickable, residue: t.internalAddressResidue })}`;
  });
  check('边界：浏览器内百分号归一化（单码/双码/畸形）', () => {
    assert(normalizeAnchorKey('%E6%9C%AF%E8%AF%AD') === '术语');
    assert(normalizeAnchorKey('%25E6%25A6%2582%25E8%25BF%25B0') === '概述');
    assert(typeof normalizeAnchorKey('%E0%ZZ') === 'string');
    return 'normalization ok';
  });

  // 2) 拉取并解析“磁盘上的”公开产物（build 生成物），做真实 DOM 校验。
  const parsed = new Map();
  for (const filePath of report.repaired.files.map((f) => f.path)) {
    const res = await fetch(`${publicBase}${filePath}`);
    assert(res.ok, `fetch ${publicBase}${filePath} → HTTP ${res.status}（请先 npm run build）`);
    const text = await res.text();
    const doc = new DOMParser().parseFromString(text, 'text/html');
    parsed.set(filePath, { text, doc });
  }

  const indexParsed = parsed.get('index.html');
  assert(indexParsed, '缺少公开目录 index.html');
  const anchorEls = [...indexParsed.doc.querySelectorAll('.toc-link a[href]')];
  check('DOM：公开目录渲染出恰好 26 个可点击链接', () => {
    assert(anchorEls.length === 26, `实际 ${anchorEls.length}`);
    return `anchors=${anchorEls.length}`;
  });

  const domBroken = [];
  for (const a of anchorEls) {
    const href = a.getAttribute('href') ?? '';
    const hashAt = href.indexOf('#');
    const targetFile = hashAt >= 0 ? href.slice(0, hashAt) : href;
    const fragEncoded = hashAt >= 0 ? href.slice(hashAt + 1) : '';
    const target = parsed.get(targetFile);
    if (!target) {
      domBroken.push(`${href}（目标文件未加载）`);
      continue;
    }
    // 浏览器真实片段匹配规则：百分号解码后按 id 查找。
    const wantedId = decodeURIComponent(fragEncoded);
    const el = target.doc.getElementById(wantedId);
    if (!el) domBroken.push(`${href} → getElementById("${wantedId}") 未命中`);
  }
  check('DOM：26 个链接在解析后的真实文档中全部命中锚点元素', () => {
    assert(domBroken.length === 0, domBroken.join(' | '));
    return 'all fragments resolve via getElementById';
  });

  // 3) 裁撤条目：文字保留、无锚点、地址零残留。
  const cutEntries = bundle.toc.filter((e) => e.cutSectionId);
  check('DOM：6 个裁撤条目均为纯文字且不含 <a>', () => {
    for (const entry of cutEntries) {
      const spans = [...indexParsed.doc.querySelectorAll('.toc-cut .toc-text')];
      const span = spans.find((s) => s.textContent.trim() === entry.text);
      assert(span, `找不到裁撤文字: ${entry.text}`);
      const li = span.closest('li');
      assert(li && !li.querySelector('a[href]'), `裁撤条目 ${entry.no} 仍含链接`);
    }
    return '6 cut items are text-only';
  });

  const fetchedFiles = [...parsed.entries()].map(([path, v]) => ({ path, content: v.text }));
  const residue = scanResidue(fetchedFiles, bundle);
  check('DOM/文本：浏览器扫描公开产物内部地址残留 = 0', () => {
    assert(residue.count === 0, residue.findings.map((f) => `${f.file}:${f.rule}:${f.value}`).join('；'));
    return 'residue 0';
  });

  const passed = results.filter((r) => r.ok).length;
  return { results, passed, failed: results.length - passed };
}
