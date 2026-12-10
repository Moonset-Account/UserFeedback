import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';
import { createDom, idsFromHtml, installGlobals } from './dom-stub.js';

// Runs the real tests/selftest.html script (the one a browser executes) against
// the DOM stub, resolving the page-relative `../src/...` imports against disk.
// This makes the browser page's "8/8 passed" claim checkable offline, while the
// browser run still verifies the real TextEncoder path.

const AsyncFunction = Object.getPrototypeOf(async () => {}).constructor;

test('tests/selftest.html reports 8/8 passed when executed', async () => {
  const html = await readFile(new URL('./selftest.html', import.meta.url), 'utf8');
  const scriptMatch = /<script type="module">([\s\S]*?)<\/script>/.exec(html);
  assert.ok(scriptMatch, 'selftest.html should contain a module script');

  // Rewrite static imports as awaits against absolute file URLs.
  const script = scriptMatch[1]
    .replace(/import\s+\{([^}]+)\}\s+from\s+'(\.\.\/src\/[^']+)';/g, (_, names, rel) => {
      const href = new URL(rel, import.meta.url).href;
      const cleaned = names.replace(/\s+as\s+/, ': ');
      return `const { ${cleaned} } = await import('${href}');`;
    });
  assert.ok(!/^\s*import\s/m.test(script), 'all imports should have been rewritten');

  const dom = createDom(idsFromHtml(html));
  installGlobals(dom);

  await new AsyncFunction(script)();

  const selftest = globalThis.window.__selftest;
  assert.ok(selftest, 'selftest did not publish results');
  assert.equal(selftest.total, 8, `expected 8 checks, got ${selftest.total}`);
  const failed = selftest.results.filter((r) => !r.ok);
  assert.equal(failed.length, 0, `failing checks: ${JSON.stringify(failed, null, 2)}`);
  assert.equal(selftest.passed, 8);
  assert.equal(dom.getElementById('summary').textContent, '8/8 passed');

  // The stub only exposes ids declared in the page, so a missing id means a typo.
  assert.deepEqual(dom.missingIds(), [], `unknown ids: ${dom.missingIds().join(', ')}`);

  const list = dom.getElementById('results');
  assert.equal(list.children.length, 8);
  for (const child of list.children) assert.match(child.textContent, /^PASS · /);
});
