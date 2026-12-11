import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  LOCALES,
  MANIFEST_BYTES,
  COVER_BYTES,
  COVER_PATH,
  ManifestLoader,
  LocaleSelection,
  parseManifestText,
  buildOfflineDocument,
  collectExternalReferences,
  byteLength,
  sha256Hex,
} from '../public/core.mjs';
import {
  PUBLIC_BUDGET_BYTES,
  FORBIDDEN_MARKERS,
  FORBIDDEN_NAMESPACES,
  countForbiddenMarkers,
  findForbidden,
} from '../lib/contract.mjs';

import { ensureAssets } from './_assets.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const EN = path.join(ROOT, 'public/data/en.json');
const FR = path.join(ROOT, 'public/data/fr.json');
const COVER = path.join(ROOT, 'public/assets/cover.bin');

before(ensureAssets);

async function loadFixtures() {
  return {
    en: await readFile(EN, 'utf8'),
    fr: await readFile(FR, 'utf8'),
    cover: new Uint8Array(await readFile(COVER)),
  };
}

/** A fake fetch that serves the real fixture bytes and can delay per URL. */
function makeFetch(fixtures, { delays = {} } = {}) {
  const calls = [];
  const fetchImpl = async (input) => {
    const url = new URL(String(input), 'http://localhost');
    calls.push(url.pathname);
    const delay = delays[url.pathname] ?? 0;
    if (delay > 0) await new Promise((resolve) => setTimeout(resolve, delay));
    if (url.pathname === '/data/en.json') {
      return new Response(fixtures.en, { status: 200 });
    }
    if (url.pathname === '/data/fr.json') {
      return new Response(fixtures.fr, { status: 200 });
    }
    if (url.pathname === COVER_PATH) {
      return new Response(fixtures.cover, { status: 200 });
    }
    return new Response('nope', { status: 404 });
  };
  return { fetchImpl, calls };
}

test('public assets have exact contract sizes', async () => {
  const fixtures = await loadFixtures();
  assert.equal(byteLength(fixtures.en), MANIFEST_BYTES, 'en manifest must be 512 bytes');
  assert.equal(byteLength(fixtures.fr), MANIFEST_BYTES, 'fr manifest must be 512 bytes');
  assert.equal(fixtures.cover.byteLength, COVER_BYTES, 'cover must be 4096 bytes');
  assert.equal(PUBLIC_BUDGET_BYTES, 5120);
  assert.equal(MANIFEST_BYTES * 2 + COVER_BYTES, PUBLIC_BUDGET_BYTES);
});

test('cover is a valid PNG with the declared dimensions', async () => {
  const { cover } = await loadFixtures();
  const sig = Buffer.from(cover.subarray(0, 8));
  assert.deepEqual([...sig], [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]);
  const ihdr = Buffer.from(cover.subarray(12, 16)).toString('latin1');
  assert.equal(ihdr, 'IHDR');
  const width = Buffer.from(cover.subarray(16, 20)).readUInt32BE(0);
  const height = Buffer.from(cover.subarray(20, 24)).readUInt32BE(0);
  assert.equal(width, 64);
  assert.equal(height, 64);
});

test('both locales share byte-identical cover digests', async () => {
  const fixtures = await loadFixtures();
  const en = parseManifestText(fixtures.en, 'en');
  const fr = parseManifestText(fixtures.fr, 'fr');
  assert.equal(en.cover.sha256, fr.cover.sha256);
  assert.equal(en.cover.path, fr.cover.path);
  assert.equal(en.cover.bytes, COVER_BYTES);
  const digest = await sha256Hex(fixtures.cover);
  assert.equal(digest, en.cover.sha256, 'declared digest must match the real cover');
});

test('manifests validate for their own locale and carry only public pages', async () => {
  const fixtures = await loadFixtures();
  for (const locale of LOCALES) {
    const manifest = parseManifestText(fixtures[locale], locale);
    assert.equal(manifest.locale, locale);
    for (const page of manifest.approvedPages) {
      assert.ok(
        page.kind === 'cover' || page.kind === 'public',
        `page ${page.id} has non-public kind ${page.kind}`,
      );
    }
  }
});

test('a locale-swapped manifest is rejected, not silently applied', async () => {
  const fixtures = await loadFixtures();
  assert.throws(
    () => parseManifestText(fixtures.fr, 'en'),
    (error) => error.code === 'locale-mismatch',
  );
  assert.throws(
    () => parseManifestText(fixtures.en, 'fr'),
    (error) => error.code === 'locale-mismatch',
  );
});

