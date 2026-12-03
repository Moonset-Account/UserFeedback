import { test } from 'node:test';
import assert from 'node:assert/strict';

import {
  Reason,
  analyzeReachability,
  computeBinding,
  createGraphState,
  normalizeGraphInput,
} from '../src/index.js';
import { canonicalJson } from '../src/util.js';
import { DOMAINS, baseEndpoints, baseGraph } from './helpers.js';

function stateWith(overrides = {}) {
  return createGraphState({
    domains: DOMAINS,
    graph: baseGraph(),
    endpoints: baseEndpoints(),
    ...overrides,
  });
}

test('正常场景：别名转发到同一主体的多个已验证邮箱，分析通过', () => {
  const state = stateWith();
  const analysis = analyzeReachability('ALIAS@Team.Example', state); // 大小写规范化
  assert.equal(analysis.root, 'alias@team.example');
  assert.equal(analysis.eligible, true);
  assert.equal(analysis.primaryCode, null);
  assert.deepEqual(analysis.principalIds, ['p1-alice']);
  assert.deepEqual(analysis.reachableEndpoints.map((e) => e.address).sort(), [
    'alice-second@team.example',
    'alice@team.example',
  ]);
  assert.ok(analysis.reachableAliases.includes('alias@team.example'));
});

test('边界：开放外部目的地导致 EXTERNAL_DESTINATION', () => {
  const analysis = analyzeReachability('external@team.example', stateWith());
  assert.equal(analysis.eligible, false);
  assert.equal(analysis.primaryCode, Reason.EXTERNAL_DESTINATION);
  assert.ok(analysis.findings.some((f) => f.address === 'vendor@external-mail.example'));
});

test('边界：空终点（空 forwards 别名）导致 EMPTY_ENDPOINT', () => {
  const analysis = analyzeReachability('empty@team.example', stateWith());
  assert.equal(analysis.primaryCode, Reason.EMPTY_ENDPOINT);
  assert.ok(analysis.findings.some((f) => f.code === Reason.EMPTY_ENDPOINT && f.address === 'empty@team.example'));

  // 经一层中转别名到达空列表节点也算空终点
  const chained = analyzeReachability('chain-empty@team.example', stateWith());
  assert.equal(chained.primaryCode, Reason.EMPTY_ENDPOINT);
  assert.ok(chained.findings.some((f) => f.address === 'mid@team.example'));
});

test('边界：内部域邮箱缺少已验证主体记录导致 UNVERIFIED_ENDPOINT', () => {
  const analysis = analyzeReachability('ghost-chain@team.example', stateWith());
  assert.equal(analysis.primaryCode, Reason.UNVERIFIED_ENDPOINT);
  assert.ok(analysis.findings.some((f) => f.address === 'ghost@team.example'));
});

test('边界：可达环路（双向环与自环）导致 REACHABLE_CYCLE', () => {
  const cycle = analyzeReachability('loop-a@team.example', stateWith());
  assert.equal(cycle.primaryCode, Reason.REACHABLE_CYCLE);
  const cycleFinding = cycle.findings.find((f) => f.code === Reason.REACHABLE_CYCLE);
  assert.ok(Array.isArray(cycleFinding.cycle) && cycleFinding.cycle.length >= 3);
  assert.ok(cycleFinding.cycle.includes('loop-a@team.example'));
  assert.ok(cycleFinding.cycle.includes('loop-b@team.example'));

  const self = analyzeReachability('selfloop@team.example', stateWith());
  assert.equal(self.primaryCode, Reason.REACHABLE_CYCLE);
  assert.ok(self.findings.some((f) => f.cycle?.length === 2 && f.cycle[0] === 'selfloop@team.example'));
});

test('边界：终点属于多个不同主体导致 PRINCIPAL_SPLIT', () => {
  const analysis = analyzeReachability('split@team.example', stateWith());
  assert.equal(analysis.primaryCode, Reason.PRINCIPAL_SPLIT);
  assert.deepEqual(analysis.principalIds, ['p1-alice', 'p2-bob']);
});

test('边界：根别名不存在导致 ALIAS_NOT_FOUND', () => {
  const analysis = analyzeReachability('does-not-exist@team.example', stateWith());
  assert.equal(analysis.primaryCode, Reason.ALIAS_NOT_FOUND);
});

test('拓扑：菱形汇合（同一节点经两条路径到达）不算环路', () => {
  const graph = {
    'diamond@team.example': ['left@team.example', 'right@team.example'],
    'left@team.example': ['shared@team.example'],
    'right@team.example': ['shared@team.example'],
    'shared@team.example': ['alice@team.example'],
  };
  const state = stateWith({ graph });
  const analysis = analyzeReachability('diamond@team.example', state);
  assert.equal(analysis.eligible, true, `不应误报环路: ${JSON.stringify(analysis.findings)}`);
  assert.equal(analysis.principalIds.length, 1);
  // 汇合节点只展开一次
  assert.equal(analysis.reachableAliases.filter((a) => a === 'shared@team.example').length, 1);
});

test('绑定哈希：转发顺序与对象键顺序不影响语义哈希', () => {
  const g1 = normalizeGraphInput({
    'a@team.example': ['alice@team.example', 'bob@team.example'],
  });
  const g2 = normalizeGraphInput({
    'a@team.example': ['bob@team.example', 'alice@team.example'],
  });
  const endpoints = { 'alice@team.example': 'p1', 'bob@team.example': 'p1' };
  const s1 = createGraphState({ domains: DOMAINS, graph: g1, endpoints });
  const s2 = createGraphState({ domains: DOMAINS, graph: g2, endpoints });
  const a1 = analyzeReachability('a@team.example', s1);
  const a2 = analyzeReachability('a@team.example', s2);
  const b1 = computeBinding(a1, s1, { applicantPrincipal: 'p1', graphVersion: 1 });
  const b2 = computeBinding(a2, s2, { applicantPrincipal: 'p1', graphVersion: 1 });
  assert.equal(b1.bindingHash, b2.bindingHash);
});

test('绑定哈希：改投到不同邮箱后哈希必然变化', () => {
  const endpoints = {
    'alice@team.example': 'p1',
    'bob@team.example': 'p1',
  };
  const s1 = createGraphState({
    domains: DOMAINS,
    graph: normalizeGraphInput({ 'a@team.example': ['alice@team.example'] }),
    endpoints,
  });
  const s2 = createGraphState({
    domains: DOMAINS,
    graph: normalizeGraphInput({ 'a@team.example': ['bob@team.example'] }),
    endpoints,
  });
  const h1 = computeBinding(analyzeReachability('a@team.example', s1), s1, { applicantPrincipal: 'p1', graphVersion: 1 }).bindingHash;
  const h2 = computeBinding(analyzeReachability('a@team.example', s2), s2, { applicantPrincipal: 'p1', graphVersion: 1 }).bindingHash;
  assert.notEqual(h1, h2);
});

test('canonicalJson 对键排序且可重复', () => {
  assert.equal(canonicalJson({ b: 1, a: { y: 1, x: 2 } }), canonicalJson({ a: { x: 2, y: 1 }, b: 1 }));
});
