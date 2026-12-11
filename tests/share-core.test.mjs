/**
 * share-core.test.mjs —— 纯逻辑单元测试（node:test，零依赖）。
 * 运行：node --test tests/share-core.test.mjs
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import {
  ALLOWED_KEYS,
  parseOrderedPairs,
  projectAllowed,
  serializePairs,
  canonicalAllowedQuery,
  buildShareUrl,
  extractPageFromHash,
  normalizePageHash,
  resolveEffectiveLang,
  resolveEffectiveSlide,
  countMarkers,
  totalMarkerHits,
} from '../shared/share-core.mjs';
import {
  SECRET_SEAT_NAME,
  SECRET_SEAT_TOKEN,
  SECRET_SOURCE_URL,
  secretMarkers,
  CANONICAL_HISTORY_SEARCH,
  CANONICAL_HISTORY_HASH,
  CANONICAL_SHARED_QUERY,
} from '../shared/fixtures.mjs';

test('ALLOWED_KEYS 恰好是题面当下获准的 lang 与 slide', () => {
  assert.deepEqual([...ALLOWED_KEYS], ['lang', 'slide']);
});

test('parseOrderedPairs 保留顺序、重复值与空值', () => {
  const pairs = parseOrderedPairs('?lang=en&lang=fr&slide=2&slide=&slide=6');
  assert.deepEqual(pairs.map((p) => [p.key, p.value]), [
    ['lang', 'en'],
    ['lang', 'fr'],
    ['slide', '2'],
    ['slide', ''],
    ['slide', '6'],
  ]);
});

test('parseOrderedPairs 容忍空串、前导问号、连续&与结尾&', () => {
  assert.deepEqual(parseOrderedPairs(''), []);
  assert.deepEqual(parseOrderedPairs('?'), []);
  assert.deepEqual(parseOrderedPairs('a=1&&b=2&'), [
    { key: 'a', value: '1' },
    { key: 'b', value: '2' },
  ]);
});

test('裸键被解析为空值', () => {
  assert.deepEqual(parseOrderedPairs('lang&slide=3'), [
    { key: 'lang', value: '' },
    { key: 'slide', value: '3' },
  ]);
});

test('projectAllowed 白名单投影：剔除 speaker/from 且保持许可项原顺序', () => {
  const kept = projectAllowed(CANONICAL_HISTORY_SEARCH);
  assert.deepEqual(kept.map((p) => p.key), ['lang', 'lang', 'slide', 'slide', 'slide']);
  assert.deepEqual(kept.map((p) => p.value), ['en', 'fr', '2', '', '6']);
  assert.equal(canonicalAllowedQuery(CANONICAL_HISTORY_SEARCH), CANONICAL_SHARED_QUERY);
});

test('projectAllowed 对常见追踪/私有参数一律剔除（只做最小化，不做绕过）', () => {
  const dirty =
    '?lang=fr&slide=1&speaker=' + encodeURIComponent(SECRET_SEAT_NAME) +
    '&from=' + encodeURIComponent(SECRET_SOURCE_URL) +
    '&token=abc&utm_source=x&callback=cb&email=a@b.test&Lang=en';
  assert.equal(canonicalAllowedQuery(dirty), 'lang=fr&slide=1');
});

test('键名大小写敏感：Lang/LANG 不属于许可项', () => {
  assert.equal(canonicalAllowedQuery('?Lang=fr&LANG=fr&lang=en'), 'lang=en');
});

test('空查询或仅含非许可键时规范查询为空字符串', () => {
  assert.equal(canonicalAllowedQuery(''), '');
  assert.equal(canonicalAllowedQuery('?'), '');
  assert.equal(canonicalAllowedQuery('?speaker=x&from=y'), '');
  assert.equal(serializePairs([]), '');
});

test('畸形百分号编码不会抛错，且编码结果确定', () => {
  assert.doesNotThrow(() => canonicalAllowedQuery('?lang=fr&slide=%E0%A4&speaker=%zz'));
  assert.equal(
    canonicalAllowedQuery('?lang=fr&slide=%E0%A4&speaker=%zz'),
    'lang=fr&slide=%25E0%25A4',
  );
});

test('序列化-解析往返保持有序对', () => {
  const pairs = projectAllowed(CANONICAL_HISTORY_SEARCH);
  const q = serializePairs(pairs);
  assert.equal(q, CANONICAL_SHARED_QUERY);
  assert.deepEqual(parseOrderedPairs(q), pairs);
});

test('buildShareUrl 产出第一跳地域入口、规范查询与原页码片段', () => {
  const url = buildShareUrl({
    origin: 'http://127.0.0.1:8123/',
    search: CANONICAL_HISTORY_SEARCH,
    hash: CANONICAL_HISTORY_HASH,
  });
  assert.equal(url, `http://127.0.0.1:8123/region/enter?${CANONICAL_SHARED_QUERY}#page=6`);
});

test('buildShareUrl 在无许可查询时不带问号，且保留片段', () => {
  const url = buildShareUrl({ origin: 'http://localhost:8123', search: '?speaker=x', hash: '#page=3' });
  assert.equal(url, 'http://localhost:8123/region/enter#page=3');
});

test('buildShareUrl 输出中私有席位名与内部来源地址零出现（含编码形态）', () => {
  const url = buildShareUrl({
    origin: 'http://127.0.0.1:8123',
    search: CANONICAL_HISTORY_SEARCH,
    hash: CANONICAL_HISTORY_HASH,
  });
  assert.equal(totalMarkerHits(url, secretMarkers()), 0);
  assert.ok(!url.includes(SECRET_SEAT_NAME));
  assert.ok(!url.includes(SECRET_SEAT_TOKEN));
  assert.ok(!url.includes(SECRET_SOURCE_URL));
});

test('片段解析：#page=N 与边界形态', () => {
  assert.equal(extractPageFromHash('#page=6'), 6);
  assert.equal(extractPageFromHash('page=12'), 12);
  assert.equal(extractPageFromHash(''), null);
  assert.equal(extractPageFromHash('#'), null);
  assert.equal(extractPageFromHash('#page='), null);
  assert.equal(extractPageFromHash('#page=abc'), null);
  assert.equal(normalizePageHash('#page=007'), '#page=7');
  assert.equal(normalizePageHash('#other=1'), '#other=1');
  assert.equal(normalizePageHash(''), '');
});

test('resolveEffectiveLang：最后一个非空 lang 裁决，修复历史首值陈旧英文', () => {
  assert.equal(resolveEffectiveLang('?lang=en&lang=fr'), 'fr');
  assert.equal(resolveEffectiveLang('?lang=fr&lang=en'), 'en');
  assert.equal(resolveEffectiveLang('?lang=&lang=fr'), 'fr');
  assert.equal(resolveEffectiveLang('?lang=fr&lang='), 'fr');
  assert.equal(resolveEffectiveLang('?lang='), 'fr');
  assert.equal(resolveEffectiveLang(''), 'fr');
  assert.equal(resolveEffectiveLang('?lang=de'), 'fr'); // 语料仅 fr/en，未知回退主语言
});

test('resolveEffectiveSlide：最后一个纯数字非空值生效', () => {
  assert.equal(resolveEffectiveSlide('?slide=2&slide=&slide=6'), 6);
  assert.equal(resolveEffectiveSlide('?slide=&slide='), null);
  assert.equal(resolveEffectiveSlide('?slide=abc'), null);
  assert.equal(resolveEffectiveSlide('?slide=0'), 0);
  assert.equal(resolveEffectiveSlide(''), null);
});

test('countMarkers 正确统计多形态标记', () => {
  const text = `a ${SECRET_SEAT_NAME} b ${encodeURIComponent(SECRET_SEAT_NAME)} c ${SECRET_SOURCE_URL}`;
  const counts = countMarkers(text, secretMarkers());
  assert.equal(counts[SECRET_SEAT_NAME], 1);
  assert.equal(counts[encodeURIComponent(SECRET_SEAT_NAME)], 1);
  assert.equal(counts[SECRET_SOURCE_URL], 1);
  assert.equal(totalMarkerHits('clean receipt query lang=fr', secretMarkers()), 0);
});

test('两次投影（分享源 -> 落地页再投影）查询逐字节一致，顺序契约成立', () => {
  const first = canonicalAllowedQuery(CANONICAL_HISTORY_SEARCH);
  const second = canonicalAllowedQuery(`?${first}`);
  assert.equal(first, second);
  // 关键：重复值与空值的有序签名在两侧完全相同
  const sig = (q) => parseOrderedPairs(q).map((p) => `${p.key}=${p.value}`).join('|');
  assert.equal(sig(first), 'lang=en|lang=fr|slide=2|slide=|slide=6');
  assert.equal(sig(second), sig(first));
});