/** Re-pad an arbitrary manifest object to the exact 512-byte contract. */
function padManifest(object) {
  const clone = { ...object, _padding: '' };
  let padding = '';
  for (;;) {
    const text = JSON.stringify({ ...clone, _padding: padding });
    const size = byteLength(text);
    if (size === MANIFEST_BYTES) return text;
    assert.ok(size < MANIFEST_BYTES, `cannot pad manifest: ${size} bytes`);
    padding += '0'.repeat(MANIFEST_BYTES - size);
  }
}

test('manifest validation rejects malformed and over-budget payloads', async () => {
  const fixtures = await loadFixtures();
  assert.throws(() => parseManifestText(fixtures.en + ' ', 'en'), /expected 512/);
  assert.throws(() => parseManifestText(fixtures.en.slice(0, -1), 'en'), /expected 512/);

  const badPath = { ...JSON.parse(fixtures.en), cover: { ...JSON.parse(fixtures.en).cover, path: '//evil.example/x.png' } };
  assert.throws(() => parseManifestText(padManifest(badPath), 'en'), /cover path/);

  const badKind = JSON.parse(fixtures.en);
  badKind.approvedPages = [...badKind.approvedPages, { id: 'extras', kind: 'internal' }];
  assert.throws(() => parseManifestText(padManifest(badKind), 'en'), /not public/);

  const badDigest = JSON.parse(fixtures.en);
  badDigest.cover = { ...badDigest.cover, sha256: 'ABC' };
  assert.throws(() => parseManifestText(padManifest(badDigest), 'en'), /digest/);

  const badDownload = { ...JSON.parse(fixtures.en), download: { filename: '../../staff.html' } };
  assert.throws(() => parseManifestText(padManifest(badDownload), 'en'), /filename/);
});

test('public responses and offline copies contain zero internal markers', async () => {
  const fixtures = await loadFixtures();
  const surfaces = {
    'en manifest': fixtures.en,
    'fr manifest': fixtures.fr,
    'core module': await readFile(path.join(ROOT, 'public/core.mjs'), 'utf8'),
    'app module': await readFile(path.join(ROOT, 'public/app.js'), 'utf8'),
    'index page': await readFile(path.join(ROOT, 'public/index.html'), 'utf8'),
    styles: await readFile(path.join(ROOT, 'public/styles.css'), 'utf8'),
    cover: Buffer.from(fixtures.cover).toString('latin1'),
  };

  for (const locale of LOCALES) {
    const manifest = parseManifestText(fixtures[locale], locale);
    surfaces[`offline ${locale}`] = buildOfflineDocument(manifest, fixtures.cover);
  }

  for (const [label, text] of Object.entries(surfaces)) {
    assert.equal(countForbiddenMarkers(text), 0, `${label} leaks a forbidden marker`);
    for (const namespace of FORBIDDEN_NAMESPACES) {
      assert.ok(!text.includes(namespace), `${label} leaks namespace token ${namespace}`);
    }
  }
});

test('the synthetic internal fixture does contain the markers (test is not vacuous)', async () => {
  const files = [
    'fixtures/internal-staff/cover.bin',
    'fixtures/internal-staff/page.html',
    'fixtures/internal-staff/staff.json',
  ];
  for (const file of files) {
    const text = await readFile(path.join(ROOT, file), 'latin1');
    assert.ok(findForbidden(text).length > 0, `${file} should carry a marker`);
  }
  assert.ok(FORBIDDEN_MARKERS.length >= 3);
});

test('offline copy is self-contained and embeds the shared cover exactly', async () => {
  const fixtures = await loadFixtures();
  for (const locale of LOCALES) {
    const manifest = parseManifestText(fixtures[locale], locale);
    const html = buildOfflineDocument(manifest, fixtures.cover);
    assert.deepEqual(collectExternalReferences(html), []);
    assert.ok(!/<script/i.test(html));
    assert.ok(html.includes('data:image/png;base64,'));
    assert.ok(html.includes(`<html lang="${locale}">`));
    assert.match(html, /class="download"|proof-locale/);

    // The embedded base64 must decode to exactly the shared 4096 bytes.
    const match = html.match(/data:image\/png;base64,([A-Za-z0-9+/=]+)/);
    assert.ok(match, 'embedded cover data URI');
    const decoded = Buffer.from(match[1], 'base64');
    assert.equal(decoded.byteLength, COVER_BYTES);
    assert.deepEqual([...decoded], [...fixtures.cover]);
  }
});

