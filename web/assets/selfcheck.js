/**
 * selfcheck.js —— 浏览器内断言套件（与 Node 单元测试共用 share-core）。
 * 覆盖：有序解析、白名单投影、重复/空值顺序、编码边界、片段、语言末值裁决、
 * 公开链接不含私有标记。
 */
import {
  parseOrderedPairs,
  projectAllowed,
  canonicalAllowedQuery,
  buildShareUrl,
  extractPageFromHash,
  normalizePageHash,
  resolveEffectiveLang,
  resolveEffectiveSlide,
  totalMarkerHits,
} from '/shared/share-core.mjs';
import {
  CANONICAL_HISTORY_SEARCH,
  CANONICAL_HISTORY_HASH,
  CANONICAL_SHARED_QUERY,
  secretMarkers,
} from '/shared/fixtures.mjs';

const results = [];
function check(name, fn) {
  try {
    const ok = Boolean(fn());
    results.push({ name, ok, detail: ok ? '' : '断言返回假值' });
  } catch (err) {
    results.push({ name, ok: false, detail: String(err && err.stack ? err.stack : err) });
  }
}
function eq(actual, expected) {
  const a = JSON.stringify(actual);
  const e = JSON.stringify(expected);
  if (a !== e) throw new Error(`期望 ${e}，实际 ${a}`);
  return true;
}

// 1. 有序解析保留重复与空值。
check('parseOrderedPairs 保留重复 lang 与空 slide 的顺序', () => {
  eq(parseOrderedPairs('?lang=en&lang=fr&slide=2&slide=&slide=6').map((p) => `${p.key}=${p.value}`),
    ['lang=en', 'lang=fr', 'slide=2', 'slide=', 'slide=6']);
  return true;
});

// 2. 白名单投影只留许可项且顺序不变。
check('projectAllowed 剔除 speaker/from 等全部非许可键', () => {
  const kept = projectAllowed(CANONICAL_HISTORY_SEARCH);
  eq(kept.map((p) => p.key), ['lang', 'lang', 'slide', 'slide', 'slide']);
  eq(canonicalAllowedQuery(CANONICAL_HISTORY_SEARCH), CANONICAL_SHARED_QUERY);
  return true;
});

// 3. 公开链接形态与私有零泄漏。
check('buildShareUrl 生成 /region/enter 规范链接并保留 #page=6', () => {
  const url = buildShareUrl({
    origin: 'http://127.0.0.1:8123',
    search: CANONICAL_HISTORY_SEARCH,
    hash: CANONICAL_HISTORY_HASH,
  });
  eq(url, `http://127.0.0.1:8123/region/enter?${CANONICAL_SHARED_QUERY}#page=6`);
  if (totalMarkerHits(url, secretMarkers()) !== 0) throw new Error('公开链接中出现私有标记');
  return true;
});

// 4. 片段解析/规范化。
check('页码片段提取与规范化', () => {
  eq(extractPageFromHash('#page=6'), 6);
  eq(extractPageFromHash(''), null);
  eq(normalizePageHash('#page=07'), '#page=7');
  eq(normalizePageHash('#section=about'), '#section=about');
  return true;
});

// 5. 语言末值裁决修复“偶尔默认英文”。
check('resolveEffectiveLang 取最后非空值：en&fr -> fr', () => {
  eq(resolveEffectiveLang('?lang=en&lang=fr'), 'fr');
  eq(resolveEffectiveLang('?lang=fr&lang=en'), 'en');
  eq(resolveEffectiveLang('?lang=&lang=fr'), 'fr');
  eq(resolveEffectiveLang('?lang='), 'fr');
  eq(resolveEffectiveLang(''), 'fr');
  return true;
});

// 6. slide 末个数字值。
check('resolveEffectiveSlide 跳过空值取最后数字', () => {
  eq(resolveEffectiveSlide('?slide=2&slide=&slide=6'), 6);
  eq(resolveEffectiveSlide('?slide=&slide='), null);
  eq(resolveEffectiveSlide('?slide=abc'), null);
  return true;
});

// 7. 边界：空查询 / 仅非法键 / 大小写 / 畸形编码 / 裸键。
check('边界：空查询与仅私有键 -> 空规范串', () => {
  eq(canonicalAllowedQuery(''), '');
  eq(canonicalAllowedQuery('?'), '');
  eq(canonicalAllowedQuery('?speaker=x&from=y'), '');
  return true;
});
check('边界：键名大小写敏感（Lang 不被允许）', () => {
  eq(canonicalAllowedQuery('?Lang=fr&lang=en'), 'lang=en');
  return true;
});
check('边界：畸形百分号编码不抛错且可投影', () => {
  const q = canonicalAllowedQuery('?lang=fr&slide=%E0%A4&speaker=%zz');
  eq(q, 'lang=fr&slide=%25E0%25A4'); // 畸形字节按字面安全编码
  return true;
});
check('边界：裸键按空值保留', () => {
  eq(parseOrderedPairs('lang&slide=3').map((p) => `${p.key}=${p.value}`), ['lang=', 'slide=3']);
  eq(canonicalAllowedQuery('?lang&slide=3'), 'lang=&slide=3');
  return true;
});

// 8. 两跳查询一致性由同一序列化器保证（模拟服务端投影）。
check('同一输入经两次投影序列化结果逐字节一致', () => {
  const a = canonicalAllowedQuery(CANONICAL_HISTORY_SEARCH);
  const b = canonicalAllowedQuery(`?${a}`); // 落地页从自己的 search 再投影
  eq(a, b);
  return true;
});

// 渲染结果。
const passed = results.filter((r) => r.ok).length;
const failed = results.length - passed;
window.__SELFCHECK_RESULT = { total: results.length, passed, failed, results, ts: new Date().toISOString() };

const summary = document.getElementById('summary');
summary.textContent = `${passed}/${results.length} 通过${failed ? `，${failed} 失败` : ''}`;
summary.className = `badge ${failed ? 'bad' : 'ok'}`;
const list = document.getElementById('results');
for (const r of results) {
  const li = document.createElement('li');
  const mark = document.createElement('span');
  mark.className = `mark ${r.ok ? 'pass' : 'fail'}`;
  mark.textContent = r.ok ? '✓' : '✗';
  const div = document.createElement('div');
  div.innerHTML = `<strong>${r.name}</strong>${r.ok ? '' : `<br><code>${String(r.detail).replace(/</g, '&lt;')}</code>`}`;
  li.appendChild(mark);
  li.appendChild(div);
  list.appendChild(li);
}
document.title = failed === 0 ? `SELFCHECK PASS ${passed}/${results.length}` : `SELFCHECK FAIL ${failed}`;
