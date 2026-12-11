import { test, before } from 'node:test';
import assert from 'node:assert/strict';
import { once } from 'node:events';

import { createServer, FIXED_BYTES, PUBLIC_BUDGET_BYTES, auditPublicBody } from '../server.js';
import {
  FORBIDDEN_MARKERS,
  FORBIDDEN_NAMESPACES,
  countForbiddenMarkers,
} from '../lib/contract.mjs';
import { ensureAssets } from './_assets.js';

before(ensureAssets);

async function withServer(run) {
  const server = createServer();
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  const { port } = server.address();
  const base = `http://127.0.0.1:${port}`;
  try {
    await run({ base, server });
  } finally {
    server.close();
    await once(server, 'close');
  }
}

async function get(base, pathname) {
  const response = await fetch(base + pathname, { redirect: 'manual' });
  const body = Buffer.from(await response.arrayBuffer());
  return { response, body };
}

test('serves the demo entry and modules with a strict CSP', async () => {
  await withServer(async ({ base }) => {
    for (const [pathname, type] of [
      ['/', 'text/html'],
      ['/app.js', 'text/javascript'],
      ['/core.mjs', 'text/javascript'],
      ['/styles.css', 'text/css'],
    ]) {
      const { response, body } = await get(base, pathname);
      assert.equal(response.status, 200, pathname);
      assert.match(response.headers.get('content-type') ?? '', new RegExp(type));
      assert.ok(body.length > 0);
      const csp = response.headers.get('content-security-policy') ?? '';
      assert.match(csp, /default-src 'none'/);
      assert.match(csp, /frame-ancestors 'none'/);
      assert.equal(response.headers.get('x-content-type-options'), 'nosniff');
    }
  });
});

test('public manifests and cover are byte-exact and within the 5120 budget', async () => {
  await withServer(async ({ base }) => {
    const total = { bytes: 0 };
    for (const [pathname, expected] of Object.entries(FIXED_BYTES)) {
      const { response, body } = await get(base, pathname);
      assert.equal(response.status, 200, pathname);
      assert.equal(body.length, expected, `${pathname} size`);
      assert.equal(response.headers.get('content-length'), String(expected));
      assert.equal(response.headers.get('x-body-bytes'), String(expected));
      total.bytes += body.length;
    }
    assert.equal(total.bytes, PUBLIC_BUDGET_BYTES);
    assert.equal(total.bytes, 5120);
  });
});

test('zero internal markers appear in any public response body', async () => {
  await withServer(async ({ base }) => {
    const paths = [
      '/',
      '/index.html',
      '/app.js',
      '/core.mjs',
      '/styles.css',
      '/data/en.json',
      '/data/fr.json',
      '/assets/cover.bin',
    ];
    for (const pathname of paths) {
      const { response, body } = await get(base, pathname);
      assert.equal(response.status, 200, pathname);
      const text = body.toString('latin1');
      assert.equal(countForbiddenMarkers(text), 0, `${pathname} leaks a marker`);
      for (const namespace of FORBIDDEN_NAMESPACES) {
        assert.ok(!text.includes(namespace), `${pathname} leaks ${namespace}`);
      }
    }
  });
});

test('staff paths and traversal are hard 404s and never touch fixtures', async () => {
  await withServer(async ({ base }) => {
    const attempts = [
      '/staff/',
      '/staff/cover.bin',
      '/staff/page.html',
      '/staff/staff.json',
      '/fixtures/internal-staff/cover.bin',
      '/fixtures/internal-staff/page.html',
      '/../fixtures/internal-staff/cover.bin',
      '/data/../fixtures/internal-staff/staff.json',
      '/data/staff.json',
      '/data/de.json',
      '/assets/cover.png',
      '/%2e%2e/fixtures/internal-staff/cover.bin',
      '/assets/%2e%2e/%2e%2e/fixtures/internal-staff/cover.bin',
      '/data/en.json%00.png',
    ];
    for (const pathname of attempts) {
      const { response, body } = await get(base, pathname);
      assert.equal(response.status, 404, `${pathname} must be 404`);
      const text = body.toString('latin1');
      assert.equal(countForbiddenMarkers(text), 0, `${pathname} 404 body leaks a marker`);
      assert.ok(!text.includes('INTERNAL'), `${pathname} 404 body leaks a marker`);
    }
  });
});

test('non-GET/HEAD methods are rejected', async () => {
  await withServer(async ({ base }) => {
    const response = await fetch(`${base}/data/en.json`, { method: 'POST', body: 'x' });
    assert.equal(response.status, 405);
  });
});

test('HEAD returns the exact content-length with no body', async () => {
  await withServer(async ({ base }) => {
    const response = await fetch(`${base}/assets/cover.bin`, { method: 'HEAD' });
    assert.equal(response.status, 200);
    assert.equal(response.headers.get('content-length'), '4096');
    const body = await response.arrayBuffer();
    assert.equal(body.byteLength, 0);
  });
});

test('?delay changes latency but not a single body byte', async () => {
  await withServer(async ({ base }) => {
    const fast = await get(base, '/data/fr.json');
    const started = Date.now();
    const slow = await get(base, '/data/fr.json?delay=250');
    const elapsed = Date.now() - started;
    assert.ok(elapsed >= 240, `expected >=240ms, got ${elapsed}ms`);
    assert.equal(slow.body.length, 512);
    assert.deepEqual(slow.body, fast.body);
    assert.equal(slow.response.headers.get('x-body-bytes'), '512');
  });
});

test('delays are clamped and invalid values are ignored', async () => {
  await withServer(async ({ base }) => {
    const started = Date.now();
    const { body } = await get(base, '/data/en.json?delay=-5');
    const elapsed = Date.now() - started;
    assert.ok(elapsed < 200, 'negative delay must not stall');
    assert.equal(body.length, 512);
  });
});

test('the response-body audit refuses internally marked payloads', async () => {
  assert.throws(
    () => auditPublicBody('probe', Buffer.from(FORBIDDEN_MARKERS[0], 'latin1')),
    /refusing to serve/,
  );
  assert.throws(
    () => auditPublicBody('probe', Buffer.from('see /staff/', 'latin1')),
    /refusing to serve/,
  );
  assert.doesNotThrow(() => auditPublicBody('probe', Buffer.from('public cover', 'latin1')));
});
