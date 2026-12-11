import Reassembler, { STATUS } from '../src/reassembler.js';

const results = [];
function check(name, cond, extra = '') {
  results.push({ name, ok: !!cond, extra });
}

// 1) Public sample: A gets 2,2,0,1; B gets 0,1 interleaved.
{
  const r = new Reassembler({ sink() {} });
  const a2 = r.deliver('A', 2, 'A-2');
  check('A#2 先到不公布', a2.status === STATUS.BUFFERED, a2.status);
  check('A#2 缓冲后保留数=1', r.retainedFullBodies() === 1, r.retainedFullBodies());

  const a2b = r.deliver('A', 2, 'A-2');
  check('A#2 重投为 duplicate', a2b.status === STATUS.DUPLICATE, a2b.status);
  check('两次 A#2 只占一个正文', r.retainedFullBodies() === 1, r.retainedFullBodies());

  const a0 = r.deliver('A', 0, 'A-0');
  check('A#0 公布但 A#2 仍等待', a0.status === STATUS.PUBLISHED && a0.publishedIndexes.join() === '0', JSON.stringify(a0.publishedIndexes));
  check('A#2 未被提前公布', r.publishedIndexesFor('A').join() === '0', r.publishedIndexesFor('A').join());

  const b0 = r.deliver('B', 0, 'B-0');
  const b1 = r.deliver('B', 1, 'B-1');
  check('B 照常前进', b0.status === STATUS.PUBLISHED && b1.status === STATUS.PUBLISHED, `${b0.status}/${b1.status}`);
  check('A 缺口期间 B 已 0,1', r.publishedIndexesFor('B').join() === '0,1', r.publishedIndexesFor('B').join());

  const a1 = r.deliver('A', 1, 'A-1');
  check('A#1 到达后 A 连发 1,2', a1.publishedIndexes.join() === '1,2', a1.publishedIndexes.join());
  check('A 前缀 0..2', r.publishedIndexesFor('A').join() === '0,1,2', r.publishedIndexesFor('A').join());
  check('缓冲清零', r.retainedFullBodies() === 0, r.retainedFullBodies());
}

// 2) Same number in different batches is independent.
{
  const r = new Reassembler({ sink() {} });
  r.deliver('A', 0, 'a0');
  const b0 = r.deliver('B', 0, 'b0');
  check('不同批同号独立', b0.status === STATUS.PUBLISHED, b0.status);
}

// 3) Same number, different body is rejected, original preserved.
{
  const r = new Reassembler({ sink() {} });
  r.deliver('A', 0, 'orig');
  const bad = r.deliver('A', 0, 'changed');
  check('已公布同号异文被拒', bad.status === STATUS.BODY_MISMATCH, bad.status);
  check('下游仍只有一条', r.seq === 1, r.seq);
}

// 4) Buffered same-number different body rejected, original kept.
{
  const r = new Reassembler({ sink() {} });
  r.deliver('A', 2, 'two');
  const bad = r.deliver('A', 2, 'two-changed');
  check('缓冲同号异文被拒', bad.status === STATUS.BODY_MISMATCH, bad.status);
  check('保留仍为1', r.retainedFullBodies() === 1, r.retainedFullBodies());
  r.deliver('A', 1, 'one');
  const last = r.deliver('A', 0, 'zero');
  check('补洞后公布 0,1,2', last.publishedIndexes.join() === '0,1,2', last.publishedIndexes.join());
}

// 5) Invalid input is rejected and does not create a batch.
{
  const r = new Reassembler({ sink() {} });
  for (const args of [['', 0, 'x'], ['A', -1, 'x'], ['A', 1.5, 'x'], ['A', 0, ''], [null, 0, 'x']]) {
    const res = r.deliver(...args);
    check(`非法拒绝 ${JSON.stringify(args)}`, res.status === STATUS.INVALID, res.status);
  }
  check('非法输入未建批', r.batches.size === 0, r.batches.size);
}

