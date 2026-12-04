// tests/builder.test.mjs
//
// 本地合成数据测试：一个 gen 动作同时产出 interface / debug / manifest
// 三份产物，三个下游动作各读其中一份，外加 link / solo / merge 用于
// 验证分支停止、独立动作调用次数与菱形(diamond)传播。
//
// 运行：node --test tests/*.test.mjs

import { test, describe, beforeEach } from 'node:test';
import assert from 'node:assert/strict';
import { IncrementalBuilder, fingerprint } from '../lib/builder.mjs';

const SRC_MAIN = 'src/main.ts';
const SRC_EXTRA = 'src/extra.ts';

function makeGraph() {
  return {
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
}

/**
 * 合成执行环境：
 *  - scripts: 每个动作可注入自定义行为，签名 (ctx, 第几次调用) => 输出对象
 *  - 默认行为完全由输入内容派生，保证可复现
 *  - calls: 调用次数；observed: 每次调用看到的输入（用于证明部分产物未泄漏）
 *  - fs: 模拟磁盘，失败动作可先写部分文件再抛错
 */
function makeSystem({ graph = makeGraph(), initialState } = {}) {
  const calls = new Map();
  const observed = new Map();
  const scripts = new Map();
  const fs = new Map();
  const sources = new Map([
    [SRC_MAIN, 'code-v1'],
    [SRC_EXTRA, 'extra-v1'],
  ]);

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
    const n = (calls.get(action.name) ?? 0) + 1;
    calls.set(action.name, n);
    if (!observed.has(action.name)) observed.set(action.name, []);
    observed.get(action.name).push({ ...ctx.inputs });
    const fn = scripts.get(action.name) ?? defaults[action.name];
    return fn(ctx, n);
  };

  const builder = new IncrementalBuilder({
    graph,
    execute,
    sourceProvider: (name) => (sources.has(name) ? sources.get(name) : null),
    initialState,
  });

  return {
    builder,
    calls: (name) => calls.get(name) ?? 0,
    observed: (name) => observed.get(name) ?? [],
    script: (name, fn) => scripts.set(name, fn),
    setSource: (name, content) => sources.set(name, content),
    removeSource: (name) => sources.delete(name),
    fs,
  };
}

