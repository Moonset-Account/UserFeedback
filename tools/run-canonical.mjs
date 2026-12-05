// Runs the exact task-specified command form: node --test tests/*.test.mjs
// using Node 24.15.0 (shell glob expansion performed here).
import { execFileSync } from 'node:child_process';
import { readdirSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const node24Dir = join(process.env.HOME, '.nvm/versions/node/v24.15.0/bin');
const globbed = readdirSync(join(root, 'tests'))
  .filter((f) => f.endsWith('.test.mjs'))
  .map((f) => join(root, 'tests', f));

try {
  execFileSync(join(node24Dir, 'node'), ['--test', ...globbed], {
    cwd: root,
    stdio: 'inherit',
    env: { ...process.env, PATH: `${node24Dir}:${process.env.PATH}` },
  });
} catch (e) {
  process.exitCode = typeof e.status === 'number' ? e.status : 1;
}
