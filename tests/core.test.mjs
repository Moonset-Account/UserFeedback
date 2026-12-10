import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';
import { fileURLToPath } from 'node:url';

const require = createRequire(import.meta.url);
const HERE = path.dirname(fileURLToPath(import.meta.url));
const ROOT = path.resolve(HERE, '..');
const Core = require(path.join(ROOT, 'site/js/core.js'));

const demo = JSON.parse(fs.readFileSync(path.join(ROOT, 'site/data/demo.json'), 'utf8'));
const swap = JSON.parse(fs.readFileSync(path.join(ROOT, 'site/data/swap.json'), 'utf8'));

/* ------------ 内存版 fetch：与浏览器 fetch(Response) 语义对齐的替身 ------------ */

function diskFetch(root) {
  const ledger = [];
  const fn = async (url, init) => {
    const clean = String(url).replace(/^\/+/, '');
    const file = path.resolve(root, clean);
    if (!file.startsWith(path.resolve(root) + path.sep)) {
      ledger.push({ url, status: 400, bytes: 0 });
      return new Response('bad path', { status: 400 });
    }
    if (!fs.existsSync(file)) {
      ledger.push({ url, status: 404, bytes: 0 });
      return new Response('not found', { status: 404 });
    }
    const buf = fs.readFileSync(file);
    ledger.push({ url, status: 200, bytes: buf.length });
    return new Response(buf, {
      status: 200,
      headers: { 'content-length': String(buf.length) },
    });
  };
  fn.ledger = ledger;
  return fn;
}

/* ------------ 清单 ------------ */

test('demo 清单通过校验：37 个印位，3 份内容地址，交错引用', () => {
  const errors = Core.validateManifest(demo);
  assert.deepEqual(errors, []);
  assert.equal(demo.slots.length, 37);
  assert.equal(demo.revisions.length, 3);
  const addrs = new Set(demo.slots.map((s) => s.addr));
  assert.equal(addrs.size, 3, '冷开只应涉及三份地址');
  // 每个地址都被多个印位使用
  for (const addr of addrs) {
    const n = demo.slots.filter((s) => s.addr === addr).length;
    assert.ok(n >= 2, `${addr} 应被多个印位引用，实际 ${n}`);
  }
});

test('demo 清单存在同名不同修订、以及同修订不同显示名', () => {
  const byName = new Map();
  for (const s of demo.slots) {
    const rev = demo.revisions.find((r) => r.addr === s.addr).rev;
    if (!byName.has(s.name)) byName.set(s.name, new Set());
    byName.get(s.name).add(rev);
  }
  const sameNameDifferentRev = [...byName.entries()].filter(([, revs]) => revs.size > 1);
  assert.ok(sameNameDifferentRev.length >= 1, '应存在同名不同修订');

  const byRev = new Map();
  for (const s of demo.slots) {
    const rev = demo.revisions.find((r) => r.addr === s.addr).rev;
    if (!byRev.has(rev)) byRev.set(rev, new Set());
    byRev.get(rev).add(s.name);
  }
  const sameRevDifferentName = [...byRev.values()].some((names) => names.size > 1);
  assert.ok(sameRevDifferentName, '应存在同修订不同显示名');
});

test('清单校验会拒绝被两版共用的内容地址', () => {
  const bad = JSON.parse(JSON.stringify(demo));
  bad.revisions[1].addr = bad.revisions[0].addr;
  const errors = Core.validateManifest(bad);
  assert.ok(errors.some((e) => e.includes('共用')), errors.join('；'));
});

test('清单校验会拒绝指向未知地址的印位、重复印位与非法修订号', () => {
  const bad = JSON.parse(JSON.stringify(demo));
  bad.slots[0].addr = 'cffffffff-9999';
  bad.slots.push({ ...bad.slots[1] });
  bad.revisions[0].rev = 'rev-3';
  const errors = Core.validateManifest(bad);
  assert.ok(errors.some((e) => e.includes('地址不在 revisions 中')));
  assert.ok(errors.some((e) => e.includes('印位重复')));
  assert.ok(errors.some((e) => e.includes('rev 非法')));
});

/* ------------ 冷开：去重与字节预算 ------------ */

