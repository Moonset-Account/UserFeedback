// Real assertion harness shared by the browser page and the Node runner.
// Every check is executed against the live local HTTP server; nothing here is
// mocked or hard-coded to pass.

import { getConfig, meter, _resetInflight } from "./http.js";
import { NaiveSubtitleStore, CachedSubtitleStore } from "./stores.js";
import { buildSeekPlan } from "./seekplan.js";
import { findSegmentIndex, previousSegmentIndex } from "./segments.js";

const FILE_BYTES = 64;
const SEEK_COUNT = 32;
const LANGUAGES = ["zh", "en"];

function assert(condition, message) {
  if (!condition) throw new Error(`断言失败: ${message}`);
}

function roughlyEqual(a, b, eps = 1e-9) {
  return Math.abs(a - b) <= eps;
}

async function loadScenario(base, scenario) {
  const config = await getConfig(`${base}/data/${scenario}/config.json`);
  assert(
    config.segmentCount === config.boundaries.length - 1,
    `${scenario}: 段数与边界数一致`
  );
  const durations = config.boundaries
    .slice(1)
    .map((b, i) => b - config.boundaries[i]);
  assert(
    new Set(durations).size === durations.length,
    `${scenario}: 四段时间长度互不相等 (${durations.join(", ")})`
  );
  return config;
}

async function runRound(StoreClass, base, config, language) {
  meter.reset();
  _resetInflight();
  const store = new StoreClass({
    base,
    scenario: config.scenario,
    language,
    boundaries: config.boundaries,
  });
  const plan = buildSeekPlan(config.boundaries);
  assert(plan.length === SEEK_COUNT, `拖动次数恰为 ${SEEK_COUNT}`);

  const results = [];
  for (const step of plan) {
    const out = await store.seek(step.time);
    results.push({ ...step, ...out });
  }
  return { plan, results, meter: { ...meter, urls: [...meter.urls] } };
}

function verifyRound(round, config, language, expectCached) {
  const { plan, results, meter: m } = round;
  const boundaries = config.boundaries;
  const n = config.segmentCount;

  // 1. Every seek returns a current sentence.
  assert(results.length === SEEK_COUNT, `${language}: 返回 32 次结果`);
  for (const r of results) {
    assert(r.current !== null && r.current !== undefined,
      `${language} seek#${r.order}: 必须返回当前句`);
  }

  // 2. First seek lands exactly on the start of segment 1 and still returns
  //    the tail sentence of the preceding segment.
  const first = results[0];
  assert(
    roughlyEqual(first.time, boundaries[1]),
    `${language}: 首次拖动落在段首 t=${boundaries[1]}，实际 ${first.time}`
  );
  assert(
    findSegmentIndex(first.time, boundaries) === 1,
    `${language}: 首次落点的当前段为第 2 段（索引 1）`
  );
  assert(
    first.previous !== null && first.previous.segment === 1,
    `${language}: 段首落点必须找到上一段(第1段)的尾句`
  );

  // 3. Previous/current correctness for every seek, incl. boundary sides.
  for (const r of results) {
    const curIdx = findSegmentIndex(r.time, boundaries);
    const prevIdx = previousSegmentIndex(curIdx);
    assert(r.current.segment === curIdx + 1,
      `${language} seek#${r.order} t=${r.time}: 当前段编号正确`);
    if (prevIdx < 0) {
      assert(r.previous === null,
        `${language} seek#${r.order}: 首段之前没有上一句`);
    } else {
      assert(r.previous !== null && r.previous.segment === prevIdx + 1,
        `${language} seek#${r.order}: 前一句来自第 ${prevIdx + 1} 段`);
      assert(r.previous.end <= r.current.start + 1e-9,
        `${language} seek#${r.order}: 前一句时间上紧邻当前句`);
    }
  }

  // 4. External read budget. A single-language store can touch at most the
  //    n segment files of that language; across both languages the total
  //    number of fixture files is n * 2 (the problem's 512-byte ceiling).
  const perLanguageCap = n * FILE_BYTES;
  if (expectCached) {
    assert(
      m.bytes <= perLanguageCap,
      `${language} 缓存轮: 外部读取 ${m.bytes}B <= 单语言上限 ${perLanguageCap}B`
    );
    assert(
      new Set(m.urls).size === m.urls.length,
      `${language} 缓存轮: 同一文件没有被重复下载`
    );
  } else {
    // Naive: 32 seeks x two segment files x 64B = 4096B, and repeats exist.
    const expected = SEEK_COUNT * 2 * FILE_BYTES;
    assert(
      m.bytes === expected,
      `${language} 朴素轮: 外部读取 ${m.bytes}B == 基线 ${expected}B`
    );
    assert(
      m.requests === SEEK_COUNT * 2,
      `${language} 朴素轮: 请求数 ${m.requests} == ${SEEK_COUNT * 2}`
    );
    assert(
      new Set(m.urls).size < m.urls.length,
      `${language} 朴素轮: 同一段确实被重复下载`
    );
  }
}

