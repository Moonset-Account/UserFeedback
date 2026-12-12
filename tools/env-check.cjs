// Local environment probe: detect an available real-browser automation stack.
// Nothing is downloaded or installed; this only reads local paths.
const fs = require('fs');
const path = require('path');
const { execFileSync } = require('child_process');

function tryResolve(name) {
  try {
    return require.resolve(name, { paths: [process.cwd(), '/usr/local/lib/node_modules', '/opt/homebrew/lib/node_modules', path.join(process.env.HOME || '', '.npm-global/lib/node_modules')] });
  } catch {
    return null;
  }
}

for (const m of ['playwright', 'playwright-core', 'puppeteer', 'puppeteer-core']) {
  console.log('module', m, '->', tryResolve(m) || 'MISSING');
}

try {
  const root = execFileSync('npm', ['root', '-g'], { encoding: 'utf8' }).trim();
  console.log('npm global root:', root);
  if (fs.existsSync(root)) console.log('global packages:', fs.readdirSync(root).join(', '));
} catch (e) {
  console.log('npm global root probe failed:', e.message.split('\n')[0]);
}

const pwCache = path.join(process.env.HOME || '', 'Library/Caches/ms-playwright');
try {
  console.log('playwright cache:', fs.existsSync(pwCache) ? fs.readdirSync(pwCache).join(', ') : 'ABSENT');
} catch (e) {
  console.log('playwright cache probe failed:', e.code || e.message);
}

const candidates = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
  path.join(process.env.HOME || '', 'Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
];
for (const c of candidates) {
  console.log('browser', c, '->', fs.existsSync(c) ? 'FOUND' : '-');
}

console.log('global WebSocket:', typeof WebSocket, '| fetch:', typeof fetch);
console.log('NODE_PATH:', process.env.NODE_PATH || '(unset)');
