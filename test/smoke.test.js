// 冒烟核验：所有浏览器/Node 模块均可被 ESM 加载，导出符号齐全。
import test from 'node:test';
import assert from 'node:assert/strict';

import * as data from '../src/data.js';
import * as reassemblerMod from '../src/reassembler.js';
import * as flow from '../src/flow.js';
import * as render from '../src/render.js';
import * as nodePort from '../src/node-port.js';

test('ESM 导入图完整，关键导出符号齐全', () => {
  assert.equal(typeof data.makeBatch, 'function');
  assert.equal(typeof data.makeChunk, 'function');
  assert.equal(typeof data.fnv1a, 'function');
  assert.equal(data.CHUNK_SIZE, 4096);
  assert.equal(typeof reassemblerMod.Reassembler, 'function');
  assert.equal(typeof flow.ChunkSender, 'function');
  assert.equal(typeof flow.ChunkReceiver, 'function');
  assert.equal(flow.PEAK_BUDGET_BYTES, 16 * 1024);
  assert.equal(typeof render.renderChunks, 'function');
  assert.equal(typeof render.renderAssembled, 'function');
  assert.equal(typeof nodePort.createDualPorts, 'function');
});
