// Environment probe: discover local browsers / automation libs without network.
const fs = require('fs');
const cp = require('child_process');
const path = require('path');

function tryCmd(cmd, args) {
  try {
    return cp.execFileSync(cmd, args, { encoding: 'utf8', timeout: 8000, stdio: ['ignore', 'pipe', 'ignore'] }).trim();
  } catch (e) {
    return null;
  }
}

console.log('node', process.version, 'WebSocket=', typeof WebSocket);
console.log('npm prefix', tryCmd('npm', ['prefix', '-g']));
const globalRoot = tryCmd('npm', ['root', '-g']);
if (globalRoot && fs.existsSync(globalRoot)) {
  console.log('global modules:', fs.readdirSync(globalRoot).join(', '));
}
const home = process.env.HOME;
const pwCache = path.join(home, 'Library/Caches/ms-playwright');
console.log('playwright cache exists:', fs.existsSync(pwCache));
if (fs.existsSync(pwCache)) console.log('pw browsers:', fs.readdirSync(pwCache).join(', '));
const chromePaths = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
];
for (const p of chromePaths) console.log('browser', p, fs.existsSync(p), fs.existsSync(p) ? tryCmd(p, ['--version']) : '');
for (const mod of ['playwright', 'playwright-core', 'puppeteer', 'puppeteer-core']) {
  try { console.log('require', mod, '->', require.resolve(mod)); } catch { console.log('require', mod, '-> missing'); }
}
