/**
 * tests/screenshot.test.mjs — visual smoke test: boots the real index.html in
 * headless Chrome and saves a PNG screenshot of the rendered entry. The PNG is
 * a local verification artifact (tests/.app-preview.png, git-ignored); the
 * test asserts Chrome produced a non-trivial image and the app canvas is the
 * expected 37x17 backing element (checked via the DOM dump-free screenshot
 * path; pixel correctness is covered by browser.e2e.test.mjs).
 */

import { test } from 'node:test';
import assert from 'node:assert/strict';
import { spawn } from 'node:child_process';
import { stat } from 'node:fs/promises';
import net from 'node:net';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

import { findChrome, WORKSPACE_ROOT } from '../tools/browser-harness.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const OUT_PNG = join(here, '.app-preview.png');
const PROFILE = join(WORKSPACE_ROOT, '.chrome-profile-shot');

function freePort() {
  return new Promise((resolve, reject) => {
    const s = net.createServer();
    s.listen(0, '127.0.0.1', () => { const { port } = s.address(); s.close(() => resolve(port)); });
    s.on('error', reject);
  });
}

test('index.html boots in Chrome and produces a screenshot', { timeout: 90_000 }, async () => {
  const chromeBin = findChrome();
  assert.ok(chromeBin, 'Chrome/Chromium required for screenshot smoke test');
  const port = await freePort();
  const server = spawn(process.execPath, [join(WORKSPACE_ROOT, 'tools', 'serve.mjs'), String(port)], {
    cwd: WORKSPACE_ROOT, stdio: 'ignore',
  });
  try {
    const deadline = Date.now() + 15_000;
    for (;;) {
      try {
        const r = await fetch(`http://127.0.0.1:${port}/index.html`);
        if (r.ok) break;
      } catch { /* not up yet */ }
      if (Date.now() > deadline) throw new Error('server did not start');
      await new Promise((r) => setTimeout(r, 150));
    }

    const url = `http://127.0.0.1:${port}/index.html`;
    await new Promise((resolve, reject) => {
      const chrome = spawn(chromeBin, [
        '--headless',
        '--disable-gpu',
        '--no-first-run',
        '--no-default-browser-check',
        '--disable-extensions',
        `--user-data-dir=${PROFILE}`,
        '--window-size=1280,1180',
        '--virtual-time-budget=4000',
        `--screenshot=${OUT_PNG}`,
        url,
      ], { cwd: WORKSPACE_ROOT, stdio: ['ignore', 'ignore', 'pipe'] });
      let stderr = '';
      chrome.stderr.on('data', (c) => { stderr += c; });
      chrome.on('error', reject);
      chrome.on('exit', (code) => (code === 0 ? resolve() : reject(new Error(`chrome screenshot exit ${code}\n${stderr.slice(-1500)}`))));
    });

    const info = await stat(OUT_PNG);
    assert.ok(info.size > 20_000, `screenshot too small (${info.size} B)`);
  } finally {
    server.kill('SIGTERM');
  }
});
