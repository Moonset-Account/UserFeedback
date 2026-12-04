// scripts/smoke.mjs
//
// 旁路冒烟脚本：不依赖 node:test（Node 16 可运行），用 node:assert 手动
// 覆盖与 tests/builder.test.mjs 相同的关键场景，用于在没有 Node >=18
// 的环境里验证核心逻辑。正式验收仍以 `node --test tests/*.test.mjs` 为准。

import assert from 'node:assert';
import { IncrementalBuilder, fingerprint } from '../lib/builder.mjs';

const SRC_MAIN = 'src/main.ts';
const SRC_EXTRA = 'src/extra.ts';

const graph = {
  actions: [
    {
      name: 'gen',
      inputs: [{ kind: 'source', from: SRC_MAIN, as: 'code', required: true }],
      outputs: [
        { name: 'interface', required: true },
        { name: 'debug', required: false },
        { name: 'manifest', required: false },
      ],
    },
    {
      name: 'useIface',
      inputs: [{ kind: 'action', from: 'gen', output: 'interface', as: 'iface', required: true }],
      outputs: [{ name: 'bundle', required: true }],
    },
    {
      name: 'useDebug',
      inputs: [{ kind: 'action', from: 'gen', output: 'debug', as: 'dbg', required: false }],
      outputs: [{ name: 'report', required: true }],
    },
    {
      name: 'usePkg',
      inputs: [{ kind: 'action', from: 'gen', output: 'manifest', as: 'mani', required: false }],
      outputs: [{ name: 'pkg', required: true }],
    },
    {
      name: 'link',
      inputs: [{ kind: 'action', from: 'useIface', output: 'bundle', as: 'bundle', required: true }],
      outputs: [{ name: 'linked', required: true }],
    },
    {
      name: 'solo',
      inputs: [{ kind: 'source', from: SRC_EXTRA, as: 'extra', required: true }],
      outputs: [{ name: 'soloOut', required: true }],
    },
    {
      name: 'merge',
      inputs: [
        { kind: 'action', from: 'useIface', output: 'bundle', as: 'bundle', required: true },
        { kind: 'action', from: 'usePkg', output: 'pkg', as: 'pkg', required: false },
      ],
      outputs: [{ name: 'merged', required: true }],
    },
  ],
};

function makeSystem(initialState) {
  const calls = new Map();
  const observed = new Map();
  const scripts = new Map();
  const fs = new Map();
  const sources = new Map([[SRC_MAIN, 'code-v1'], [SRC_EXTRA, 'extra-v1']]);
  const defaults = {
    gen: (ctx) => ({
      interface: `iface:${ctx.inputs.code}`,
      debug: `dbg:${ctx.inputs.code}`,
      manifest: `mani:${ctx.inputs.code}`,
    }),
    useIface: (ctx) => ({ bundle: `bundle(${ctx.inputs.iface})` }),
    useDebug: (ctx) => ({ report: `report(${ctx.inputs.dbg ?? 'none'})` }),
    usePkg: (ctx) => ({ pkg: `pkg(${ctx.inputs.mani ?? 'none'})` }),
    link: (ctx) => ({ linked: `link(${ctx.inputs.bundle})` }),
    solo: (ctx) => ({ soloOut: `solo(${ctx.inputs.extra})` }),
    merge: (ctx) => ({ merged: `merge(${ctx.inputs.bundle},${ctx.inputs.pkg ?? 'none'})` }),
  };
  const execute = async (action, ctx) => {
    calls.set(action.name, (calls.get(action.name) ?? 0) + 1);
    if (!observed.has(action.name)) observed.set(action.name, []);
    observed.get(action.name).push({ ...ctx.inputs });
    const fn = scripts.get(action.name) ?? defaults[action.name];
    return fn(ctx, calls.get(action.name));
  };
  const builder = new IncrementalBuilder({
    graph,
    execute,
    sourceProvider: (name) => (sources.has(name) ? sources.get(name) : null),
    initialState,
  });
  return {
    builder,
    calls: (n) => calls.get(n) ?? 0,
    observed: (n) => observed.get(n) ?? [],
    script: (n, fn) => scripts.set(n, fn),
    setSource: (n, c) => sources.set(n, c),
    removeSource: (n) => sources.delete(n),
    fs,
  };
}

