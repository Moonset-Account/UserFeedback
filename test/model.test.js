// 纯逻辑单测：node --test test/model.test.js
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  block,
  buildDownload,
  collectText,
  del,
  ins,
  publicText,
  renderPublicHtml,
  sanitizeForPublic,
  strong,
  textNode,
  toPublicEnvelope,
} from '../src/model.js';
import { buildSampleInternalDoc, SECRET } from '../src/scenario.js';

describe('sanitizeForPublic：删除区与嵌套插入不外发', () => {
  it('del 整体丢弃，包括内部嵌套的 ins', () => {
    const root = block([
      textNode('头'),
      del([textNode(SECRET.deleted), ins([textNode(SECRET.nestedInDeletion)])]),
      textNode('尾'),
    ]);
    const text = publicText(root);
    assert.equal(text, '头尾');
    assert.ok(!text.includes(SECRET.deleted));
    assert.ok(!text.includes(SECRET.nestedInDeletion));

    const html = renderPublicHtml(root);
    assert.ok(!html.includes('<del'));
    assert.ok(!html.includes('<ins'));
    assert.ok(!html.includes(SECRET.deleted));
  });

  it('获准 ins 提升为普通正文，ins 标记本身不出现', () => {
    const root = block([ins([textNode('【公开正文-获准插入】')])]);
    assert.equal(publicText(root), '【公开正文-获准插入】');
    const html = renderPublicHtml(root);
    assert.ok(html.includes('【公开正文-获准插入】'));
    assert.ok(!html.includes('<ins'));
  });

  it('合法强调与作者正文中的同名字面词保留', () => {
    const root = block([
      strong([textNode('合法强调')]),
      textNode('字面词 '),
      strong([textNode('ins')]),
      textNode(' / '),
      strong([textNode('del')]),
    ]);
    const html = renderPublicHtml(root);
    assert.ok(html.includes('<strong>合法强调</strong>'));
    assert.ok(html.includes('<strong>ins</strong>'));
    assert.ok(html.includes('<strong>del</strong>'));
    // 这些是 strong 文本，不是审阅标记。
    assert.ok(!html.includes('<ins'));
    assert.ok(!html.includes('<del'));
  });

  it('文本按 HTML 转义，标记无法通过字面文本注入', () => {
    const root = block([textNode('<script>x</script>'), ins([textNode('<img src=x>')])]);
    const html = renderPublicHtml(root);
    assert.ok(html.includes('&lt;script&gt;'));
    assert.ok(html.includes('&lt;img src=x&gt;'));
    assert.ok(!html.includes('<script>'));
  });

  it('未登记节点类型被白名单拒绝', () => {
    assert.throws(() => sanitizeForPublic({ type: 'script', children: [] }), /未登记/);
  });

  it('合成样例稿的公开文本满足全部保留/删除约束', () => {
    const root = buildSampleInternalDoc();
    const text = publicText(root);
    assert.ok(text.includes('公开报道保留作者正文'));
    assert.ok(text.includes('合法强调'));
    assert.ok(text.includes('【公开正文-获准插入】'));
    assert.ok(text.includes('删除区开头删除区结尾'));
    assert.ok(text.includes('ins') && text.includes('del')); // 同名字面词
    assert.ok(!text.includes(SECRET.deleted));
    assert.ok(!text.includes(SECRET.nestedInDeletion));

    const html = renderPublicHtml(root);
    assert.ok(!/<ins|data-track|<del/.test(html));
  });

  it('下载副本与在线公开文本同源且同样不含退稿', () => {
    const root = buildSampleInternalDoc();
    const download = buildDownload(root);
    assert.equal(download.mime, 'text/plain');
    assert.equal(download.text, publicText(root));
    assert.ok(!download.text.includes(SECRET.deleted));
    assert.ok(!download.text.includes(SECRET.nestedInDeletion));
  });

  it('公开信封是白名单结构，不含任何内部字段', () => {
    const envelope = toPublicEnvelope({
      roundId: 'r1',
      seq: 1,
      revisionId: 'rev-37',
      root: buildSampleInternalDoc(),
      issuedAt: 123,
    });
    const keys = Object.keys(envelope).sort();
    assert.deepEqual(keys, [
      'bodyHtml',
      'bodyText',
      'channel',
      'download',
      'issuedAt',
      'revisionId',
      'roundId',
      'seq',
    ]);
    for (const key of keys) {
      assert.ok(!/state|draft|track|reason|internal/i.test(key));
    }
    assert.ok(!envelope.bodyText.includes(SECRET.deleted));
  });

  it('空 del / 仅含删除内容的 block 不产生正文', () => {
    const root = block([del([textNode('全删')])]);
    assert.equal(publicText(root), '');
    assert.deepEqual(collectText(sanitizeForPublic(root)), []);
  });
});
