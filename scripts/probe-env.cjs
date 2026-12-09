// Environment probe: what automation libraries / browsers are reachable?
const { execFileSync } = require('node:child_process');
const fs = require('node:fs');
const path = require('node:path');

for (const m of ['playwright', 'playwright-core', 'puppeteer', 'puppeteer-core']) {
  try {
    console.log(m, '=>', require.resolve(m));
  } catch {
    console.log(m, '=> NOT FOUND');
  }
}

const chromeCandidates = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
];
for (const c of chromeCandidates) {
  if (fs.existsSync(c)) {
    try {
      const v = execFileSync(c, ['--version'], { encoding: 'utf8' }).trim();
      console.log('BROWSER', c, '=>', v);
    } catch (e) {
      console.log('BROWSER', c, 'exists but version failed:', e.message.split('\n')[0]);
    }
  } else {
    console.log('BROWSER', c, '=> absent');
  }
}

// Check common global node module roots by direct fs access.
const roots = [
  '/usr/local/lib/node_modules',
  '/opt/homebrew/lib/node_modules',
  path.join(process.env.HOME || '', '.npm-global/lib/node_modules'),
  path.join(process.env.HOME || '', '.nvm/versions/node'),
];
for (const r of roots) {
  try {
    const entries = fs.readdirSync(r);
    console.log('NODE_ROOT', r, '=>', entries.slice(0, 40).join(', '));
  } catch {
    console.log('NODE_ROOT', r, '=> absent');
  }
}
console.log('node', process.version, 'WebSocket global:', typeof globalThis.WebSocket);