let passed = 0;
async function check(name, fn) {
  await fn();
  passed += 1;
  console.log(`  ok - ${name}`);
}

const sys = makeSystem();

await check('首次构建全量执行', async () => {
  const r = await sys.builder.build();
  assert.equal(r.ok, true);
  assert.equal(r.ran.length, 7);
  assert.equal(r.outputs.gen.interface.fingerprint, fingerprint('iface:code-v1'));
  assert.deepEqual(r.changes.gen.added.sort(), ['debug', 'interface', 'manifest']);
});

await check('无变化二次构建全部跳过', async () => {
  const r = await sys.builder.build();
  assert.deepEqual(r.ran, []);
  assert.equal(r.skipped.length, 7);
  assert.equal(sys.calls('gen'), 1);
});

await check('源变化但产物指纹不变 -> 消费者跳过', async () => {
  sys.script('gen', () => ({ interface: 'iface:code-v1', debug: 'dbg:code-v1', manifest: 'mani:code-v1' }));
  sys.setSource(SRC_MAIN, 'code-v2');
  const r = await sys.builder.build();
  assert.deepEqual(r.ran, ['gen']);
  assert.deepEqual(r.changes.gen.modified, []);
  assert.equal(sys.calls('useIface'), 1);
});

await check('逐产物：仅 interface 变化只重跑对应分支', async () => {
  sys.script('gen', (ctx) => ({
    interface: `iface:${ctx.inputs.code}-hot`,
    debug: 'dbg:code-v1', // 与上一轮提交的指纹一致
    manifest: 'mani:code-v1',
  }));
  sys.setSource(SRC_MAIN, 'code-v3');
  const r = await sys.builder.build();
  assert.deepEqual(r.changes.gen.modified, ['interface']);
  assert.ok(r.ran.includes('useIface') && r.ran.includes('link') && r.ran.includes('merge'));
  assert.ok(!r.ran.includes('useDebug') && !r.ran.includes('usePkg'));
});

await check('可选输出消失传播 missing，消费者以 null 重跑', async () => {
  sys.script('gen', (ctx) => ({ interface: `iface:${ctx.inputs.code}`, manifest: `mani:${ctx.inputs.code}` }));
  sys.setSource(SRC_MAIN, 'code-v4');
  const r = await sys.builder.build();
  assert.deepEqual(r.changes.gen.removed, ['debug']);
  assert.deepEqual(r.outputs.gen.debug, { missing: true });
  assert.ok(r.ran.includes('useDebug'));
  assert.deepEqual(sys.observed('useDebug').at(-1), { dbg: null });
  assert.equal(r.outputs.useDebug.report.fingerprint, fingerprint('report(none)'));
});

await check('必需源消失 -> 分支停止；可选分支以缺失继续', async () => {
  sys.removeSource(SRC_MAIN);
  const r = await sys.builder.build();
  assert.deepEqual(r.stopped.map((s) => s.action).sort(), ['gen', 'link', 'merge', 'useIface']);
  // usePkg 的 manifest 由“有”变“无” -> 重跑且收到 null
  assert.ok(r.ran.includes('usePkg'));
  assert.deepEqual(sys.observed('usePkg').at(-1), { mani: null });
  // useDebug 在上一轮已提交过 missing 快照，缺失状态未变 -> 正确跳过
  assert.ok(!r.ran.includes('useDebug'));
  // solo 与消失的源无关，输入指纹不变 -> 跳过，调用次数不增
  assert.ok(r.skipped.includes('solo'));
  assert.equal(sys.calls('solo'), 1);
});

