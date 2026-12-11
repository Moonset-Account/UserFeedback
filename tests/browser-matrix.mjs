import assert from 'node:assert/strict';
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import { spawnSync } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { createRequire } from 'node:module';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const ROOT = path.resolve(__dirname, '..');
const require = createRequire(import.meta.url);

function loadPlaywright() {
  const candidates = [
    'playwright',
    '/usr/local/lib/node_modules/playwright',
    '/opt/homebrew/lib/node_modules/playwright',
    '/usr/local/lib/node_modules/playwright/index.js',
    path.join(ROOT, 'node_modules', 'playwright')
  ];
  let lastError;
  for (const candidate of candidates) {
    try {
      const module = require(candidate);
      if (module?.chromium) return module;
    } catch (error) {
      lastError = error;
    }
  }
  return { loadError: lastError };
}

const playwright = loadPlaywright();
if (!playwright.chromium) {
  // This machine has the Python Playwright CLI/browser cache but no Node
  // Playwright module. Delegate to the equivalent Python matrix before skipping.
  const pythonCandidates = [
    process.env.PYTHON_BIN,
    'python3',
    '/usr/local/opt/python@3.11/bin/python3.11'
  ].filter(Boolean);
  const pythonScript = path.join(ROOT, 'tests', 'browser_matrix.py');

  for (const pythonBinary of pythonCandidates) {
    const result = spawnSync(pythonBinary, [pythonScript], {
      cwd: ROOT,
      stdio: 'inherit',
      encoding: 'utf8',
      timeout: 600000,
      env: process.env
    });
    if (!result.error && result.status !== null) {
      process.exit(result.status);
    }
  }

  console.log(JSON.stringify({
    status: 'skipped',
    reason: 'Neither Node Playwright nor a runnable Python Playwright matrix was available',
    detail: playwright.loadError?.message
  }, null, 2));
  process.exit(0);
}

const { chromium } = playwright;

const MIME_TYPES = new Map([
  ['.html', 'text/html; charset=utf-8'],
  ['.js', 'text/javascript; charset=utf-8'],
  ['.mjs', 'text/javascript; charset=utf-8'],
  ['.json', 'application/json; charset=utf-8'],
  ['.css', 'text/css; charset=utf-8'],
  ['.svg', 'image/svg+xml'],
  ['.ico', 'image/x-icon']
]);

function startStaticServer() {
  const server = http.createServer((request, response) => {
    try {
      const requestUrl = new URL(request.url ?? '/', 'http://127.0.0.1');
      let pathname = decodeURIComponent(requestUrl.pathname);
      if (pathname === '/') pathname = '/index.html';
      const filePath = path.normalize(path.join(ROOT, pathname));
      if (!filePath.startsWith(ROOT + path.sep) && filePath !== ROOT) {
        response.writeHead(403);
        response.end('Forbidden');
        return;
      }
      fs.readFile(filePath, (error, data) => {
        if (error) {
          response.writeHead(404, { 'Content-Type': 'text/plain; charset=utf-8' });
          response.end('Not found');
          return;
        }
        response.writeHead(200, {
          'Content-Type': MIME_TYPES.get(path.extname(filePath).toLowerCase()) ??
            'application/octet-stream',
          'Cache-Control': 'no-store'
        });
        response.end(data);
      });
    } catch (error) {
      response.writeHead(500);
      response.end(String(error));
    }
  });

  return new Promise((resolve, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      const address = server.address();
      resolve({
        url: `http://127.0.0.1:${address.port}`,
        close: () => new Promise((done) => server.close(done))
      });
    });
  });
}

function classifyCss(url) {
  const pathname = new URL(url).pathname;
  if (pathname === '/assets/css/base.css') return { role: 'base' };
  let match = pathname.match(/^\/assets\/css\/themes\/(light|dark)\.css$/);
  if (match) return { role: 'theme', theme: match[1] };
  if (pathname === '/proof/internal/base.internal.css') return { role: 'base' };
  match = pathname.match(/^\/proof\/internal\/themes\/(light|dark)\.internal\.css$/);
  if (match) return { role: 'theme', theme: match[1] };
  return { role: 'other' };
}

function countPublicThemeRequests(urls) {
  const counts = { light: 0, dark: 0, base: 0 };
  for (const url of urls) {
    const pathname = new URL(url).pathname;
    if (pathname === '/assets/css/base.css') counts.base += 1;
    const match = pathname.match(/^\/assets\/css\/themes\/(light|dark)\.css$/);
    if (match) counts[match[1]] += 1;
  }
  return counts;
}

