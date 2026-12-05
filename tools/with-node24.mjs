// Generic local wrapper: executes an arbitrary script with the locally
// installed Node 24.15.0. Usage: node tools/with-node24.mjs <script> [args...]
// Offline only; no packages are installed or fetched.
import { execFileSync } from 'node:child_process';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const node24Dir = join(process.env.HOME, '.nvm/versions/node/v24.15.0/bin');
const [script, ...rest] = process.argv.slice(2);
if (!script) {
  process.stderr.write('usage: node tools/with-node24.mjs <script> [args...]\n');
  process.exit(2);
}
try {
  execFileSync(join(node24Dir, 'node'), [script, ...rest], {
    cwd: root,
    stdio: 'inherit',
    env: { ...process.env, PATH: `${node24Dir}:${process.env.PATH}` },
  });
} catch (e) {
  process.exitCode = typeof e.status === 'number' ? e.status : 1;
}