await check('失败动作部分产物丢弃并 pending，修复后与干净构建一致', async () => {
  // 使用隔离时间线：成功 -> 失败(带部分产物) -> 修复，避免其他场景的历史干扰
  const s2 = makeSystem();
  await s2.builder.build();
  s2.setSource(SRC_MAIN, 'code-v2');
  s2.script('gen', () => {
    s2.fs.set('debug.partial', 'PARTIAL');
    throw new Error('gen boom');
  });
  const rf = await s2.builder.build();
  assert.equal(rf.ok, false);
  assert.deepEqual(rf.failed.map((f) => f.action), ['gen']);
  assert.equal(s2.builder.isPending('gen'), true);
  assert.deepEqual(rf.outputs.gen, {
    interface: { missing: true },
    debug: { missing: true },
    manifest: { missing: true },
  });
  assert.deepEqual(rf.stopped.map((x) => x.action).sort(), ['link', 'merge', 'useIface']);
  assert.deepEqual(s2.observed('useDebug').at(-1), { dbg: null });
  assert.deepEqual(s2.observed('usePkg').at(-1), { mani: null });

  // 修复后重跑
  s2.script('gen', undefined);
  const r3 = await s2.builder.build();
  assert.equal(r3.ok, true);
  assert.equal(s2.builder.isPending('gen'), false);

  // 干净构建：全新 builder + 相同最终源内容
  const clean = makeSystem();
  clean.setSource(SRC_MAIN, 'code-v2');
  const rc = await clean.builder.build();
  assert.deepEqual(r3.outputs, rc.outputs);
  // 最终指纹集逐动作一致
  const inc = s2.builder.serialize();
  const cls = clean.builder.serialize();
  for (const n of Object.keys(cls.actions)) {
    assert.deepEqual(inc.actions[n].outputs, cls.actions[n].outputs);
  }
  // 真正与故障无图依赖的 solo：调用次数与干净构建完全相同
  assert.equal(s2.calls('solo'), 1);
  assert.equal(clean.calls('solo'), 1);
  // 必需分支在失败轮停止（未执行），修复轮补跑一次：各 2 次，最终产物一致
  assert.equal(s2.calls('useIface'), 2);
  assert.equal(s2.calls('link'), 2);
  assert.equal(s2.calls('merge'), 2);
  // 可选分支在失败轮以 missing 额外重跑，修复轮再跑：3 次 vs 干净 1 次
  assert.equal(s2.calls('useDebug'), 3);
  assert.equal(s2.calls('usePkg'), 3);
  assert.equal(clean.calls('useDebug'), 1);
  assert.equal(s2.calls('gen'), 3);
  assert.equal(clean.calls('gen'), 1);
});

await check('持久化往返 + Buffer 保真', async () => {
  const s3 = makeSystem();
  s3.script('gen', (ctx) => ({
    interface: `iface:${ctx.inputs.code}`,
    debug: Buffer.from([0, 1, 254, 255]),
    manifest: `mani:${ctx.inputs.code}`,
  }));
  await s3.builder.build();
  const restored = makeSystem(JSON.parse(JSON.stringify(s3.builder.serialize())));
  const r = await restored.builder.build();
  assert.deepEqual(r.ran, []);
  const dbg = restored.builder.getInputSnapshot('useDebug').get('dbg');
  assert.ok(Buffer.isBuffer(dbg.content));
  assert.deepEqual(dbg.content, Buffer.from([0, 1, 254, 255]));
});

await check('图校验：环 / 坏引用 / 缺 execute', async () => {
  assert.throws(() => new IncrementalBuilder({
    graph: {
      actions: [
        { name: 'a', inputs: [{ kind: 'action', from: 'b', output: 'o' }], outputs: [{ name: 'x' }] },
        { name: 'b', inputs: [{ kind: 'action', from: 'a', output: 'x' }], outputs: [{ name: 'o' }] },
      ],
    },
    execute: async () => ({}),
  }), /环/);
  assert.throws(() => new IncrementalBuilder({
    graph: { actions: [{ name: 'a', inputs: [{ kind: 'action', from: 'x', output: 'o' }], outputs: [{ name: 'y' }] }] },
    execute: async () => ({}),
  }), /不存在的上游/);
  assert.throws(() => new IncrementalBuilder({ graph }), /execute/);
});

console.log(`\nsmoke: ${passed} 个场景全部通过`);
