// examples/basic.mjs
//
// 最小端到端示例：gen 动作一次产出 interface / debug / manifest 三份产物，
// 三个下游动作各消费其中一份。运行：node examples/basic.mjs

import { IncrementalBuilder } from '../lib/builder.mjs';

const graph = {
  actions: [
    {
      name: 'gen',
      inputs: [{ kind: 'source', from: 'src/main.ts', as: 'code', required: true }],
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
  ],
};

const sources = new Map([['src/main.ts', 'let api = 1']]);
const calls = new Map();

const builder = new IncrementalBuilder({
  graph,
  sourceProvider: (name) => (sources.has(name) ? sources.get(name) : null),
  execute: async (action, ctx) => {
    calls.set(action.name, (calls.get(action.name) ?? 0) + 1);
    switch (action.name) {
      case 'gen':
        return {
          interface: `// ${ctx.inputs.code}`,
          debug: `DWARF(${ctx.inputs.code})`,
          manifest: `{"src":"${ctx.inputs.code}"}`,
        };
      case 'useIface':
        return { bundle: `bundle[${ctx.inputs.iface}]` };
      case 'useDebug':
        return { report: `report(${ctx.inputs.dbg ?? 'no symbols'})` };
      case 'usePkg':
        return { pkg: `pkg(${ctx.inputs.mani ?? 'no manifest'})` };
      default:
        throw new Error(`unknown action ${action.name}`);
    }
  },
});

console.log('== 第一次构建（全量）==');
console.log((await builder.build()).ran);

console.log('\n== 第二次构建（无变化，全部跳过）==');
console.log((await builder.build()).ran, '调用次数:', Object.fromEntries(calls));

console.log('\n== 源改动，但 gen 的三份产物内容恰好不变 ==');
sources.set('src/main.ts', 'let api = 1 // comment');
// 源变化强制 gen 重跑；执行函数返回与上次逐字节相同的产物 -> 指纹不变，
// 三个消费者全部命中缓存。
const r3 = await builder.build({
  execute: async (action, ctx) => {
    calls.set(action.name, (calls.get(action.name) ?? 0) + 1);
    if (action.name === 'gen') {
      // 与第一次构建逐字节相同的产物 -> 三份指纹都不变
      return {
        interface: '// let api = 1',
        debug: 'DWARF(let api = 1)',
        manifest: '{"src":"let api = 1"}',
      };
    }
    // 理论上不会到达（消费者应被跳过）；保留兜底逻辑
    return { [action.outputs[0].name]: `cached(${action.name})` };
  },
});
console.log('重跑的动作:', r3.ran, '（仅 gen，消费者全部命中缓存）');
console.log('各动作累计调用次数:', Object.fromEntries(calls));