function rgbToHex(color) {
  const match = color.match(/rgba?\(\s*(\d+)[,\s]+(\d+)[,\s]+(\d+)/i);
  if (!match) return color;
  return '#' + [match[1], match[2], match[3]]
    .map((value) => Number(value).toString(16).padStart(2, '0'))
    .join('');
}

const snapshotInPage = () => {
  const decodeCssContent = (value) => {
    if (!value || value === 'none' || value === 'normal') return value || '';
    try {
      const parsed = JSON.parse(value);
      if (typeof parsed === 'string') return parsed;
    } catch {
      // Computed CSS strings are normally JSON-compatible here.
    }
    const quoted = value.match(/^(["'])([\s\S]*)\1$/);
    if (quoted) return quoted[2].replace(/\\(.)/g, '$1');
    return value;
  };

  return Array.from(document.querySelectorAll('.legend-item[data-legend-id]')).map((item) => {
    const id = item.dataset.legendId;
    const textElement = item.querySelector('[data-role="visible-text"]');
    const probe = item.querySelector('[data-role="css-probe"]');
    const textStyle = getComputedStyle(textElement);
    const probeStyle = getComputedStyle(probe, '::before');
    return {
      id,
      text: textElement.textContent,
      color: textStyle.color,
      probeText: decodeCssContent(probeStyle.content),
      probeRawContent: probeStyle.content,
      narrowMediaMatches: window.matchMedia('(max-width: 760px)').matches,
      wideMediaMatches: window.matchMedia('(min-width: 761px)').matches,
      viewportWidth: window.innerWidth
    };
  });
};

const VIEWPORTS = [
  { name: 'wide-1280', width: 1280, height: 800 },
  { name: 'narrow-390', width: 390, height: 844 },
  { name: 'boundary-max-760', width: 760, height: 900 },
  { name: 'boundary-min-761', width: 761, height: 900 }
];
const THEMES = ['light', 'dark'];
const ORDERS = ['base-first', 'theme-first'];

async function waitForReady(page) {
  await page.waitForFunction(
    () => window.__proofState && window.__proofState.ready === true,
    null,
    { timeout: 20000 }
  );
  await page.waitForFunction(
    () => document.querySelectorAll('.legend-item[data-legend-id]').length === 6,
    null,
    { timeout: 5000 }
  );
}

async function runScenario(browser, server, legends, scenario) {
  const { theme, viewport, order } = scenario;
  const narrow = viewport.width <= 760;
  const context = await browser.newContext({
    viewport: { width: viewport.width, height: viewport.height },
    deviceScaleFactor: 1,
    locale: 'zh-CN'
  });

  const pageErrors = [];
  const cssRequests = [];
  const page = await context.newPage();
  page.on('pageerror', (error) => pageErrors.push(error));
  page.on('request', (request) => {
    if (request.resourceType() === 'stylesheet' &&
      /\.css(?:\?|$)/i.test(new URL(request.url()).pathname)) {
      cssRequests.push(request.url());
    }
  });

  await page.route('**/*.css', async (route) => {
    const info = classifyCss(route.request().url());
    let delayMs = 0;
    if (order === 'base-first' && info.role === 'theme') delayMs = 350;
    if (order === 'theme-first' && info.role === 'base') delayMs = 350;
    if (delayMs > 0) await new Promise((resolve) => setTimeout(resolve, delayMs));
    await route.continue();
  });

  try {
    const publicUrl = `${server.url}/index.html?theme=${theme}&order=${order}`;
    await page.goto(publicUrl, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await waitForReady(page);

    const publicSnapshot = await page.evaluate(snapshotInPage);

    const referencePage = await context.newPage();
    const referenceErrors = [];
    referencePage.on('pageerror', (error) => referenceErrors.push(error));
    await referencePage.goto(`${server.url}/review.html?theme=${theme}`, {
      waitUntil: 'domcontentloaded',
      timeout: 30000
    });
    await waitForReady(referencePage);
    const referenceSnapshot = await referencePage.evaluate(snapshotInPage);

    assert.equal(publicSnapshot.length, legends.length, 'public legend count');
    assert.equal(referenceSnapshot.length, legends.length, 'reference legend count');
    assert.equal(pageErrors.length, 0, `public page errors: ${pageErrors.map(String).join('; ')}`);
    assert.equal(referenceErrors.length, 0, `reference page errors: ${referenceErrors.map(String).join('; ')}`);

    for (let index = 0; index < legends.length; index += 1) {
      const legend = legends[index];
      const actual = publicSnapshot[index];
      const expectedReference = referenceSnapshot[index];

      assert.equal(actual.id, legend.id);
      assert.equal(actual.id, expectedReference.id);
      assert.equal(actual.text, legend.text, `visible text for ${legend.id}`);
      assert.equal(actual.probeText, legend.text, `CSS content probe for ${legend.id}`);
      assert.equal(actual.text, expectedReference.text, `public/internal text mismatch for ${legend.id}`);
      assert.equal(
        actual.probeText,
        expectedReference.probeText,
        `public/internal CSS content mismatch for ${legend.id}`
      );
      assert.equal(
        actual.color,
        expectedReference.color,
        `computed color mismatch for ${legend.id} at ${viewport.name}/${order}`
      );

      const expectedHex = legend.colors[theme][narrow ? 'narrow' : 'wide'];
      assert.equal(
        rgbToHex(actual.color).toLowerCase(),
        expectedHex.toLowerCase(),
        `expected ${theme} ${narrow ? 'narrow' : 'wide'} color for ${legend.id} at ${viewport.width}px`
      );
      assert.equal(actual.narrowMediaMatches, narrow, `media state at ${viewport.width}px`);
      assert.equal(actual.wideMediaMatches, !narrow, `wide media state at ${viewport.width}px`);
    }

    const initialCounts = countPublicThemeRequests(cssRequests);
    assert.equal(initialCounts.base, 1, 'exactly one public base CSS response');
    assert.equal(initialCounts[theme], 1, `cold open ${theme} loads its own theme once`);
    const unselected = theme === 'light' ? 'dark' : 'light';
    assert.equal(
      initialCounts[unselected],
      0,
      `cold open ${theme} must not download ${unselected} theme CSS`
    );

    const cssAudit = await page.evaluate(async (selectedTheme) => {
      const urls = [
        'assets/css/base.css',
        `assets/css/themes/${selectedTheme}.css`
      ];
      return Promise.all(urls.map(async (url) => {
        const response = await fetch(url, { cache: 'no-store' });
        const text = await response.text();
        return {
          url,
          status: response.status,
          hasInternalBatch: /INTERNAL[-_ ]?BATCH|内部打样批号|BATCH[-_]?20\d{6}[-_]?\d+/i.test(text),
          hasInternalCommentMarker: text.includes('内部打样')
        };
      }));
    }, theme);
    for (const audit of cssAudit) {
      assert.equal(audit.status, 200, `CSS audit status for ${audit.url}`);
      assert.equal(audit.hasInternalBatch, false, `batch marker in served ${audit.url}`);
      assert.equal(audit.hasInternalCommentMarker, false, `internal comment marker in served ${audit.url}`);
    }

    // Interaction boundary: switching is the only moment the other theme response appears.
    await page.click(`[data-theme-choice="${unselected}"]`);
    await page.waitForFunction(
      (wanted) => window.__proofState && window.__proofState.theme === wanted,
      unselected,
      { timeout: 15000 }
    );
    await page.waitForFunction(
      () => document.documentElement.dataset.proofReady === 'true',
      null,
      { timeout: 5000 }
    );

    const switchedSnapshot = await page.evaluate(snapshotInPage);
    const switchedCounts = countPublicThemeRequests(cssRequests);
    assert.equal(
      switchedCounts[unselected],
      initialCounts[unselected] + 1,
      'switching to the other theme issues exactly one new theme response'
    );
    assert.equal(
      switchedCounts[theme],
      initialCounts[theme],
      'switching must not re-request the previous theme CSS'
    );

    for (let index = 0; index < legends.length; index += 1) {
      const legend = legends[index];
      const actual = switchedSnapshot[index];
      const expectedHex = legend.colors[unselected][narrow ? 'narrow' : 'wide'];
      assert.equal(actual.text, legend.text, `text survives theme switch for ${legend.id}`);
      assert.equal(
        rgbToHex(actual.color).toLowerCase(),
        expectedHex.toLowerCase(),
        `switched ${unselected} color for ${legend.id}`
      );
    }

    await referencePage.close();
  } finally {
    await context.close();
  }
}

async function main() {
  const legends = JSON.parse(fs.readFileSync(path.join(ROOT, 'assets/data/legends.json'), 'utf8'));
  const server = await startStaticServer();
  let browser;
  const failures = [];
  let passed = 0;

  try {
    browser = await chromium.launch({ headless: true });
    const scenarios = [];
    for (const theme of THEMES) {
      for (const viewport of VIEWPORTS) {
        for (const order of ORDERS) {
          scenarios.push({ theme, viewport, order });
        }
      }
    }

    console.log(`Browser matrix: ${scenarios.length} scenarios (2 themes x 4 widths x 2 response orders)`);
    for (const scenario of scenarios) {
      const name = `${scenario.theme}/${scenario.viewport.name}/${scenario.order}`;
      try {
        await runScenario(browser, server, legends, scenario);
        passed += 1;
        console.log(`PASS ${name}`);
      } catch (error) {
        failures.push({ name, error });
        console.error(`FAIL ${name}`);
        console.error(error.stack || error.message);
      }
    }
  } finally {
    if (browser) await browser.close();
    await server.close();
  }

  console.log(JSON.stringify({
    status: failures.length === 0 ? 'passed' : 'failed',
    passed,
    total: passed + failures.length,
    failures: failures.map((failure) => ({ name: failure.name, message: failure.error.message }))
  }, null, 2));

  process.exitCode = failures.length === 0 ? 0 : 1;
}

main().catch((error) => {
  console.error(error);
  process.exit(1);
});
