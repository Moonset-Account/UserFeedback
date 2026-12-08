// 浏览器测试台：复用同一套共享套件，并追加只能在真实 DOM 中完成的核验。
import { runSuite } from './suite.mjs';
import { renderLegalList } from '../src/render.mjs';
import {
  sample32,
  sampleReverse45,
  nestedSample,
  resetSample,
  injectionSample,
  largeList,
} from '../src/fixtures.mjs';

export function runBrowserTests() {
  const results = [];
  let passCount = 0;
  let failCount = 0;

  const env = {
    test(name, fn) {
      try {
        fn();
        results.push({ name, ok: true });
        passCount += 1;
      } catch (error) {
        results.push({ name, ok: false, error: String(error && error.message ? error.message : error) });
        failCount += 1;
      }
    },
    assertEqual(actual, expected, message) {
      const a = JSON.stringify(actual);
      const e = JSON.stringify(expected);
      if (a !== e) throw new Error(`${message || 'assertEqual'}：期望 ${e}，实际 ${a}`);
    },
    assertTrue(value, message) {
      if (value !== true) throw new Error(`${message || 'assertTrue'}：实际 ${JSON.stringify(value)}`);
    },
    assertFalse(value, message) {
      if (value !== false) throw new Error(`${message || 'assertFalse'}：实际 ${JSON.stringify(value)}`);
    },
    now: () => performance.now(),
    results: () => results,
  };

  runSuite(env);

  // ---- DOM 专属核验 ----
  const stage = document.getElementById('dom-stage');

  env.test('DOM：32 条渲染后公开 DOM 中内部条目数为零', () => {
    renderLegalList(stage, sample32());
    env.assertEqual(stage.querySelectorAll('li').length, 24);
    env.assertTrue(!stage.innerHTML.includes('内部条目'), '内部条文文字不得出现在 innerHTML');
    env.assertTrue(!stage.innerHTML.includes('internal'), 'internal 字样不得出现在 DOM');
  });

  env.test('DOM：每个 li 的 value 属性等于模型法定条号', () => {
    const rendered = Array.from(stage.querySelectorAll(':scope > ol > li')).map((li) => li.value);
    const expected = [];
    for (let i = 1; i <= 32; i += 1) if (i % 4 !== 0) expected.push(i);
    env.assertEqual(rendered, expected);
  });

  env.test('DOM：原生列表标记（getMarker 不可用时退化为属性核验）保持法定条号', () => {
    const first = stage.querySelector(':scope > ol > li');
    env.assertEqual(first.value, 1);
    const afterGap = stage.querySelectorAll(':scope > ol > li')[3];
    env.assertEqual(afterGap.value, 5);
  });

  env.test('DOM：45 条倒序回放，ol.reversed 为真且首条 value=45、末条 value=1', () => {
    renderLegalList(stage, sampleReverse45());
    const ol = stage.querySelector('ol');
    env.assertTrue(ol.reversed);
    env.assertEqual(ol.querySelector('li').value, 45);
    const last = ol.querySelectorAll('li');
    env.assertEqual(last[last.length - 1].value, 1);
    env.assertEqual(stage.querySelectorAll('li').length, 34);
  });

  env.test('DOM：嵌套 ol 独立编号，子层不借外层号', () => {
    renderLegalList(stage, nestedSample());
    const outer = stage.querySelector(':scope > ol');
    const nestedOls = outer.querySelectorAll(':scope > li > ol');
    env.assertEqual(nestedOls.length, 2);
    env.assertEqual(Array.from(nestedOls[0].children).map((li) => li.value), [10, 12]);
    env.assertEqual(Array.from(nestedOls[1].children).map((li) => li.value), [3, 2]);
    env.assertTrue(nestedOls[1].reversed);
  });

  env.test('DOM：重置清单渲染值 [1,2,50,51,53]', () => {
    renderLegalList(stage, resetSample());
    env.assertEqual(Array.from(stage.querySelectorAll(':scope > ol > li')).map((li) => li.value), [1, 2, 50, 51, 53]);
  });

  env.test('DOM：注入载荷按纯文本转义，无脚本/事件处理器生效', () => {
    window.__xssFired = false;
    renderLegalList(stage, injectionSample());
    env.assertEqual(stage.querySelectorAll('script').length, 0);
    env.assertEqual(stage.querySelectorAll('img').length, 0);
    env.assertTrue(stage.textContent.includes('onerror'), '载荷文字本身应可见（纯文本）');
    env.assertTrue(stage.innerHTML.includes('&lt;img'), '尖括号已被转义');
    env.assertFalse(window.__xssFired, '注入代码不得执行');
  });

  env.test('DOM 性能：10000 条完整渲染在 1500ms 内完成', () => {
    const input = largeList(10000, true);
    const began = performance.now();
    renderLegalList(stage, input);
    const elapsed = performance.now() - began;
    env.assertTrue(stage.querySelectorAll('li').length > 9000);
    env.assertTrue(elapsed < 1500, `实际渲染耗时 ${elapsed.toFixed(1)}ms 超过 1500ms`);
    document.getElementById('perf-ms').textContent = `${elapsed.toFixed(1)} ms（10000 条输入，含约 2500 内部项）`;
  });

  return { results, passCount, failCount };
}
