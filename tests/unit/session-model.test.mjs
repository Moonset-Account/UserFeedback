import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  SESSIONS,
  DEFAULT_SESSION_ID,
  normalizeSessionId,
  readSessionIdFromLocation,
  findSession,
  resolveSession,
  buildReadyView,
} from '../../src/session-model.js';

test('场次目录：编号唯一，且每个场次都有互不相同的发行标签', () => {
  const ids = SESSIONS.map((s) => s.id);
  assert.equal(new Set(ids).size, ids.length, '场次编号不得重复');

  const labels = SESSIONS.map((s) => s.releaseLabel);
  assert.equal(new Set(labels).size, labels.length, '发行标签必须各自不同');

  for (const session of SESSIONS) {
    assert.match(session.id, /^S-\d{4}-\d{2}$/, `场次编号格式异常: ${session.id}`);
    assert.ok(session.releaseCode.length > 0, `${session.id} 缺少发行编号`);
    assert.ok(session.releaseLabel.includes(session.releaseCode),
      `${session.id} 的发行标签必须包含其发行编号`);
    assert.equal(session.readiness, 'ready');
  }
});

test('默认场次为目录中的 S-2026-01', () => {
  assert.equal(DEFAULT_SESSION_ID, 'S-2026-01');
  assert.ok(findSession(DEFAULT_SESSION_ID));
});

test('normalizeSessionId：trim 与空值处理', () => {
  assert.equal(normalizeSessionId('  S-2026-02 '), 'S-2026-02');
  assert.equal(normalizeSessionId('\tS-2026-03\n'), 'S-2026-03');
  assert.equal(normalizeSessionId(''), '');
  assert.equal(normalizeSessionId(null), '');
  assert.equal(normalizeSessionId(undefined), '');
});

test('findSession：精确、大小写归一、空白归一、空值回退默认', () => {
  assert.equal(findSession('S-2026-01').id, 'S-2026-01');
  assert.equal(findSession('s-2026-02').id, 'S-2026-02');
  assert.equal(findSession('  S-2026-03  ').id, 'S-2026-03');
  assert.equal(findSession('').id, DEFAULT_SESSION_ID);
  assert.equal(findSession(null).id, DEFAULT_SESSION_ID);
  assert.equal(findSession('S-9999'), null);
});

test('resolveSession：成功返回规范场次，失败保留原始请求编号（边界）', () => {
  const ok = resolveSession(' s-2026-02 ');
  assert.equal(ok.ok, true);
  assert.equal(ok.requestedId, 'S-2026-02');
  assert.equal(ok.session.id, 'S-2026-02');

  const empty = resolveSession('');
  assert.equal(empty.ok, true);
  assert.equal(empty.session.id, DEFAULT_SESSION_ID);

  const unknown = resolveSession('S-2026-9999');
  assert.deepEqual(unknown, { ok: false, requestedId: 'S-2026-9999', session: null });

  // 路径穿越样式的合成输入只被当作普通 key，绝不参与文件路径拼接。
  const weird = resolveSession('../../etc/passwd');
  assert.equal(weird.ok, false);
  assert.equal(weird.requestedId, '../../etc/passwd');
});

test('readSessionIdFromLocation：query 优先、hash 兜底、缺省默认', () => {
  assert.equal(readSessionIdFromLocation({ search: '?session=S-2026-02', hash: '' }), 'S-2026-02');
  assert.equal(readSessionIdFromLocation({ search: '?foo=1', hash: '#session=S-2026-03' }), 'S-2026-03');
  assert.equal(readSessionIdFromLocation({ search: '', hash: '' }), DEFAULT_SESSION_ID);
  assert.equal(readSessionIdFromLocation({ search: '?session=', hash: '' }), '');
  assert.equal(
    readSessionIdFromLocation({ search: '?session=%20s-2026-02%20', hash: '' }),
    's-2026-02',
  );
  assert.equal(readSessionIdFromLocation(null), DEFAULT_SESSION_ID);
});

test('buildReadyView：视图模型携带该场次自己的发行标签，绝不串场', () => {
  const view1 = buildReadyView(findSession('S-2026-01'));
  assert.equal(view1.sessionId, 'S-2026-01');
  assert.equal(view1.releaseLabel, SESSIONS[0].releaseLabel);
  assert.match(view1.statusText, /就绪/);

  const view2 = buildReadyView(findSession('S-2026-02'));
  assert.notEqual(view1.releaseLabel, view2.releaseLabel);
  assert.equal(view2.releaseCode, 'REL-2026-B02');

  const longView = buildReadyView(findSession('S-2026-03'));
  assert.ok(longView.releaseLabel.includes('③'));
  assert.equal(buildReadyView(null), null);
});