test('冷开 37 印位：封面只下载 3 次，正文 3 次，响应字节各 6144', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);

  assert.equal(state.slots.length, 37);
  assert.equal(state.slots.filter((s) => s.phase === 'stable').length, 37,
    state.slots.filter((s) => s.phase !== 'stable').map((s) => s.id + ':' + s.error).join(','));

  const coverGets = fetchImpl.ledger.filter((e) => /\/cover-/.test(e.url));
  const bodyGets = fetchImpl.ledger.filter((e) => /\/body-/.test(e.url));
  const indexGets = fetchImpl.ledger.filter((e) => /index\.json$/.test(e.url));
  assert.equal(coverGets.length, 3, '封面在网络层只应有 3 次真实下载');
  assert.equal(bodyGets.length, 3, '正文在网络层只应有 3 次真实下载');
  assert.equal(indexGets.length, 3, '地址索引只应请求 3 次');

  assert.equal(state.stats.cover.bytes, 6144);
  assert.equal(state.stats.body.bytes, 6144);
  assert.ok(state.stats.cover.requests === 3);
  assert.ok(state.stats.cover.dedupHits > 0);
  assert.ok(state.stats.body.dedupHits > 0);
  session.dispose();
});

test('冷开后每个印位稳定内容匹配自己当前修订，显示名保持各自', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);

  for (const [i, slot] of state.slots.entries()) {
    const src = demo.slots[i];
    const expectedRev = demo.revisions.find((r) => r.addr === src.addr).rev;
    assert.equal(slot.id, src.id);
    assert.equal(slot.name, src.name, '显示名不得串位');
    assert.equal(slot.rev, expectedRev);
    assert.match(slot.body, new RegExp('^修订 ' + expectedRev + ' '));
    // 正文里的文件自述必须与该修订自己的一致，不能是别的地址的内容
    const expectFile = { r3: 'body-r03.txt', r7: 'body-r07.txt', r12: 'body-r12.txt' }[expectedRev];
    assert.match(slot.body, new RegExp('file=' + expectFile.replace('.', '\\.')));
    assert.match(slot.body, new RegExp('rev=' + expectedRev));
    assert.equal(Buffer.byteLength(slot.body, 'utf8'), 2048);
    assert.equal(slot.coverBytes.byteLength, 2048);
  }
  session.dispose();
});

test('封面内容按修订区分：三个修订的封面哈希互不相同', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);
  const byRev = new Map();
  for (const s of state.slots) byRev.set(s.rev, s.coverHash);
  assert.equal(byRev.size, 3);
  assert.equal(new Set(byRev.values()).size, 3, '不同修订封面应不同');
  session.dispose();
});

/* ------------ 换版：旧地址慢速返回，必须丢弃陈旧响应 ------------ */

test('中途换版：旧地址请求仍在途时被撤销，印位最终稳定在清单当前修订', async () => {
  let releaseSlow;
  const slowGate = new Promise((resolve) => { releaseSlow = resolve; });
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    if (String(url).includes(swap.switched.fromAddr)) {
      await slowGate; // 旧地址的请求一直挂着，模拟旧地址慢速仍在返回
    }
    return base(url, init);
  };

  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const coldPromise = session.setManifest(demo);        // 不等待冷开完成
  const switching = session.setManifest(swap, { reason: '换版' }); // 立刻换版
  await new Promise((r) => setTimeout(r, 10));
  releaseSlow();                                         // 放行旧地址的慢速响应
  await coldPromise;
  const after = await switching;

  const target = after.slots.find((s) => s.id === swap.switched.slotId);
  assert.equal(target.addr, swap.switched.toAddr);
  assert.equal(target.rev, swap.switched.toRev);
  assert.equal(target.phase, 'stable');
  assert.match(target.body, /^修订 r3 /);
  assert.ok(after.staleIgnored >= 1, '旧地址的迟到响应必须被计数为陈旧并丢弃');

  // 换版并入已在用地址，资源缓存命中，不应再下载新封面
  assert.equal(after.stats.cover.requests, 3, '整段会话仍只有三份封面的真实下载');
  assert.equal(after.stats.cover.bytes, 6144, '整段会话封面响应正文合计仍为 6144');
  assert.equal(after.stats.body.bytes, 6144);

  // 换版后所有印位都匹配当前清单
  for (const [i, slot] of after.slots.entries()) {
    const src = swap.slots[i];
    const rev = swap.revisions.find((r) => r.addr === src.addr).rev;
    assert.equal(slot.name, src.name);
    assert.equal(slot.rev, rev);
    assert.equal(slot.phase, 'stable');
  }
  session.dispose();
});