describe('增量构建器：指纹驱动', () => {
  let sys;
  beforeEach(() => {
    sys = makeSystem();
  });

  test('首次构建按拓扑序全量执行，全部产物登记指纹', async () => {
    const r = await sys.builder.build();
    assert.ok(r.ok);
    assert.deepEqual(r.ran.sort(), ['gen', 'link', 'merge', 'solo', 'useDebug', 'useIface', 'usePkg']);
    assert.deepEqual(r.skipped, []);
    for (const name of ['gen', 'useIface', 'useDebug', 'usePkg', 'link', 'solo', 'merge']) {
      assert.equal(sys.calls(name), 1);
    }
    assert.equal(r.outputs.gen.interface.fingerprint, fingerprint('iface:code-v1'));
    assert.equal(r.outputs.gen.debug.fingerprint, fingerprint('dbg:code-v1'));
    assert.deepEqual([...r.changes.gen.added].sort(), ['debug', 'interface', 'manifest']);
    assert.equal(r.outputs.useDebug.report.missing, undefined);
  });

  test('输入无变化时二次构建全部跳过，调用次数不增', async () => {
    await sys.builder.build();
    const r = await sys.builder.build();
    assert.ok(r.ok);
    assert.deepEqual(r.ran, []);
    assert.equal(r.skipped.length, 7);
    for (const name of ['gen', 'useIface', 'useDebug', 'usePkg', 'link', 'solo', 'merge']) {
      assert.equal(sys.calls(name), 1);
    }
  });

  test('上游因源改动重跑，但输出内容相同时所有消费者跳过', async () => {
    await sys.builder.build();
    // gen 改为忽略输入、产出恒定内容：源变了必须重跑，但指纹不变
    sys.script('gen', () => ({
      interface: 'iface:code-v1',
      debug: 'dbg:code-v1',
      manifest: 'mani:code-v1',
    }));
    sys.setSource(SRC_MAIN, 'code-v2');
    const r = await sys.builder.build();

    assert.deepEqual(r.ran, ['gen']);
    assert.deepEqual(r.changes.gen.added, []);
    assert.deepEqual(r.changes.gen.modified, []);
    assert.deepEqual(r.changes.gen.removed, []);
    assert.equal(sys.calls('gen'), 2);
    assert.equal(sys.calls('useIface'), 1);
    assert.equal(sys.calls('useDebug'), 1);
    assert.equal(sys.calls('usePkg'), 1);
  });

  test('逐产物比对：只有 interface 变化时仅对应消费者重跑', async () => {
    await sys.builder.build();
    sys.setSource(SRC_MAIN, 'code-v2');
    const r = await sys.builder.build();

    assert.deepEqual(r.changes.gen.modified.sort(), ['debug', 'interface', 'manifest']);
    // 三个直接消费者都因各自产物变化而重跑
    assert.ok(r.ran.includes('useIface'));
    assert.ok(r.ran.includes('useDebug'));
    assert.ok(r.ran.includes('usePkg'));

    // 下一轮：只让 interface 变化，debug/manifest 保持旧内容
    sys.script('gen', (ctx) => ({
      interface: `iface:${ctx.inputs.code}-hot`,
      debug: 'dbg:code-v2',
      manifest: 'mani:code-v2',
    }));
    sys.setSource(SRC_MAIN, 'code-v3');
    const r2 = await sys.builder.build();

    assert.deepEqual(r2.changes.gen.modified, ['interface']);
    assert.ok(r2.ran.includes('gen'));
    assert.ok(r2.ran.includes('useIface')); // interface 变了
    assert.ok(r2.ran.includes('link')); // bundle 随之变化
    assert.ok(r2.ran.includes('merge')); // merge 必需 bundle
    assert.ok(!r2.ran.includes('useDebug')); // debug 指纹未变
    assert.ok(!r2.ran.includes('usePkg')); // manifest 指纹未变
    assert.equal(sys.calls('useDebug'), 2); // 仅上一轮调用过
    assert.equal(sys.calls('usePkg'), 2);
  });

  test('可选输出消失传播为缺失，对应消费者以 null 重跑而非停止', async () => {
    await sys.builder.build();

    // gen 本次不再产出 debug（可选）
    sys.script('gen', (ctx) => ({
      interface: `iface:${ctx.inputs.code}`,
      manifest: `mani:${ctx.inputs.code}`,
    }));
    sys.setSource(SRC_MAIN, 'code-v2');
    const r = await sys.builder.build();

    assert.deepEqual([...r.changes.gen.removed], ['debug']);
    assert.equal(r.outputs.gen.debug.missing, true);
    assert.ok(r.ran.includes('useDebug'));
    assert.equal(r.stopped.length, 0); // 可选输入缺失不停止
    const lastDbg = sys.observed('useDebug').at(-1);
    assert.equal(Object.keys(lastDbg).length, 1);
    assert.equal(lastDbg.dbg, null);
    assert.equal(r.outputs.useDebug.report.fingerprint, fingerprint('report(none)'));
    // interface 也变了 -> useIface 重跑；manifest 内容等价变化 -> usePkg 重跑
    assert.ok(r.ran.includes('useIface'));
    assert.ok(r.ran.includes('usePkg'));

    // 恢复 debug：移除故障脚本（恢复默认派生行为）并更新源，消费者再次重跑拿到内容
    sys.script('gen', undefined);
    sys.setSource(SRC_MAIN, 'code-v3');
    const r2 = await sys.builder.build();
    assert.ok(r2.ran.includes('useDebug'));
    assert.equal(sys.observed('useDebug').at(-1).dbg, 'dbg:code-v3');
    assert.equal(r2.outputs.gen.debug.missing, undefined);
  });

  test('必需输入（源）消失：动作与下游分支停止，可选输入分支以缺失继续', async () => {
    await sys.builder.build();
    sys.removeSource(SRC_MAIN);
    const r = await sys.builder.build();

    const stoppedNames = r.stopped.map((s) => s.action).sort();
    assert.deepEqual([...stoppedNames], ['gen', 'link', 'merge', 'useIface']);
    // gen 没有本次视图 -> useDebug/usePkg 的可选输入变为缺失，动作重跑
    assert.ok(r.ran.includes('useDebug'));
    assert.ok(r.ran.includes('usePkg'));
    assert.equal(sys.observed('useDebug').at(-1).dbg, null);
    assert.equal(r.outputs.gen.interface.missing, true);
    // 无关动作不受影响
    assert.ok(r.skipped.includes('solo'));
    assert.equal(sys.calls('solo'), 1);

    // 源恢复为原内容：停止期间未写入任何状态，gen 上次成功指纹的输入就是
    // code-v1，指纹一致 -> 正确跳过（up-to-date），产物视图恢复可用
    sys.setSource(SRC_MAIN, 'code-v1');
    const r2 = await sys.builder.build();
    assert.ok(!r2.ran.includes('gen'));
    assert.ok(r2.skipped.includes('gen'));
    assert.equal(r2.outputs.gen.interface.fingerprint, fingerprint('iface:code-v1'));
    assert.ok(r2.skipped.includes('useIface'));
    assert.ok(r2.skipped.includes('link'));
    assert.ok(r2.skipped.includes('solo'));
    assert.equal(r2.stopped.length, 0);

    // 若源以“新内容”恢复：输入指纹变化 -> gen 及其必需分支重新执行
    sys.setSource(SRC_MAIN, 'code-v2');
    const r3 = await sys.builder.build();
    assert.ok(r3.ran.includes('gen'));
    assert.ok(r3.ran.includes('useIface'));
    assert.equal(r3.outputs.gen.interface.fingerprint, fingerprint('iface:code-v2'));
  });

  test('失败动作的部分产物丢弃并标记 pending，下游看不到半成品', async () => {
    const r1 = await sys.builder.build();
    assert.ok(r1.ok);

    // 第二次：gen 先往“磁盘”写部分 debug，再崩溃
    sys.script('gen', () => {
      sys.fs.set('debug.partial', 'PARTIAL-SHOULD-NOT-LEAK');
      throw new Error('gen boom');
    });
    sys.setSource(SRC_MAIN, 'code-v2');
    const r2 = await sys.builder.build();

    assert.equal(r2.ok, false);
    assert.deepEqual(r2.failed.map((f) => f.action), ['gen']);
    assert.match(r2.failed[0].error.message, /gen boom/);
    assert.equal(sys.builder.isPending('gen'), true);
    // 本次视图全部缺失：必需消费者停止，可选消费者拿到 null（而非半成品）
    assert.equal(r2.outputs.gen.interface.missing, true);
    assert.equal(r2.outputs.gen.debug.missing, true);
    assert.equal(r2.outputs.gen.manifest.missing, true);
    assert.deepEqual([...r2.stopped.map((s) => s.action).sort()], ['link', 'merge', 'useIface']);
    assert.equal(sys.observed('useDebug').at(-1).dbg, null);
    for (const seen of sys.observed('useDebug')) {
      assert.notEqual(seen.dbg, 'PARTIAL-SHOULD-NOT-LEAK');
    }
    // 失败不提交新指纹集：
    //  - 动作被标记 pending，下次构建强制重跑
    //  - 历史输出仍为第一次成功时的指纹（未被半成品污染）
    const saved = sys.builder.serialize().actions.gen;
    assert.equal(saved.pending, true);
    assert.equal(saved.outputs.interface.fingerprint, fingerprint('iface:code-v1'));
    assert.equal(saved.outputs.debug.fingerprint, fingerprint('dbg:code-v1'));
    // 本次输入快照被记录为 code-v2，供修复轮比对与审计
    assert.equal(sys.builder.getInputSnapshot('gen').get('code').content, 'code-v2');
  });

  test('修复后重跑结果与从零干净构建一致，未受影响动作调用次数相同', async () => {
    // 增量时间线：成功 -> gen 失败(带部分产物) -> 修复后成功
    await sys.builder.build();
    sys.setSource(SRC_MAIN, 'code-v2');
    sys.script('gen', () => {
      sys.fs.set('debug.partial', 'PARTIAL');
      throw new Error('gen boom');
    });
    await sys.builder.build();
    assert.equal(sys.builder.isPending('gen'), true);

    // 修复：移除故障脚本，恢复默认派生行为
    sys.script('gen', undefined);
    const r3 = await sys.builder.build();
    assert.ok(r3.ok);
    assert.equal(sys.builder.isPending('gen'), false);

    // 干净构建：全新 builder + 同样的最终源内容，只跑一次
    const clean = makeSystem();
    clean.setSource(SRC_MAIN, 'code-v2');
    const rc = await clean.builder.build();
    assert.ok(rc.ok);

    // 1) 最终指纹集完全一致
    const incState = sys.builder.serialize();
    const cleanState = clean.builder.serialize();
    for (const name of Object.keys(cleanState.actions)) {
      assert.deepEqual(incState.actions[name].outputs, cleanState.actions[name].outputs,
        `动作 ${name} 的最终产物指纹应与干净构建一致`);
      assert.equal(incState.actions[name].pending, false);
    }
    // 2) 最终报告的产物视图一致
    assert.deepEqual(r3.outputs, rc.outputs);

    // 3) 调用次数核对：
    //    - 与故障无图依赖的 solo 完全不受影响，增量与干净构建都只跑 1 次
    //    - 必需分支(useIface/link/merge)在失败轮“停止”不执行，修复轮补跑，共 2 次
    //    - 可选分支(useDebug/usePkg)在失败轮以 missing 重跑、修复轮再跑，共 3 次
    assert.equal(sys.calls('solo'), 1);
    assert.equal(clean.calls('solo'), 1);
    for (const stopped of ['useIface', 'link', 'merge']) {
      assert.equal(sys.calls(stopped), 2, `${stopped} 失败轮停止、修复轮补跑，应共 2 次`);
      assert.equal(clean.calls(stopped), 1);
    }
    // 受波及的可选分支在失败期间以缺失重跑过，调用次数多于干净构建（符合预期）
    assert.equal(sys.calls('useDebug'), 3);
    assert.equal(sys.calls('usePkg'), 3);
    assert.equal(clean.calls('useDebug'), 1);
    assert.equal(clean.calls('usePkg'), 1);
    assert.equal(sys.calls('gen'), 3); // 成功、失败、修复后重跑
    assert.equal(clean.calls('gen'), 1);
  });

  test('菱形依赖：只改一条支路时另一条支路不重跑', async () => {
    await sys.builder.build();
    // 仅 interface 支路变化，manifest 保持原指纹
    sys.script('gen', (ctx) => ({
      interface: `iface:${ctx.inputs.code}-x`,
      debug: `dbg:${ctx.inputs.code}`,
      manifest: 'mani:code-v1',
    }));
    sys.setSource(SRC_MAIN, 'code-v2');
    const r = await sys.builder.build();

    assert.ok(r.ran.includes('useIface'));
    assert.ok(r.ran.includes('merge')); // merge 必需 bundle
    assert.ok(!r.ran.includes('usePkg')); // pkg 输入指纹未变
    assert.equal(sys.calls('usePkg'), 1);
    assert.equal(sys.calls('merge'), 2);
  });

  test('交错改动：独立动作各自只在自己的源变化时重跑', async () => {
    await sys.builder.build();

    sys.setSource(SRC_EXTRA, 'extra-v2');
    const r2 = await sys.builder.build();
    assert.deepEqual(r2.ran, ['solo']);
    assert.equal(sys.calls('solo'), 2);
    assert.equal(sys.calls('gen'), 1);

    sys.setSource(SRC_MAIN, 'code-v2');
    const r3 = await sys.builder.build();
    assert.ok(!r3.ran.includes('solo'));
    assert.ok(r3.ran.includes('gen'));
    assert.equal(sys.calls('solo'), 2);
    assert.equal(sys.calls('gen'), 2);

    // 两边都没变：全部跳过
    const r4 = await sys.builder.build();
    assert.deepEqual(r4.ran, []);
  });

  test('交错失败：同一轮里 gen 失败与 solo 成功并存，独立分支不被波及', async () => {
    await sys.builder.build();

    // gen 失败，同时独立源 extra 发生变化 -> solo 必须照常重跑成功
    sys.setSource(SRC_MAIN, 'code-v2');
    sys.setSource(SRC_EXTRA, 'extra-v2');
    sys.script('gen', () => {
      throw new Error('gen boom');
    });
    const r = await sys.builder.build();

    assert.equal(r.ok, false);
    assert.deepEqual(r.failed.map((f) => f.action), ['gen']);
    assert.deepEqual([...r.stopped.map((s) => s.action).sort()], ['link', 'merge', 'useIface']);
    // 独立分支 solo 正常执行，不受 gen 失败影响
    assert.ok(r.ran.includes('solo'));
    assert.equal(r.outputs.solo.soloOut.fingerprint, fingerprint('solo(extra-v2)'));
    // 可选分支以缺失输入继续执行
    assert.ok(r.ran.includes('useDebug'));
    assert.ok(r.ran.includes('usePkg'));
    assert.equal(sys.calls('solo'), 2);

    // 下一轮同时修复 gen 并再次改动 extra：两条分支各自按指纹独立决策
    sys.script('gen', undefined);
    sys.setSource(SRC_MAIN, 'code-v3');
    sys.setSource(SRC_EXTRA, 'extra-v3');
    const r2 = await sys.builder.build();
    assert.equal(r2.ok, true);
    assert.ok(r2.ran.includes('gen')); // pending 强制重跑
    assert.ok(r2.ran.includes('solo')); // extra 指纹变化
    assert.equal(sys.builder.isPending('gen'), false);
    assert.equal(r2.outputs.gen.interface.fingerprint, fingerprint('iface:code-v3'));
  });

  test('动作返回未声明产物 -> 视为失败并 pending', async () => {
    sys.script('gen', () => ({ interface: 'x', debug: 'y', manifest: 'z', stray: 'nope' }));
    const r = await sys.builder.build();
    assert.deepEqual(r.failed.map((f) => f.action), ['gen']);
    assert.match(r.failed[0].error.message, /未声明的产物/);
    assert.equal(sys.builder.isPending('gen'), true);
  });

  test('动作缺少必需产物 -> 视为失败并 pending', async () => {
    sys.script('gen', () => ({ debug: 'y', manifest: 'z' })); // 缺 interface
    const r = await sys.builder.build();
    assert.deepEqual(r.failed.map((f) => f.action), ['gen']);
    assert.match(r.failed[0].error.message, /缺少必需产物/);
    assert.equal(sys.builder.isPending('gen'), true);
    assert.equal(r.outputs.gen.interface.missing, true);
  });

  test('未提供 sourceProvider 时源按缺失处理，必需分支停止', async () => {
    const ranActions = [];
    const builder = new IncrementalBuilder({
      graph: makeGraph(),
      execute: async (action) => {
        ranActions.push(action.name);
        // 模拟仅依赖可选输入的动作：即使输入为 null 也能成功产出
        if (action.name === 'useDebug') return { report: 'report(none)' };
        if (action.name === 'usePkg') return { pkg: 'pkg(none)' };
        throw new Error(`不应执行必需分支动作: ${action.name}`);
      },
    });
    const r = await builder.build();
    assert.equal(r.ok, false);
    // gen 与 solo 依赖必需源 -> 停止；必需产物消费者级联停止
    const stopped = r.stopped.map((s) => s.action).sort();
    assert.ok(stopped.includes('gen'));
    assert.ok(stopped.includes('solo'));
    assert.ok(stopped.includes('useIface'));
    // 可选分支以 null 输入照常执行成功
    assert.deepEqual([...ranActions].sort(), ['useDebug', 'usePkg']);
    assert.deepEqual(r.failed, []);
  });

  test('状态持久化往返：恢复后无变化构建全部跳过，Buffer 内容保真', async () => {
    sys.script('gen', (ctx) => ({
      interface: `iface:${ctx.inputs.code}`,
      debug: Buffer.from([0x00, 0x01, 0xfe, 0xff]),
      manifest: `mani:${ctx.inputs.code}`,
    }));
    await sys.builder.build();
    const saved = sys.builder.serialize();
    const json = JSON.stringify(saved); // 模拟落盘

    const restored = makeSystem({ initialState: JSON.parse(json) });
    const r = await restored.builder.build();
    assert.deepEqual(r.ran, []);
    assert.equal(r.skipped.length, 7);
    const dbg = restored.builder.getInputSnapshot('useDebug').get('dbg');
    assert.ok(Buffer.isBuffer(dbg.content));
    assert.deepEqual(dbg.content, Buffer.from([0x00, 0x01, 0xfe, 0xff]));
    assert.equal(dbg.fingerprint, fingerprint(Buffer.from([0x00, 0x01, 0xfe, 0xff])));
  });
});

