// tests/cross-check.mjs
//
// 独立交叉验证（离线、合成数据）：
//  - 朴素参考实现见 cross-check-helpers.mjs（迭代 DFS，路径局部环检测，
//    不引用 src/ 的任何摘要/不动点逻辑）。
//  - 与 src/termination.mjs 的 checkTermination 结论对拍。
// 运行：node tests/cross-check.mjs
import assert from 'node:assert/strict';
import { checkTermination } from '../src/termination.mjs';
import { referenceDecide, makeRng, TERMINAL } from './cross-check-helpers.mjs';

const STATES = ['q0', 'q1'];

function randomSystem(rng) {
  const dictionary = ['a', 'b', 'c'];
  const rules = [];
  let id = 0;
  for (const state of STATES) {
    for (const head of dictionary) {
      const choices = 1 + Math.floor(rng() * 2); // 1~2 条可选规则
      for (let i = 0; i < choices; i++) {
        const roll = rng();
        const nextState =
          roll < 0.25
            ? TERMINAL[Math.floor(rng() * TERMINAL.length)]
            : STATES[Math.floor(rng() * STATES.length)];
        const len = Math.floor(rng() * 3); // 0~2 个替换段
        const replacementSegments = Array.from({ length: len }, () =>
          dictionary[Math.floor(rng() * dictionary.length)]
        );
        rules.push({
          id: `r${id++}`,
          gatewayState: state,
          headSegment: head,
          nextGatewayState: nextState,
          replacementSegments,
        });
      }
    }
  }
  return { dictionary, rules };
}

let total = 0;
let matched = 0;
const mismatches = [];
const hist = { terminating: 0, divergent: 0, stuck: 0 };

for (let seed = 1; seed <= 400; seed++) {
  const rng = makeRng(seed * 7919 + 13);
  const { dictionary, rules } = randomSystem(rng);
  const start = [dictionary[Math.floor(rng() * dictionary.length)]];
  const ref = referenceDecide(rules, 'q0', start);
  const out = checkTermination({
    segmentDictionary: dictionary,
    initialState: 'q0',
    rules,
    startTopics: [start],
  });
  const got = out.results[0].reason === 'all-branches-terminal' ? 'terminating' : out.results[0].reason;
  total += 1;
  hist[ref] += 1;
  if (got === ref) matched += 1;
  else mismatches.push({ seed, ref, got, start });
}

console.log(`cross-check total=${total} matched=${matched} referenceHistogram=${JSON.stringify(hist)}`);
if (mismatches.length > 0) {
  console.error('mismatches:', JSON.stringify(mismatches.slice(0, 5), null, 2));
}
assert.equal(mismatches.length, 0, '帧摘要算法必须与朴素 DFS 参考实现结论一致');

// 随机样本中三类结果都实际出现过，保证对拍覆盖面
assert.ok(hist.divergent > 0, '随机样本中应出现发散案例');
assert.ok(hist.terminating > 0, '随机样本中应出现终止案例');
assert.ok(hist.stuck > 0, '随机样本中应出现卡死案例');
console.log('cross-check OK: 三类裁决均在随机样本中出现且与参考实现一致');
