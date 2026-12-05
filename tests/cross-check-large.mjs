// tests/cross-check-large.mjs
//
// 更大规模的离线随机对拍：4 个网关状态、4 个段、每帧 1~3 条可选规则，
// 参考实现与 src/termination.mjs 独立实现、结论必须一致。
// 运行：node tests/cross-check-large.mjs
import assert from 'node:assert/strict';
import { checkTermination } from '../src/termination.mjs';
import { referenceDecide, makeRng, TERMINAL } from './cross-check-helpers.mjs';

const STATES = ['q0', 'q1', 'q2', 'q3'];

function randomSystem(rng) {
  const dictionary = ['a', 'b', 'c', 'd'];
  const rules = [];
  let id = 0;
  for (const state of STATES) {
    for (const head of dictionary) {
      const choices = 1 + Math.floor(rng() * 3); // 1~3 条可选规则
      for (let i = 0; i < choices; i++) {
        const roll = rng();
        const nextState =
          roll < 0.2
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
const started = Date.now();

for (let seed = 1; seed <= 500; seed++) {
  const rng = makeRng(seed * 104729 + 7);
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

const elapsed = Date.now() - started;
console.log(
  `large cross-check total=${total} matched=${matched} histogram=${JSON.stringify(hist)} elapsedMs=${elapsed}`
);
if (mismatches.length > 0) {
  console.error('mismatches:', JSON.stringify(mismatches.slice(0, 5), null, 2));
}
assert.equal(mismatches.length, 0);
assert.ok(hist.divergent > 0 && hist.terminating > 0 && hist.stuck > 0);
assert.ok(elapsed < 15000, '500 个较大系统应在 15s 内完成');
console.log('large cross-check OK');
