// tests/harness.js
// 极简断言框架：无依赖，Node 与浏览器同构运行。
export const hasDom = typeof document !== 'undefined';

export function makeHarness() {
  const results = [];
  function assert(cond, message) {
    if (!cond) throw new Error(message || '断言失败');
  }
  assert.eq = (actual, expected, message) => {
    const a = JSON.stringify(actual);
    const e = JSON.stringify(expected);
    if (a !== e) throw new Error(message || `相等断言失败\n  expected: ${e}\n  actual:   ${a}`);
  };
  assert.includes = (haystack, needle, message) => {
    if (!String(haystack).includes(needle)) {
      throw new Error(message || `期望包含 ${JSON.stringify(needle)}，实际: ${JSON.stringify(String(haystack).slice(0, 200))}`);
    }
  };
  assert.notIncludes = (haystack, needle, message) => {
    if (String(haystack).includes(needle)) {
      throw new Error(message || `期望不包含 ${JSON.stringify(needle)}`);
    }
  };

  async function run(name, fn, needsDom = false) {
    if (needsDom && !hasDom) {
      results.push({ name, status: 'skipped', detail: 'Node 环境无 DOM，仅在浏览器内执行' });
      return;
    }
    const started = Date.now();
    try {
      await fn(assert);
      results.push({ name, status: 'pass', ms: Date.now() - started });
    } catch (err) {
      results.push({ name, status: 'fail', ms: Date.now() - started, detail: err && err.message ? err.message : String(err) });
    }
  }

  return { results, run, assert };
}

// 深度链合成图：20000 个公开节点串成一条链，验证迭代遍历不栈溢出且线性完成。
export function buildDeepChainDoc(depth = 20000) {
  const footnotes = [];
  for (let i = 1; i <= depth; i += 1) {
    footnotes.push({
      id: `fn-${i}`,
      visibility: 'public',
      chapter: '合成',
      body: `链节点 ${i}`,
      refs: i < depth ? [`fn-${i + 1}`] : [],
    });
  }
  return {
    title: '深度链性能图（合成）',
    paragraphs: [{ id: 'p-1', segments: [{ type: 'ref', footnoteId: 'fn-1' }] }],
    footnotes,
  };
}