// 6) Retained never exceeds distinct gapped messages, even under replay storm.
{
  const r = new Reassembler({ sink() {} });
  const queue = [];
  for (let round = 0; round < 50; round += 1) {
    queue.push(['A', 5, 'a5']);
    queue.push(['B', 3, 'b3']);
    queue.push(['A', 5, 'a5']);
  }
  queue.push(['A', 0, 'a0']);
  let everExceeded = false;
  for (const m of queue) {
    r.deliver(...m);
    if (r.retainedFullBodies() > r.pendingDistinct()) everExceeded = true;
  }
  check('重复不增加保留', !everExceeded, String(r.retainedFullBodies()));
  check('风暴后仅 2 条缓冲', r.retainedFullBodies() === 2, r.retainedFullBodies());
  check('峰值=2', r.peakRetained === 2, r.peakRetained);
}

// 7) Overflow cap.
{
  const r = new Reassembler({ sink() {}, maxPendingPerBatch: 2 });
  r.deliver('A', 3, 'a3');
  r.deliver('A', 4, 'a4');
  const over = r.deliver('A', 5, 'a5');
  check('缓冲满时拒绝溢出', over.status === STATUS.OVERFLOW, over.status);
}

// 8) A long gap in one batch does not block another; large index safe.
{
  const r = new Reassembler({ sink() {} });
  r.deliver('A', 1000, 'a1000');
  for (let i = 0; i < 5; i += 1) r.deliver('B', i, `b${i}`);
  check('A 大缺口时 B 全前进', r.publishedIndexesFor('B').join() === '0,1,2,3,4', r.publishedIndexesFor('B').join());
  check('A 停在 0', r.publishedIndexesFor('A').join() === '', r.publishedIndexesFor('A').join());
}

// 9) Long-after reconnect: a body change on a published number is still caught.
{
  const r = new Reassembler({ sink() {} });
  for (let i = 0; i < 3000; i += 1) r.deliver('A', i, `a${i}`);
  const late = r.deliver('A', 7, 'a7');
  const lateBad = r.deliver('A', 7, 'a7-changed');
  check('很久之后重送同文仍为 duplicate', late.status === STATUS.DUPLICATE, late.status);
  check('很久之后同号异文仍被拒', lateBad.status === STATUS.BODY_MISMATCH, lateBad.status);
}

// 10) A finite digest window is honoured when configured.
{
  const r = new Reassembler({ sink() {}, digestWindow: 2 });
  for (let i = 0; i < 5; i += 1) r.deliver('A', i, `a${i}`);
  check('有限窗口内仍检测异文', r.deliver('A', 4, 'a4-x').status === STATUS.BODY_MISMATCH);
  check('窗口外的旧号仅按同号接受', r.deliver('A', 0, 'a0-x').status === STATUS.DUPLICATE);
}

// 11) pendingDistinct is computed independently of the buffer map.
{
  const r = new Reassembler({ sink() {} });
  r.deliver('A', 1, 'a1');
  r.deliver('A', 3, 'a3');
  r.deliver('B', 5, 'b5');
  check('不同缺口消息数=3', r.pendingDistinct() === 3, r.pendingDistinct());
  check('保留正文数不超过它', r.retainedFullBodies() <= r.pendingDistinct(), r.retainedFullBodies());
  r.deliver('A', 0, 'a0');
  check('补洞后 A 只剩 #3 待收', r.pendingDistinct() === 2, r.pendingDistinct());
  check('保留数同步为 2', r.retainedFullBodies() === 2, r.retainedFullBodies());
}

let failed = 0;
for (const result of results) {
  if (!result.ok) failed += 1;
  console.log(`${result.ok ? 'PASS' : 'FAIL'}  ${result.name}${result.extra ? `  [${result.extra}]` : ''}`);
}
console.log(`\n${results.length - failed}/${results.length} passed`);
if (failed) process.exit(1);
