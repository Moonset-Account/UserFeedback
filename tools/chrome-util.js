/*!
 * tools/chrome-util.js —— 定位本机 Chrome/Chromium 并以 headless --dump-dom 方式运行页面。
 * 仅用于本地合成样例的真实浏览器堆栈捕获与浏览器自测；不访问任何外部站点。
 */
const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  process.env.CHROME_PATH,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Google Chrome Canary.app/Contents/MacOS/Google Chrome Canary',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge',
  '/usr/bin/google-chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/chromium',
  '/usr/bin/chromium-browser'
].filter(Boolean);

function findChrome() {
  for (const p of CHROME_CANDIDATES) {
    try {
      if (p.includes('/') && fs.existsSync(p)) return p;
    } catch (_) { /* ignore */ }
  }
  // PATH 上的常见命令（不依赖 shell）
  for (const name of ['google-chrome', 'chromium', 'chromium-browser', 'chrome']) {
    const resolved = which(name);
    if (resolved) return resolved;
  }
  return null;
}

function which(cmd) {
  const exts = process.platform === 'win32' ? ['.exe', '.cmd', '.bat'] : [''];
  const dirs = (process.env.PATH || '').split(path.delimiter);
  for (const d of dirs) {
    for (const ext of exts) {
      const candidate = path.join(d, cmd + ext);
      try { if (fs.existsSync(candidate)) return candidate; } catch (_) { /* ignore */ }
    }
  }
  return null;
}

/**
 * 运行 Chrome headless 并返回 dump-dom 的 stdout。
 * @param url 仅允许 http://127.0.0.1/localhost
 */
function dumpDom(url, options) {
  options = options || {};
  const chrome = options.chrome || findChrome();
  if (!chrome) return Promise.reject(new Error('未找到 Chrome/Chromium（可设置 CHROME_BIN）'));
  if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?\//.test(url)) {
    return Promise.reject(new Error('拒绝访问非 localhost URL: ' + url));
  }
  const userDataDir = fs.mkdtempSync(path.join(os.tmpdir(), 'loclab-chrome-'));
  const args = [
    '--headless=new',
    '--disable-gpu',
    '--no-first-run',
    '--no-default-browser-check',
    '--disable-extensions',
    '--disable-background-networking',
    '--disable-sync',
    '--disable-component-update',
    '--disable-default-apps',
    '--disable-popup-blocking',
    '--user-data-dir=' + userDataDir,
    '--virtual-time-budget=' + (options.virtualTimeBudget || 6000),
    '--dump-dom',
    url
  ];
  return new Promise((resolve, reject) => {
    const child = spawn(chrome, args, { stdio: ['ignore', 'pipe', 'pipe'] });
    let stdout = '';
    let stderr = '';
    const timer = setTimeout(() => {
      try { child.kill('SIGKILL'); } catch (_) { /* ignore */ }
      reject(new Error('Chrome 运行超时: ' + url));
    }, options.timeout || 30000);
    child.stdout.on('data', (d) => { stdout += d.toString('utf8'); });
    child.stderr.on('data', (d) => { stderr += d.toString('utf8'); });
    child.on('error', (e) => { clearTimeout(timer); reject(e); });
    child.on('close', (code) => {
      clearTimeout(timer);
      try { fs.rmSync(userDataDir, { recursive: true, force: true }); } catch (_) { /* ignore */ }
      if (code !== 0 && !stdout.includes('capture-json') && !stdout.includes('selftest-json')) {
        reject(new Error('Chrome 退出码 ' + code + '\nstderr 尾部:\n' + stderr.slice(-2000)));
        return;
      }
      resolve({ stdout: stdout, stderr: stderr, code: code });
    });
  });
}

function extractJsonScript(dom, id) {
  const re = new RegExp('<script[^>]*id="' + id + '"[^>]*>([\\s\\S]*?)</script>');
  const m = dom.match(re);
  if (!m) return null;
  return JSON.parse(m[1]);
}

module.exports = { findChrome, dumpDom, extractJsonScript, CHROME_CANDIDATES };