test('换版时旧地址的迟到响应不会覆盖已稳定的新内容', async () => {
  let releaseSlow;
  const gate = new Promise((resolve) => { releaseSlow = resolve; });
  let slowOn = false; // 冷开阶段正常返回，只有换版之后才让旧地址变慢
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    if (slowOn && String(url).includes(swap.switched.fromAddr)) await gate;
    return base(url, init);
  };

  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  await session.setManifest(demo);

  const states = [];
  const unsub = session.subscribe((ev) => {
    if (ev.type === 'state') {
      const s = ev.state.slots.find((x) => x.id === swap.switched.slotId);
      if (s && s.phase === 'stable') states.push(s.rev);
    }
  });
  slowOn = true;
  const switching = session.setManifest(swap, { reason: '换版' });
  setTimeout(releaseSlow, 20);

  const after = await switching;
  unsub();
  const final = after.slots.find((s) => s.id === swap.switched.slotId);
  assert.equal(final.rev, 'r3');
  assert.ok(states.every((rev) => rev === 'r3'), '稳定态序列里不得出现旧修订: ' + states.join(','));
  session.dispose();
});

test('换版做 40 轮，资源缓存不会随时间无限增长', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  await session.setManifest(demo);
  for (let i = 0; i < 40; i++) {
    await session.setManifest(i % 2 === 0 ? swap : demo, { reason: '第 ' + i + ' 轮' });
  }
  const state = session.snapshot();
  assert.equal(state.stats.cover.requests, 3);
  assert.equal(state.stats.body.requests, 3);
  assert.equal(state.stats.cover.bytes, 6144);
  assert.equal(state.stats.body.bytes, 6144);
  assert.equal(state.slots.filter((s) => s.phase === 'stable').length, 37);
  session.dispose();
});

/* ------------ 边界条件 ------------ */

test('空清单：0 印位不报错，也不发起下载', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest({ manifestRev: 'empty', revisions: [], slots: [] });
  assert.equal(state.slots.length, 0);
  assert.equal(fetchImpl.ledger.length, 0);
  session.dispose();
});

test('单印位清单：只下载它所需的一份内容', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const one = { manifestRev: 'one', revisions: [demo.revisions[1]], slots: [{ id: 'slot-01', name: '单页', addr: demo.revisions[1].addr }] };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(one);
  assert.equal(state.slots.length, 1);
  assert.equal(state.slots[0].phase, 'stable');
  assert.equal(state.stats.cover.bytes, 2048);
  assert.equal(state.stats.body.bytes, 2048);
  assert.equal(fetchImpl.ledger.filter((e) => /\/cover-/.test(e.url)).length, 1);
  session.dispose();
});

test('同一地址在同一清单内不被两版共用，但跨清单可改指修订：印位会重新取件', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const demoState = await session.setManifest(demo);
  assert.equal(demoState.slots.filter((s) => s.phase === 'stable').length, 37);

  // 把 r3 与 r7 的地址标签互换：地址本身不变，但每个地址现在服务另一份修订。
  // 这类改版在真实发布清单中表现为“同一内容地址下面换了内容”。
  const repointed = {
    manifestRev: 'pub-repoint',
    revisions: [
      { rev: 'r3', addr: 'c5d6e7f8-0711', label: '青版' },
      { rev: 'r7', addr: 'c1a2b3c4-0317', label: '赭版' },
      { rev: 'r12', addr: 'c9a0b1c2-1207', label: '黛版' },
    ],
    slots: demo.slots.map((s) => ({ ...s })),
  };
  const state = await session.setManifest(repointed).catch((e) => e);
  // 地址内容与清单不一致必须被拦下（真实服务器仍在旧内容），不得渲染错内容
  assert.ok(state instanceof Error || state.slots.every((s) => s.phase !== 'stable' || s.addr === 'c9a0b1c2-1207'),
    '地址改指修订后不得继续展示旧内容');
  session.dispose();
});

