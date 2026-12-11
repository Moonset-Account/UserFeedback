import Reassembler, { STATUS } from '../src/reassembler.js';

const results = [];
function check(name, cond, extra = '') {
  results.push({ name, ok: !!cond, extra });
}

// --- Throughput: 200k deliveries across 4 batches, heavily duplicated ------
{
  const r = new Reassembler({ sink() {} });
  const deliveries = 200_000;
  const started = performance.now();
  let duplicates = 0;
  let overBudget = false;

  for (let i = 0; i < deliveries; i += 1) {
    const batch = ['A', 'B', 'C', 'D'][i % 4];
    // Publish in order but re-send each number 4 times and add a tail burst.
    const index = Math.floor(i / 4) % 5000;
    const receipt = r.deliver(batch, index, `${batch}-${index}`);
    if (receipt.status === STATUS.DUPLICATE) duplicates += 1;
    // Budget rule: retained full bodies must never exceed the number of
    // distinct messages still waiting behind a gap.
    if (r.retainedFullBodies() > r.pendingDistinct()) overBudget = true;
  }
  const elapsed = performance.now() - started;
  const perMessage = elapsed / deliveries;

  check('投递过程中保留数始终不超过不同缺口消息数', !overBudget, String(r.retainedFullBodies()));
  check('吞吐 ≥ 20k 条/秒', perMessage < 0.05, `${perMessage.toFixed(4)} ms/条`);
  check('重复被正确识别', duplicates > 0, duplicates);
  check('峰值保留有界', r.peakRetained <= 4, r.peakRetained);
  console.log(`  吞吐：${(1000 / perMessage).toFixed(0)} 条/秒（${elapsed.toFixed(0)} ms / ${deliveries} 条）`);
}

// --- Long replay storm must not grow retained memory ------------------------
{
  const r = new Reassembler({ sink() {} });
  const started = performance.now();
  for (let round = 0; round < 100_000; round += 1) {
    r.deliver('A', 1_000_000, 'far-ahead');
    r.deliver('B', 0, 'b0');
  }
  const elapsed = performance.now() - started;
  check('10 万轮重送后保留仍为 1（B#0 已发布，仅 A 的远号待收）', r.retainedFullBodies() === 1, r.retainedFullBodies());
  check('10 万轮重送峰值仍为 1', r.peakRetained === 1, r.peakRetained);
  check('重送风暴耗时可接受', elapsed < 3000, `${elapsed.toFixed(0)} ms`);
  console.log(`  风暴耗时：${elapsed.toFixed(0)} ms`);
}

// --- Gap fill is O(k) in the number of newly publishable messages ---------
{
  const r = new Reassembler({ sink() {} });
  for (let i = 0; i < 5000; i += 1) r.deliver('A', i, `a${i}`); // publishes immediately
  const started = performance.now();
  r.deliver('A', 5000, 'a5000');
  const elapsed = performance.now() - started;
  check('连续公布不随历史长度线性变慢', elapsed < 20, `${elapsed.toFixed(2)} ms`);
}

let failed = 0;
for (const result of results) {
  if (!result.ok) failed += 1;
  console.log(`${result.ok ? 'PASS' : 'FAIL'}  ${result.name}${result.extra ? `  [${result.extra}]` : ''}`);
}
console.log(`\n${results.length - failed}/${results.length} performance checks passed`);
if (failed) process.exitCode = 1;
