// Environment probe: find a real browser and any automation libraries.
// Zero dependencies; safe to run with `node tools/check-env.js`.
const fs = require('node:fs');
const { execFileSync } = require('node:child_process');

console.log('node', process.version, 'platform', process.platform);
console.log('global WebSocket:', typeof WebSocket);

for (const m of ['playwright', 'playwright-core', 'puppeteer', 'puppeteer-core', 'ws']) {
  try {
    console.log('module', m, '->', require.resolve(m));
  } catch {
    console.log('module', m, '-> MISSING');
  }
}

const candidates = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
];
for (const c of candidates.filter(Boolean)) {
  console.log('browser', c, fs.existsSync(c) ? 'EXISTS' : 'absent');
}

try {
  const root = execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim();
  console.log('npm global root:', root);
  if (fs.existsSync(root)) {
    console.log('global packages:', fs.readdirSync(root).join(', ') || '(empty)');
  }
} catch (err) {
  console.log('npm global probe failed:', err.message.split('\n')[0]);
}

try {
  const out = execFileSync(
    '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
    ['--version'],
    { encoding: 'utf8' }
  ).trim();
  console.log('chrome version:', out);
} catch (err) {
  console.log('chrome version probe failed:', err.message.split('\n')[0]);
}