test('37 个印位全指向同一份地址：只下载 1 次', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const shared = {
    manifestRev: 'shared',
    revisions: [demo.revisions[0]],
    slots: Array.from({ length: 37 }, (_, i) => ({ id: 'slot-' + (i + 1), name: '同名 ' + i, addr: demo.revisions[0].addr })),
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(shared);
  assert.equal(state.slots.length, 37);
  assert.equal(state.stats.cover.requests, 1);
  assert.equal(state.stats.body.requests, 1);
  assert.equal(state.stats.cover.dedupHits, 36);
  session.dispose();
});

test('内容地址缺失：该印位进入失败态，其余印位仍稳定', async () => {
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    if (String(url).includes('c9a0b1c2-1207')) return new Response('gone', { status: 404 });
    return base(url, init);
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);
  const broken = state.slots.filter((s) => s.addr === 'c9a0b1c2-1207');
  const fine = state.slots.filter((s) => s.addr !== 'c9a0b1c2-1207');
  assert.ok(broken.length > 0);
  assert.ok(broken.every((s) => s.phase === 'error'), '缺内容地址的印位应失败');
  assert.ok(fine.every((s) => s.phase === 'stable'), '其余印位不受影响');
  assert.equal(state.stats.cover.requests, 2);
  assert.equal(state.stats.body.requests, 2);
  session.dispose();
});

test('地址索引的修订与清单不符：拒绝渲染该印位，不写入错误内容', async () => {
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    if (String(url).endsWith('c5d6e7f8-0711/index.json')) {
      return new Response(JSON.stringify({ rev: 'r3', cover: 'cover-r07.svg', body: 'body-r07.txt' }), { status: 200 });
    }
    return base(url, init);
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);
  const affected = state.slots.filter((s) => s.addr === 'c5d6e7f8-0711');
  assert.ok(affected.length > 0);
  assert.ok(affected.every((s) => s.phase === 'error'));
  assert.ok(affected.every((s) => /不一致/.test(s.error)));
  assert.ok(affected.every((s) => s.body === null));
  session.dispose();
});

test('索引声明的修订正确、但正文/封面自述修订错误时同样拒绝', async () => {
  const svg = fs.readFileSync(path.join(ROOT, 'site/content/c5d6e7f8-0711/cover-r07.svg'));
  const body = fs.readFileSync(path.join(ROOT, 'site/content/c1a2b3c4-0317/body-r03.txt')); // r3 的正文冒充 r7
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    const u = String(url);
    if (u.endsWith('c5d6e7f8-0711/body-r07.txt')) return new Response(body, { status: 200 });
    if (u.endsWith('c5d6e7f8-0711/cover-r07.svg')) return new Response(svg, { status: 200 });
    return base(url, init);
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);
  const affected = state.slots.filter((s) => s.addr === 'c5d6e7f8-0711');
  assert.ok(affected.every((s) => s.phase === 'error'));
  assert.ok(affected.every((s) => /内容自述修订/.test(s.error)));
  session.dispose();
});

test('超出封面字节预算：拒绝多下载，并明确报预算错误', async () => {
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    const res = await base(url, init);
    if (String(url).includes('/cover-')) {
      const buf = fs.readFileSync(path.join(ROOT, 'site/content/c1a2b3c4-0317/cover-r03.svg'));
      const big = Buffer.concat([buf, Buffer.alloc(2048, 0x20)]); // 4096 字节
      return new Response(big, { status: 200, headers: { 'content-length': String(big.length) } });
    }
    return res;
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content', coverBudget: 6144 });
  const state = await session.setManifest(demo);
  assert.ok(state.stats.cover.rejected > 0);
  assert.ok(state.stats.cover.bytes <= 6144, '封面字节必须被预算卡住');
  assert.ok(state.slots.some((s) => s.phase === 'error' && /预算/.test(s.error)));
  session.dispose();
});

test('非法清单：setManifest 拒绝并给出可读错误，不破坏既有会话', async () => {
  const fetchImpl = diskFetch(path.join(ROOT, 'site'));
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  await session.setManifest(demo);
  await assert.rejects(
    () => session.setManifest({ revisions: [], slots: [{ id: 'x', name: 'x', addr: 'czzzz' }] }),
    (err) => /清单校验失败/.test(err.message) && Array.isArray(err.errors),
  );
  const again = session.snapshot();
  assert.equal(again.slots.length, 37);
  assert.equal(again.slots.filter((s) => s.phase === 'stable').length, 37);
  session.dispose();
});

