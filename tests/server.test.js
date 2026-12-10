import { test, before, after } from 'node:test';
import assert from 'node:assert/strict';
import { createStaticServer } from '../tools/server.js';

// Real HTTP checks over a localhost ephemeral port. No external targets.
let server;
let base;

before(async () => {
  server = createStaticServer();
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const { port } = server.address();
  base = `http://127.0.0.1:${port}`;
});

after(async () => {
  await new Promise((resolve) => server.close(resolve));
});

const PATHS = [
  '/index.html',
  '/styles.css',
  '/src/app.js',
  '/src/store.js',
  '/src/protocol.js',
  '/src/frames.js',
  '/src/generator.js',
  '/tests/selftest.html',
  '/tests/dom-stub.js',
];

test('every browser entry file is served over localhost HTTP', async () => {
  for (const path of PATHS) {
    const res = await fetch(base + path);
    assert.equal(res.status, 200, `${path} status`);
    const body = await res.text();
    assert.ok(body.length > 0, `${path} body`);
    if (path.endsWith('.html')) {
      assert.match(res.headers.get('content-type'), /text\/html/);
    }
    if (path.endsWith('.js')) {
      assert.match(res.headers.get('content-type'), /text\/javascript/);
    }
  }
});

test('demo page imports the module graph and declares the plot canvas', async () => {
  const html = await (await fetch(base + '/index.html')).text();
  assert.match(html, /src\/app\.js/);
  assert.match(html, /id="level-canvas"/);
  assert.match(html, /id="last-packet"/);
});

test('self-test page imports all four core modules by relative path', async () => {
  const html = await (await fetch(base + '/tests/selftest.html')).text();
  for (const mod of ['store.js', 'protocol.js', 'frames.js', 'generator.js']) {
    assert.ok(html.includes(`../src/${mod}`), `selftest.html should import ../src/${mod}`);
  }
});

test('health endpoint and containment guard', async () => {
  const health = await fetch(base + '/healthz');
  assert.equal(await health.text(), 'ok');

  // Percent-encoded traversal stays inside the sandbox claim: the literal
  // "%2e%2e" segment is not decoded, so it cannot name the parent directory.
  const encoded = await fetch(base + '/%2e%2e/%2e%2e/etc/passwd');
  assert.ok(encoded.status === 403 || encoded.status === 404, `encoded traversal ${encoded.status}`);

  // Absolute path outside ROOT is rejected even if a file happens to exist.
  const outside = await fetch(base + '/../../../../etc/hosts');
  assert.ok(outside.status === 403 || outside.status === 404, `outside status ${outside.status}`);

  const missing = await fetch(base + '/nope.js');
  assert.equal(missing.status, 404);
});