describe('增量构建器：图校验', () => {
  test('依赖环在构造时抛出错误', () => {
    const cyclic = {
      actions: [
        { name: 'a', inputs: [{ kind: 'action', from: 'b', output: 'o', required: true }], outputs: [{ name: 'x', required: true }] },
        { name: 'b', inputs: [{ kind: 'action', from: 'a', output: 'x', required: true }], outputs: [{ name: 'o', required: true }] },
      ],
    };
    assert.throws(() => new IncrementalBuilder({ graph: cyclic, execute: async () => ({}) }), /环/);
  });

  test('引用不存在的上游动作时抛出错误', () => {
    const bad = {
      actions: [
        { name: 'a', inputs: [{ kind: 'action', from: 'ghost', output: 'o', required: true }], outputs: [{ name: 'x', required: true }] },
      ],
    };
    assert.throws(() => new IncrementalBuilder({ graph: bad, execute: async () => ({}) }), /不存在的上游/);
  });

  test('引用上游未声明的产物时抛出错误', () => {
    const bad = {
      actions: [
        { name: 'a', outputs: [{ name: 'x', required: true }] },
        { name: 'b', inputs: [{ kind: 'action', from: 'a', output: 'nope', required: true }], outputs: [{ name: 'y', required: true }] },
      ],
    };
    assert.throws(() => new IncrementalBuilder({ graph: bad, execute: async () => ({}) }), /未声明的产物/);
  });

  test('缺少 execute 注入时抛出错误', () => {
    assert.throws(() => new IncrementalBuilder({ graph: makeGraph() }), /execute/);
  });

  test('动作名重复时抛出错误', () => {
    const dup = {
      actions: [
        { name: 'a', outputs: [{ name: 'x', required: true }] },
        { name: 'a', outputs: [{ name: 'y', required: true }] },
      ],
    };
    assert.throws(() => new IncrementalBuilder({ graph: dup, execute: async () => ({}) }), /重复/);
  });
});