test('索引 JSON 损坏 / 缺字段：按失败处理而不是抛到页面', async () => {
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    const u = String(url);
    if (u.endsWith('c1a2b3c4-0317/index.json')) return new Response('{oops', { status: 200 });
    if (u.endsWith('c9a0b1c2-1207/index.json')) return new Response('{"rev":"r12"}', { status: 200 });
    return base(url, init);
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);
  for (const addr of ['c1a2b3c4-0317', 'c9a0b1c2-1207']) {
    const affected = state.slots.filter((s) => s.addr === addr);
    assert.ok(affected.every((s) => s.phase === 'error'));
  }
  assert.ok(state.slots.filter((s) => s.addr === 'c5d6e7f8-0711').every((s) => s.phase === 'stable'));
  session.dispose();
});

test('索引含路径穿越文件名时拒绝，不越过 contentBase', async () => {
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    if (String(url).endsWith('c1a2b3c4-0317/index.json')) {
      return new Response(JSON.stringify({ rev: 'r3', cover: '../../data/demo.json', body: 'body-r03.txt' }), { status: 200 });
    }
    return base(url, init);
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);
  const affected = state.slots.filter((s) => s.addr === 'c1a2b3c4-0317');
  assert.ok(affected.every((s) => s.phase === 'error'));
  assert.ok(affected.every((s) => /非法文件名/.test(s.error)));
  assert.ok(!base.ledger.some((e) => e.url.includes('..')));
  session.dispose();
});

test('索引里出现绝对 URL 或其他协议时同样拒绝', async () => {
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    if (String(url).endsWith('c9a0b1c2-1207/index.json')) {
      return new Response(JSON.stringify({ rev: 'r12', cover: 'https://example.invalid/c.svg', body: 'body-r12.txt' }), { status: 200 });
    }
    return base(url, init);
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  const state = await session.setManifest(demo);
  const affected = state.slots.filter((s) => s.addr === 'c9a0b1c2-1207');
  assert.ok(affected.every((s) => s.phase === 'error'));
  assert.ok(!base.ledger.some((e) => e.url.startsWith('http')), '不得向外发起请求');
  session.dispose();
});

test('全部失败时可重试，恢复后整批转稳定', async () => {
  let broken = true;
  const base = diskFetch(path.join(ROOT, 'site'));
  const fetchImpl = async (url, init) => {
    if (broken) return new Response('down', { status: 503 });
    return base(url, init);
  };
  const session = Core.createSession({ fetchImpl, contentBase: 'content' });
  let state = await session.setManifest(demo);
  assert.equal(state.slots.filter((s) => s.phase === 'stable').length, 0);
  broken = false;
  state = await session.retryFailed();
  assert.equal(state.slots.filter((s) => s.phase === 'stable').length, 37);
  assert.equal(state.stats.cover.requests, 3);
  session.dispose();
});

test('fetch 实现缺失时 createSession 立即报错', () => {
  assert.throws(() => Core.createSession({ fetchImpl: null, contentBase: 'content' }), /需要 fetch/);
});

test('封面 2048 字节的约束也由清单内容保证', () => {
  for (const rev of demo.revisions) {
    const dir = path.join(ROOT, 'site/content', rev.addr);
    const idx = JSON.parse(fs.readFileSync(path.join(dir, 'index.json'), 'utf8'));
    assert.equal(idx.rev, rev.rev);
    assert.equal(fs.statSync(path.join(dir, idx.cover)).size, 2048);
    assert.equal(fs.statSync(path.join(dir, idx.body)).size, 2048);
    assert.equal(idx.bytes.cover, 2048);
    assert.equal(idx.bytes.body, 2048);
  }
});

test('three covers total exactly 6144 bytes and are distinct', () => {
  const covers = demo.revisions.map((r) => {
    const dir = path.join(ROOT, 'site/content', r.addr);
    const idx = JSON.parse(fs.readFileSync(path.join(dir, 'index.json'), 'utf8'));
    return fs.readFileSync(path.join(dir, idx.cover));
  });
  const total = covers.reduce((n, b) => n + b.length, 0);
  assert.equal(total, 6144);
  assert.equal(new Set(covers.map((b) => b.toString('base64'))).size, 3);
});
