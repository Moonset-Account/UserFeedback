// 单元测试：假定时器 + 可控 fetch，确定性验证控制器行为。
// 运行：node test/controller.test.mjs
import { createSuggestController } from '../public/suggest-controller.js';

const DEBOUNCE = 100;
let failures = 0;

function check(name, cond, detail = '') {
  if (cond) {
    console.log(`✓ ${name}`);
  } else {
    failures++;
    console.error(`✗ ${name}${detail ? ` —— ${detail}` : ''}`);
  }
}

const tick = () => new Promise((r) => setImmediate(r));

function makeHarness() {
  const timers = [];
  let now = 0;
  const calls = []; // 实际派发的查询
  const pending = new Map(); // query -> [{resolve, reject}]
  const renders = [];

  const controller = createSuggestController({
    debounceMs: DEBOUNCE,
    setTimeoutFn: (fn, ms) => {
      const t = { fn, at: now + ms, cancelled: false, fired: false };
      timers.push(t);
      return t;
    },
    clearTimeoutFn: (t) => {
      t.cancelled = true;
    },
    fetchSuggestions: (q) => {
      calls.push(q);
      return new Promise((resolve, reject) => {
        const arr = pending.get(q) || [];
        arr.push({ resolve, reject });
        pending.set(q, arr);
      });
    },
    onRender: (s) => renders.push(s),
  });

  return {
    controller,
    calls,
    renders,
    advance(ms) {
      now += ms;
      for (const t of timers) {
        if (!t.cancelled && !t.fired && t.at <= now) {
          t.fired = true;
          t.fn();
        }
      }
    },
    resolve(q, list) {
      const arr = pending.get(q) || [];
      for (const p of arr) p.resolve(list);
      pending.delete(q);
    },
    reject(q, err) {
      const arr = pending.get(q) || [];
      for (const p of arr) p.reject(err);
      pending.delete(q);
    },
    state: () => controller.getState(),
  };
}

function burst(h, prefix, segments = 32) {
  for (let i = 1; i <= segments; i++) {
    h.controller.onInput(`${prefix}-${String(i).padStart(2, '0')}`);
  }
}

// 1. 同一帧内 32 段输入 → 恰好 1 次远端查询，且为最终值
{
  const h = makeHarness();
  burst(h, 'w1');
  check('同帧连续输入期间不派发请求', h.calls.length === 0);
  h.advance(DEBOUNCE);
  check('同帧 32 段输入仅派发 1 次', h.calls.length === 1, `实际 ${h.calls.length}`);
  check('派发的是最终输入值', h.calls[0] === 'w1-32', h.calls[0]);
}

// 2. 三个有间歇的窗口（各 32 段，共 96 段）→ 合计最多 3 次
{
  const h = makeHarness();
  burst(h, 'w1');
  h.advance(DEBOUNCE + 50);
  burst(h, 'w2');
  h.advance(DEBOUNCE + 50);
  burst(h, 'w3');
  h.advance(DEBOUNCE + 50);
  check(
    '三个窗口合计派发 ≤ 3 次（96 段输入）',
    h.calls.length <= 3,
    `实际 ${h.calls.length}`
  );
  check(
    '每窗口各派发一次最终值',
    JSON.stringify(h.calls) === JSON.stringify(['w1-32', 'w2-32', 'w3-32']),
    JSON.stringify(h.calls)
  );
}

// 3. 乱序响应：先发的慢响应不得覆盖后发的新结果
{
  const h = makeHarness();
  h.controller.onInput('slow');
  h.advance(DEBOUNCE); // 派发 slow
  h.controller.onInput('fast');
  h.advance(DEBOUNCE); // 派发 fast
  h.resolve('fast', ['fast · 候选 1']);
  await tick();
  check('新结果先到时正常展示', h.state().committedQuery === 'fast');
  h.resolve('slow', ['slow · 候选 1']); // 旧响应迟到
  await tick();
  check('迟到的旧响应被丢弃', h.state().committedQuery === 'fast');
  check('候选仍属于当前输入', h.state().suggestions[0] === 'fast · 候选 1');
}

// 4. 清空后旧候选不得复现
{
  const h = makeHarness();
  h.controller.onInput('apple');
  h.advance(DEBOUNCE); // 派发 apple
  h.controller.onInput(''); // 清空
  check('清空后候选立即为空', h.state().suggestions.length === 0);
  check('清空后无已提交查询', h.state().committedQuery === null);
  h.resolve('apple', ['apple · 候选 1']); // 在途响应迟到
  await tick();
  check('清空后迟到响应不复现旧候选', h.state().suggestions.length === 0);
  check('清空后迟到响应不提交查询', h.state().committedQuery === null);
}

// 5. 跨窗口完成的请求不得覆盖新结果（窗口 1 的在途响应在窗口 3 期间到达）
{
  const h = makeHarness();
  burst(h, 'aaa');
  h.advance(DEBOUNCE); // 窗口 1 派发 aaa-32
  burst(h, 'ccc'); // 窗口 3 正在输入（debounce 未触发）
  h.resolve('aaa-32', ['aaa-32 · 候选 1']); // 旧窗口响应跨窗口到达
  await tick();
  check('跨窗口迟到响应不展示', h.state().committedQuery === null);
  h.advance(DEBOUNCE); // 窗口 3 派发 ccc-32
  h.resolve('ccc-32', ['ccc-32 · 候选 1']);
  await tick();
  check('新窗口结果正常展示', h.state().committedQuery === 'ccc-32');
}

// 6. 边界：空输入不产生远端查询
{
  const h = makeHarness();
  h.controller.onInput('');
  h.advance(DEBOUNCE * 5);
  check('空输入不派发请求', h.calls.length === 0);
}

// 7. 清空后重新输入正常工作
{
  const h = makeHarness();
  h.controller.onInput('old');
  h.advance(DEBOUNCE);
  h.controller.onInput('');
  h.controller.onInput('new');
  h.advance(DEBOUNCE);
  h.resolve('new', ['new · 候选 1']);
  await tick();
  check('清空后重新输入可展示', h.state().committedQuery === 'new');
  check('重新输入只派发最终值', JSON.stringify(h.calls) === JSON.stringify(['old', 'new']));
}

// 8. 边界：请求失败不残留旧候选
{
  const h = makeHarness();
  h.controller.onInput('boom');
  h.advance(DEBOUNCE);
  h.reject('boom', new Error('network'));
  await tick();
  check('失败后状态为 error', h.state().status === 'error');
  check('失败后候选为空', h.state().suggestions.length === 0);
}

// 9. 边界：窗口末尾“清空再重新输入”只派发最终值
{
  const h = makeHarness();
  burst(h, 'x', 31);
  h.controller.onInput(''); // 清空
  h.controller.onInput('x-final'); // 同帧重新输入
  h.advance(DEBOUNCE);
  check('清空再重输的同帧窗口仅派发 1 次', h.calls.length === 1, `实际 ${h.calls.length}`);
  check('派发值为重新输入的内容', h.calls[0] === 'x-final', h.calls[0]);
}

console.log(failures === 0 ? '\n全部通过' : `\n${failures} 项失败`);
process.exit(failures === 0 ? 0 : 1);
