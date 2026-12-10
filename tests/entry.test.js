import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { setTimeout as delay } from 'node:timers/promises';

// Verifies the exact documented entry point `node tools/server.js` really
// starts and serves the demo page. Runs only against 127.0.0.1.

const SERVER = fileURLToPath(new URL('../tools/server.js', import.meta.url));

async function tryStartOnce(port) {
  const base = `http://127.0.0.1:${port}`;
  const child = spawn(process.execPath, [SERVER], {
    env: { ...process.env, PORT: String(port) },
    stdio: ['ignore', 'pipe', 'pipe'],
  });

  let output = '';
  const errors = [];
  child.stdout.on('data', (chunk) => { output += chunk; });
  child.stderr.on('data', (chunk) => { errors.push(String(chunk)); });

  try {
    let up = false;
    for (let i = 0; i < 30 && !up; i += 1) {
      await delay(100);
      // A port clash is the only expected spawn failure; bail out early and
      // let the caller retry on another port instead of waiting out the loop.
      if (errors.some((e) => /EADDRINUSE/.test(e))) return { up: false, clash: true, child, output, errors };
      try {
        const res = await fetch(base + '/healthz');
        up = res.ok;
      } catch {
        up = false;
      }
    }
    return { up, clash: false, child, output, errors, base };
  } catch (err) {
    return { up: false, clash: false, child, output, errors, err };
  }
}

test('documented entry `node tools/server.js` serves the demo and self-test', async () => {
  let started = null;
  for (let attempt = 0; attempt < 6 && !started; attempt += 1) {
    const port = 5000 + Math.floor(Math.random() * 1500);
    const result = await tryStartOnce(port);
    if (result.up) {
      started = result;
    } else {
      result.child.kill('SIGTERM');
      await delay(50);
      result.child.kill('SIGKILL');
      if (!result.clash && attempt === 5) {
        assert.fail(`server did not come up; stderr=${result.errors.join('')}`);
      }
    }
  }
  assert.ok(started, 'server never started on a free port');

  const { base, output } = started;
  try {
    assert.match(output, /open http:\/\/127\.0\.0\.1:/, 'startup banner should print the URL');

    const demo = await fetch(base + '/index.html');
    assert.equal(demo.status, 200);
    assert.match(await demo.text(), /id="level-canvas"/);

    const selftest = await fetch(base + '/tests/selftest.html');
    assert.equal(selftest.status, 200);

    const app = await fetch(base + '/src/app.js');
    assert.equal(app.status, 200);
    assert.match(app.headers.get('content-type'), /text\/javascript/);
  } finally {
    started.child.kill('SIGTERM');
    await delay(50);
    started.child.kill('SIGKILL');
  }
});
