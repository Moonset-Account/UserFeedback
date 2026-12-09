// Local environment probe: verifies the zero-dependency browser-test path.
// Prints Node capabilities and tries to launch the installed Chrome headless
// with --version (no network, no profile access beyond a temp dir).
import { spawnSync } from 'node:child_process';
import { existsSync, mkdtempSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

console.log('node', process.version);
console.log('global WebSocket:', typeof WebSocket);
console.log('global fetch:', typeof fetch);

const candidates = [
  process.env.CHROME_BIN,
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/chromium',
  '/usr/bin/google-chrome',
].filter(Boolean);

const chrome = candidates.find((p) => existsSync(p));
console.log('chrome path:', chrome ?? 'NOT FOUND');

if (chrome) {
  const ver = spawnSync(chrome, ['--version'], { encoding: 'utf8', timeout: 15000 });
  console.log('chrome --version status:', ver.status);
  console.log('chrome --version stdout:', ver.stdout.trim());
  if (ver.stderr) console.log('chrome --version stderr:', ver.stderr.trim().slice(0, 300));

  const profileDir = mkdtempSync(join(tmpdir(), 'pf-chrome-probe-'));
  const dump = spawnSync(
    chrome,
    [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--no-default-browser-check',
      `--user-data-dir=${profileDir}`,
      '--dump-dom',
      'about:blank',
    ],
    { encoding: 'utf8', timeout: 30000 },
  );
  console.log('dump-dom status:', dump.status);
  console.log('dump-dom stdout head:', JSON.stringify(dump.stdout.slice(0, 120)));
  if (dump.stderr) console.log('dump-dom stderr head:', dump.stderr.trim().slice(0, 300));
}
