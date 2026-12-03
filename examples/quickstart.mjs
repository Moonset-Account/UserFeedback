// Runnable end-to-end demonstration of mask-patch.
// Run: node examples/quickstart.mjs
import {
  defineSchema,
  applyPatch,
  composePatches,
  composePatchesForBase,
  PatchError,
} from '../src/index.js';

const schema = defineSchema({
  name: 'OrderEvent',
  fields: {
    eventId: { type: 'string' },
    version: { type: 'number' },
    remark: { type: 'string', nullable: true },
    customer: {
      type: 'record',
      fields: {
        name: { type: 'string' },
        address: { type: 'record', fields: { city: { type: 'string' } } },
      },
    },
    labels: { type: 'map', value: { type: 'string' } },
    payload: {
      type: 'oneof',
      branches: {
        text: { fields: { content: { type: 'string' } } },
        image: { fields: { url: { type: 'string' }, width: { type: 'number' } } },
      },
    },
  },
  extensions: { 101: { type: 'string' } },
});

const message = {
  eventId: 'evt-1',
  version: 1,
  remark: null,
  customer: { name: 'Ada', address: { city: 'Shanghai' } },
  labels: { env: 'prod', 'a.b': 'old' },
  payload: { text: { content: 'hello' } },
  101: 'declared-ext',
  999: { unknown: true }, // 只认识编号的未知扩展，原样保留
};

// 1) 局部更新：掩码中缺少 values 键 => 删除；显式 null => 按模式保存。
const patch = {
  mask: ['version', 'remark', 'customer.address.city', 'labels.a\\.b', 'payload.image.url', 'payload.image.width', '#101'],
  values: {
    version: 2,
    remark: null, // 显式空值（字段 nullable）
    'customer.address.city': 'Beijing',
    'labels.a\\.b': 'new',
    'payload.image.url': 'https://img/x.png', // 切换互斥分支：引擎清除旧 text 分支
    'payload.image.width': 800,
    '#101': 'updated-ext',
  },
};

const updated = applyPatch(message, patch, schema);
console.log('updated payload:', JSON.stringify(updated.payload));
console.log('escaped map key:', updated.labels['a.b']);
console.log('unknown extension 999 preserved:', JSON.stringify(updated[999]));
console.log('original message untouched:', message.version, JSON.stringify(message.payload));

// 2) 整笔拒绝：父子路径并列。
try {
  applyPatch(message, { mask: ['customer', 'customer.name'], values: { customer: {}, 'customer.name': 'X' } }, schema);
} catch (err) {
  console.log('rejected parent/child:', err.code);
}

// 3) 补丁合成：一次应用合成补丁 == 按次序应用两次。
const p1 = { mask: ['version'], values: { version: 3 } };
const p2 = { mask: ['version'], values: { version: 4 } };
const composed = composePatches(p1, p2, schema);
const once = applyPatch(message, composed, schema);
const twice = applyPatch(applyPatch(message, p1, schema), p2, schema);
console.log('composition equivalent:', JSON.stringify(once) === JSON.stringify(twice), 'version =', once.version);

// 4) 需要先看到旧分支的交错合成：基于已知消息做精确合成（保留两步的等价替代）。
const tricky1 = {
  mask: ['payload.image.url', 'payload.text'],
  values: {
    'payload.image.url': 'u',
    'payload.text': { content: 'late-text' }, // 后写 text 分支 => 最终激活 text
  },
};
const tricky2 = { mask: ['payload.text'] }; // 列出掩码但无 values 键 => 删除 text 分支
const exact = composePatchesForBase(tricky1, tricky2, message, schema);
console.log('base-aware composed mask:', exact.mask);
console.log('base-aware result payload:', JSON.stringify(applyPatch(message, exact, schema).payload));

// PatchError 携带稳定 code。
console.log('PatchError is Error:', new PatchError('X', 'y') instanceof Error);
