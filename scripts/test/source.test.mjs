// Deterministic verification for the synthesis pipeline and the shipped
// public entry. Runs under `node --test` with no browser and no dependencies.

import { describe, test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { renderPage, interleaveEntries, buildDisplayPlan } from '../lib/synthesize.mjs';
import {
  compactToken,
  legacyGroupId,
  measureIdentifiers,
  utf8Bytes,
} from '../lib/budget.mjs';
import {
  escapeHtml,
  sanitizeAllowlisted,
  extractHeadingHtml,
  extractBodyHtml,
  stripHtmlComments,
} from '../lib/sanitize.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const repoRoot = join(here, '..', '..');
const dataDir = join(repoRoot, 'data');
const siteIndex = join(repoRoot, 'site', 'index.html');

// Top-level await is valid in ESM and keeps describe callbacks synchronous.
const canonicalSample = await loadJson(join(dataDir, 'proofs.sample.json'));
const canonicalRawSource = await readFile(join(dataDir, 'proofs.sample.json'), 'utf8');
const twoVolumeSample = await loadJson(join(dataDir, 'fixtures', 'two-volume.json'));

async function loadJson(path) {
  return JSON.parse(await readFile(path, 'utf8'));
}

function groupBlocks(html) {
  // Scope extraction to the rendered <main> so tag-like text inside the
  // inline <style>/<script> (e.g. comments mentioning disclosure elements)
  // can never be mistaken for a fold group.
  const mainMatch = /<main\b[^>]*>([\s\S]*?)<\/main>/.exec(html);
  const scope = mainMatch ? mainMatch[1] : html;
  const blocks = [];
  const re = /<details\b[\s\S]*?<\/details>/g;
  let match;
  while ((match = re.exec(scope)) !== null) blocks.push(match[0]);
  return blocks;
}

function openingTag(block) {
  return /<details\b[\s\S]*?>/.exec(block)[0];
}

function groupId(block) {
  return /\bid="([^"]+)"/.exec(openingTag(block))[1];
}

function isOpenBlock(block) {
  return /\bopen\b/.test(openingTag(block));
}