test('cold switch loads both manifests + one cover exactly once (5120 B)', async () => {
  const fixtures = await loadFixtures();
  const { fetchImpl, calls } = makeFetch(fixtures);
  const loader = new ManifestLoader({ fetchImpl });
  const selection = new LocaleSelection({ loader });

  await selection.select('en');
  await selection.select('fr');
  await selection.select('en');
  await selection.select('fr');

  const usage = loader.usage();
  assert.equal(usage.totalBytes, PUBLIC_BUDGET_BYTES, 'must be exactly 5120 bytes');
  assert.equal(calls.filter((p) => p === '/data/en.json').length, 1);
  assert.equal(calls.filter((p) => p === '/data/fr.json').length, 1);
  assert.equal(calls.filter((p) => p === COVER_PATH).length, 1);

  const perPath = Object.fromEntries(usage.entries.map((e) => [e.key, e.bytes]));
  assert.deepEqual(perPath, {
    'manifest:en': 512,
    'manifest:fr': 512,
    cover: 4096,
  });
});

test('late French response is discarded after switching back to English', async () => {
  const fixtures = await loadFixtures();
  const { fetchImpl } = makeFetch(fixtures, { delays: { '/data/fr.json': 120 } });
  const loader = new ManifestLoader({ fetchImpl });
  const selection = new LocaleSelection({ loader });

  const english = selection.select('en');
  await english;
  assert.equal(selection.state.downloadFilename, 'proof-pack-en.html');

  const french = selection.select('fr');
  // Switch back before the delayed French manifest lands.
  const backToEnglish = selection.select('en');
  await Promise.all([french, backToEnglish]);
  // Give any late timer the chance to fire and (wrongly) apply.
  await new Promise((resolve) => setTimeout(resolve, 200));

  const state = selection.state;
  assert.equal(state.locale, 'en');
  assert.equal(state.downloadFilename, 'proof-pack-en.html');
  assert.ok(state.staleIgnored >= 1, 'the late response must be recorded as stale');
  assert.match(state.downloadHtml, /<html lang="en">/);

  const usage = loader.usage();
  // en + fr manifest once each, cover once; the stale response is identical
  // bytes and does not add to the budget a second time.
  assert.equal(usage.totalBytes, PUBLIC_BUDGET_BYTES);
});

test('concurrent duplicate requests dedupe to one manifest transfer', async () => {
  const fixtures = await loadFixtures();
  const { fetchImpl, calls } = makeFetch(fixtures, { delays: { '/data/en.json': 80 } });
  const loader = new ManifestLoader({ fetchImpl });

  await Promise.all([
    loader.loadManifest('en'),
    loader.loadManifest('en'),
    loader.loadManifest('en'),
  ]);
  assert.equal(calls.filter((p) => p === '/data/en.json').length, 1);
  assert.equal(loader.usage().totalBytes, 512);
});

test('cover digest mismatch fails closed instead of rendering', async () => {
  const fixtures = await loadFixtures();
  const tampered = new Uint8Array(fixtures.cover);
  tampered[100] ^= 0xff;
  const fetchImpl = async (input) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname === '/data/en.json') return new Response(fixtures.en);
    return new Response(tampered);
  };
  const loader = new ManifestLoader({ fetchImpl });
  const selection = new LocaleSelection({ loader });
  const result = await selection.select('en');
  assert.equal(result.applied, false);
  assert.equal(selection.state.locale, null);
  assert.equal(selection.state.error.code, 'cover');
});

test('stale response cannot resurrect after a newer failure', async () => {
  const fixtures = await loadFixtures();
  let failFrench = false;
  const fetchImpl = async (input) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname === '/data/fr.json') {
      await new Promise((resolve) => setTimeout(resolve, 100));
      if (failFrench) return new Response('forbidden', { status: 403 });
      return new Response(fixtures.fr);
    }
    if (url.pathname === '/data/en.json') return new Response(fixtures.en);
    return new Response(fixtures.cover);
  };
  const loader = new ManifestLoader({ fetchImpl });
  const selection = new LocaleSelection({ loader });

  await selection.select('en');
  failFrench = true;
  const french = selection.select('fr');
  await selection.select('en');
  await french;

  // The French request failed *and* was superseded; English must remain clean.
  assert.equal(selection.state.locale, 'en');
  assert.equal(selection.state.downloadFilename, 'proof-pack-en.html');
});

test('unsupported locales never reach the network', async () => {
  const fixtures = await loadFixtures();
  const { fetchImpl, calls } = makeFetch(fixtures);
  const loader = new ManifestLoader({ fetchImpl });
  const selection = new LocaleSelection({ loader });

  for (const bad of ['de', 'staff', '../data/en.json', '', null]) {
    await assert.rejects(selection.select(bad), /unsupported locale/);
  }
  assert.equal(calls.length, 0);
});