// Cross-language checks: same segment, different content; independent caches.
function verifyLanguages(zhRound, enRound) {
  assert(zhRound.results.length === enRound.results.length,
    "中英文轮次拖动次数一致");
  for (let i = 0; i < zhRound.results.length; i += 1) {
    const zh = zhRound.results[i];
    const en = enRound.results[i];
    assert(roughlyEqual(zh.time, en.time),
      `seek#${i + 1}: 中英文落点时间一致`);
    assert(zh.current.segment === en.current.segment,
      `seek#${i + 1}: 中英文定位到同一段`);
    assert(zh.current.text !== en.current.text,
      `seek#${i + 1}: 同一段的中英文内容不同`);
    if (zh.previous && en.previous) {
      assert(zh.previous.text !== en.previous.text,
        `seek#${i + 1}: 前一句的中英文内容不同`);
    }
  }
}

export async function runScenario(base, scenario) {
  const config = await loadScenario(base, scenario);
  const checks = [];
  const record = (name, pass, detail) => checks.push({ name, pass, detail });

  // ---- Naive baseline (no cache) ----
  const naiveZh = await runRound(NaiveSubtitleStore, base, config, "zh");
  const naiveEn = await runRound(NaiveSubtitleStore, base, config, "en");
  try {
    verifyRound(naiveZh, config, "zh", false);
    record("朴素基线 zh: 32 次拖动读回 4096 字节且同段重复下载", true,
      `${naiveZh.meter.bytes} 字节 / ${naiveZh.meter.requests} 次请求`);
  } catch (e) { record(e.message, false); throw e; }
  try {
    verifyRound(naiveEn, config, "en", false);
    record("朴素基线 en: 32 次拖动读回 4096 字节且同段重复下载", true,
      `${naiveEn.meter.bytes} 字节 / ${naiveEn.meter.requests} 次请求`);
  } catch (e) { record(e.message, false); throw e; }

  // ---- Cached implementation ----
  const cachedZh = await runRound(CachedSubtitleStore, base, config, "zh");
  const cachedEn = await runRound(CachedSubtitleStore, base, config, "en");
  const perLanguageCap = config.segmentCount * FILE_BYTES; // 4 x 64 = 256B
  const allFilesCap = config.segmentCount * LANGUAGES.length * FILE_BYTES; // 512B
  try {
    verifyRound(cachedZh, config, "zh", true);
    record("缓存实现 zh: 整轮零重复下载，单语言 <= 256B（全部 8 份上限 512B）", true,
      `${cachedZh.meter.bytes} 字节 / ${cachedZh.meter.requests} 次请求 (单语言上限 ${perLanguageCap}B)`);
  } catch (e) { record(e.message, false); throw e; }
  try {
    verifyRound(cachedEn, config, "en", true);
    record("缓存实现 en: 整轮零重复下载，单语言 <= 256B（全部 8 份上限 512B）", true,
      `${cachedEn.meter.bytes} 字节 / ${cachedEn.meter.requests} 次请求 (单语言上限 ${perLanguageCap}B)`);
  } catch (e) { record(e.message, false); throw e; }

  // ---- Language independence and differing content ----
  try {
    verifyLanguages(cachedZh, cachedEn);
    record("中英文同段内容不同、落点一致、缓存按语言独立", true);
  } catch (e) { record(e.message, false); throw e; }

  // ---- Edge cases: t=0 and the very last millisecond ----
  const edgeStore = new CachedSubtitleStore({
    base, scenario, language: "zh", boundaries: config.boundaries,
  });
  meter.reset();
  _resetInflight();
  const atZero = await edgeStore.seek(config.boundaries[0]);
  assert(atZero.previous === null, "t=0 落在首段: 不存在上一句，返回 null");
  assert(atZero.current.segment === 1, "t=0: 当前句为第 1 段");
  const atEnd = await edgeStore.seek(config.boundaries[config.segmentCount]);
  assert(atEnd.current.segment === config.segmentCount,
    "末段结束时刻: 当前句仍为最后一段");
  assert(atEnd.previous !== null &&
    atEnd.previous.segment === config.segmentCount - 1,
    "末段结束时刻: 前一句为相邻的上一段");
  record("边界条件: 首段起点无上一句、末段结束时刻不越界", true);

  // ---- Boundary switch detail: 1ms before/at/after an internal boundary ----
  const b = config.boundaries[1];
  const bStore = new CachedSubtitleStore({
    base, scenario, language: "en", boundaries: config.boundaries,
  });
  const before = await bStore.seek(b - 0.001);
  const exact = await bStore.seek(b);
  const after = await bStore.seek(b + 0.001);
  assert(before.current.segment === 1, "边界前 1ms: 仍属于上一段");
  assert(exact.current.segment === 2 && exact.previous.segment === 1,
    "正好落在段首: 当前句切到新段，前一句为上一段尾句");
  assert(after.current.segment === 2, "边界后 1ms: 属于新段");
  record("边界切换: 段首前/正落点/后 1ms 的前一句与当前句均正确", true);

  return {
    scenario,
    config,
    checks,
    naive: { zh: naiveZh.meter, en: naiveEn.meter },
    cached: { zh: cachedZh.meter, en: cachedEn.meter },
    plan: cachedZh.plan,
    sampleResults: cachedZh.results,
  };
}

export const TEST_CONSTANTS = { FILE_BYTES, SEEK_COUNT, BUDGET: 512 };