describe('canonical 37-paragraph / 3-volume sample', () => {
  const sample = canonicalSample;
  const rawSource = canonicalRawSource;
  const html = renderPage(sample);
  const plan = buildDisplayPlan(sample);
  const blocks = groupBlocks(html);
  const blockById = new Map(blocks.map((block) => [groupId(block), block]));

  test('sample has exactly 37 entries distributed 12/13/12 across 3 volumes', () => {
    assert.equal(sample.entries.length, 37);
    assert.equal(sample.volumes.length, 3);
    const counts = new Map(sample.volumes.map((v) => [v.key, 0]));
    for (const entry of sample.entries) counts.set(entry.volumeKey, counts.get(entry.volumeKey) + 1);
    assert.deepEqual(Object.fromEntries(counts), { v1: 12, v2: 13, v3: 12 });
  });

  test('entries interleave round-robin v1,v2,v3 with the extra v2 entry last', () => {
    const expectedVolumeOrder = [...Array(12)].flatMap(() => ['v1', 'v2', 'v3']).concat(['v2']);
    assert.equal(expectedVolumeOrder.length, 37);
    assert.deepEqual(plan.ordered.map((e) => e.volumeKey), expectedVolumeOrder);
  });

  test('compact identifiers are 37 unique one-byte tokens totaling 37 UTF-8 bytes', () => {
    assert.equal(plan.budget.count, 37);
    assert.deepEqual(
      plan.budget.compact.join(''),
      'abcdefghijklmnopqrstuvwxyzABCDEFGHIJK',
    );
    assert.equal(plan.budget.compact.length, 37);
    assert.equal(new Set(plan.budget.compact).size, 37);
    assert.ok(plan.budget.compact.every((token) => utf8Bytes(token) === 1));
    assert.equal(plan.budget.compactBytes, 37);

    const idsInHtml = blocks.map(groupId);
    assert.deepEqual(idsInHtml, plan.budget.compact);
    assert.equal(idsInHtml.reduce((sum, id) => sum + utf8Bytes(id), 0), 37);
  });

  test('legacy volume-name identifiers measure exactly 1554 UTF-8 bytes', () => {
    const legacyFirst = legacyGroupId('卷一', 1);
    assert.equal(
      legacyFirst,
      'collapsible-proof-group-卷一-para-01-ctl',
    );
    assert.equal(utf8Bytes(legacyFirst), 42);
    assert.equal(plan.budget.legacyPerIdentifierBytes, 42);
    assert.equal(plan.budget.legacyBytes, 1554);
    const measured = measureIdentifiers(plan.ordered, (key) =>
      sample.volumes.find((v) => v.key === key).name,
    );
    assert.equal(measured.legacyBytes, 37 * 42);
  });

  test('rendered page contains exactly 37 independent native fold groups', () => {
    assert.equal((html.match(/<details class="pf-fold/g) || []).length, 37);
    assert.equal(blocks.length, 37);
    for (const block of blocks) {
      const tag = openingTag(block);
      // A real `name` attribute would be whitespace-delimited; this must not
      // match the `name=` substring inside data-volume-name / data-same-name.
      assert.ok(!/(?:^|\s)name\s*=/.test(tag), 'details must not use shared/exclusive name attribute');
      assert.ok(/class="pf-fold pf-fold--v[123]"/.test(tag));
      assert.ok(/data-volume="v[123]"/.test(tag));
    }
  });

  test('each volume keeps exactly its own declared default-open paragraph', () => {
    const expectedOpenTokens = new Map();
    plan.ordered.forEach((entry, index) => {
      if (entry.defaultOpen) expectedOpenTokens.set(entry.volumeKey, compactToken(index));
    });
    assert.equal(expectedOpenTokens.size, 3);

    const openByVolume = new Map();
    for (const block of blocks) {
      const volume = /data-volume="(v[123])"/.exec(openingTag(block))[1];
      if (isOpenBlock(block)) {
        const list = openByVolume.get(volume) ?? [];
        list.push(groupId(block));
        openByVolume.set(volume, list);
      }
    }
    for (const [volume, token] of expectedOpenTokens) {
      assert.deepEqual(openByVolume.get(volume), [token], `volume ${volume} default`);
    }
  });

  test('same-name cross-volume pair receives distinct ids and no shared name', () => {
    const pair = plan.ordered.filter((e) => e.sameName === 'fanli');
    assert.equal(pair.length, 2);
    const tokens = pair.map((e) => compactToken(plan.ordered.indexOf(e)));
    assert.notEqual(tokens[0], tokens[1]);
    for (const token of tokens) {
      const block = blockById.get(token);
      assert.ok(block.includes('data-same-name="fanli"'));
      assert.ok(!/(?:^|\s)name\s*=/.test(openingTag(block)));
    }
    assert.ok(html.includes('凡例 · <em>校字三则</em>'));
    assert.ok(html.includes('凡例 · <em>通例五条</em>'));
  });

  test('native heading emphasis and approved body markup are preserved per group', () => {
    for (const entry of sample.entries) {
      const displayIndex = plan.ordered.indexOf(entry);
      const token = compactToken(displayIndex);
      const block = blockById.get(token);
      const heading = extractHeadingHtml(entry.fragmentHtml);
      const body = extractBodyHtml(entry.fragmentHtml);
      assert.ok(block.includes(`<h3 class="pf-title">${heading}</h3>`), `heading for ${token}`);
      assert.ok(block.includes(`<div class="pf-body">${body}</div>`), `body for ${token}`);
    }
    for (const needle of [
      '<em>初校</em>',
      '<em>夜读</em>',
      '<em>校字三则</em>',
      '<em>通例五条</em>',
      '<em>合校</em>',
    ]) {
      assert.ok(html.includes(needle), `expected preserved markup: ${needle}`);
    }
    const sourceEmCount = sample.entries.reduce((sum, e) => {
      const publicRegion = extractHeadingHtml(e.fragmentHtml) + extractBodyHtml(e.fragmentHtml);
      return sum + (publicRegion.match(/<em>/g) || []).length;
    }, 0);
    assert.equal((html.match(/<em>/g) || []).length, sourceEmCount);
  });

  test('internal tickets and marginalia codes vanish from the public source', () => {
    const ticketCodes = [...new Set([...rawSource.matchAll(/TQ-2026-\d{3}/g)].map((m) => m[0]))];
    const noteCodes = [...new Set([...rawSource.matchAll(/PN-2026-\d{3}/g)].map((m) => m[0]))];
    assert.equal(ticketCodes.length, 37);
    assert.equal(noteCodes.length, 37);

    for (const forbidden of [
      '题签',
      '旁批',
      'internal-ticket',
      'margin-note',
      'data-ticket',
      'data-note',
      'QX-',
      '<!--',
      '<aside',
      ...ticketCodes,
      ...noteCodes,
    ]) {
      assert.ok(!html.includes(forbidden), `public HTML must not contain ${JSON.stringify(forbidden)}`);
    }
  });

  test('public page references no external network resources', () => {
    assert.ok(!/https?:\/\//.test(html), 'no http(s) URLs in the public document');
    assert.ok(!/<script[^>]+src=/i.test(html));
    assert.ok(!/<link[^>]+href=/i.test(html));
    assert.ok(!/<img\b/i.test(html));
  });

  test('rendering is deterministic', () => {
    assert.equal(renderPage(sample), html);
    assert.equal(renderPage(JSON.parse(JSON.stringify(sample))), html);
  });

  test('committed site/index.html is a complete public entry with the same invariants', async () => {
    const committed = await readFile(siteIndex, 'utf8');
    assert.ok(committed.startsWith('<!doctype html>'));
    assert.equal((committed.match(/<details class="pf-fold/g) || []).length, 37);
    for (const forbidden of ['题签', '旁批', 'TQ-2026-', 'PN-2026-', 'internal-ticket', 'margin-note']) {
      assert.ok(!committed.includes(forbidden), `committed entry must not contain ${forbidden}`);
    }
    assert.ok(committed.includes('<em>初校</em>'));
    assert.ok(committed.includes('id="K"'));
  });
});

describe('two-volume interleaving fixture (normal multi-volume boundary)', () => {
  const sample = twoVolumeSample;
  const html = renderPage(sample);
  const plan = buildDisplayPlan(sample);
  const blocks = groupBlocks(html);

  test('six entries alternate a/b/a/b/a/b with one default open per volume', () => {
    assert.deepEqual(
      plan.ordered.map((e) => e.volumeKey),
      ['a', 'b', 'a', 'b', 'a', 'b'],
    );
    assert.deepEqual(plan.budget.compact, ['a', 'b', 'c', 'd', 'e', 'f']);
    assert.equal(plan.budget.compactBytes, 6);
    const openIds = blocks.filter(isOpenBlock).map(groupId).sort();
    assert.deepEqual(openIds, ['a', 'b']);
  });

  test('cross-volume same-name pair stays distinct and internal markers are stripped', () => {
    const pairBlocks = blocks.filter((b) => b.includes('data-same-name="tongti"'));
    assert.equal(pairBlocks.length, 2);
    assert.notEqual(groupId(pairBlocks[0]), groupId(pairBlocks[1]));
    for (const forbidden of ['题签', '旁批', 'TQ-F2-', 'PN-F2-', 'internal-ticket', 'margin-note']) {
      assert.ok(!html.includes(forbidden));
    }
    assert.ok(html.includes('<strong>粗体</strong>'));
  });
});

describe('encoding and markup boundary conditions', () => {
  test('compactToken stays unique across a 3700-entry scale and crosses one-byte alphabet', () => {
    assert.equal(compactToken(0), 'a');
    assert.equal(compactToken(25), 'z');
    assert.equal(compactToken(26), 'A');
    assert.equal(compactToken(36), 'K');
    assert.equal(compactToken(61), '9');
    assert.equal(compactToken(62), 'ba');
    const tokens = Array.from({ length: 3700 }, (_, i) => compactToken(i));
    assert.equal(new Set(tokens).size, 3700);
    assert.ok(tokens.every((t) => utf8Bytes(t) <= 2));
    assert.throws(() => compactToken(-1), RangeError);
  });

  test('escapeHtml neutralizes structural characters', () => {
    assert.equal(escapeHtml(`A & B <C> "D" 'E'`), 'A &amp; B &lt;C&gt; &quot;D&quot; &#39;E&#39;');
  });

  test('allowlist encoder keeps em/strong/p and escapes disallowed tags', () => {
    const out = sanitizeAllowlisted(
      `<p>ok <em>强调</em><script>alert(1)</script><img src="x"></p>`,
      ['p', 'em', 'strong', 'br'],
    );
    assert.ok(out.startsWith('<p>ok <em>强调</em>'));
    assert.ok(out.includes('</em>'));
    assert.ok(out.includes('&lt;script&gt;alert(1)&lt;/script&gt;'));
    assert.ok(!out.includes('<script>'));
    assert.ok(out.includes('&lt;img src=&quot;x&quot;&gt;'));
    assert.ok(out.endsWith('</p>'));
  });

  test('comments are removed and mixed fragment extracts only public regions', () => {
    const fragment = [
      `<h3 class='proof-heading'>标题 <em>重点</em></h3>`,
      `<!-- 内部题签 TQ-X-999 机密 -->`,
      `<div class='internal-ticket'>题签 TQ-X-999</div>`,
      `<aside class='margin-note'>旁批 PN-X-999</aside>`,
      `<div class='proof-body'><p>获准正文</p></div>`,
    ].join('');
    assert.ok(!stripHtmlComments(fragment).includes('TQ-X-999 机密'));
    assert.equal(extractHeadingHtml(fragment), '标题 <em>重点</em>');
    assert.equal(extractBodyHtml(fragment), '<p>获准正文</p>');
    const page = renderPage({
      meta: { title: '边界' },
      volumes: [{ key: 'solo', name: '独卷', title: '册' }],
      entries: [{ volumeKey: 'solo', seq: 1, defaultOpen: true, fragmentHtml: fragment }],
    });
    assert.ok(!page.includes('TQ-X-999'));
    assert.ok(!page.includes('题签'));
    assert.ok(!page.includes('旁批'));
  });

  test('boundary fixture neutralizes injected tags inside the rendered group', async () => {
    const sample = await loadJson(join(dataDir, 'fixtures', 'boundary.json'));
    const html = renderPage(sample);
    const block = groupBlocks(html)[0];
    assert.ok(block.includes('<strong>粗</strong>'));
    assert.ok(block.includes('<em>强调</em>'));
    assert.ok(block.includes('&lt;img'));
    assert.ok(block.includes('&lt;script&gt;var boundaryProbe = 1;&lt;/script&gt;'));
    assert.ok(!block.includes('<img'));
    assert.ok(!block.includes('<script>'));
    assert.ok(isOpenBlock(block));
  });

  test('interleave rejects unknown volume keys', () => {
    assert.throws(
      () => interleaveEntries([{ volumeKey: 'ghost', seq: 1 }], ['v1']),
      /unknown volumeKey/,
    );
  });
});
