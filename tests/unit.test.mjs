import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { dirname } from 'node:path';
import {
  buildPublicCss,
  compressCssText,
  extractCssStringLiterals,
  hasCssCommentToken,
  stripCssComments
} from '../scripts/build-public.mjs';

const here = dirname(fileURLToPath(import.meta.url));
const root = join(here, '..');
const legends = JSON.parse(readFileSync(join(root, 'assets/data/legends.json'), 'utf8'));

test('synthetic sample fixture is exact and has distinct wide/narrow colors', () => {
  const sample = legends.find((legend) => legend.id === 'sample-a-slash-star-b');
  assert.ok(sample, 'sample legend exists');
  assert.equal(sample.text, 'a/*合法*/b');
  for (const theme of ['light', 'dark']) {
    assert.notEqual(
      sample.colors[theme].wide.toLowerCase(),
      sample.colors[theme].narrow.toLowerCase(),
      `${theme} wide and narrow colors must differ`
    );
  }
});

test('all legend fixtures contain the required punctuation boundary coverage', () => {
  const texts = legends.map((legend) => legend.text);
  assert.ok(texts.some((text) => text.includes('/*') && text.includes('*/')));
  assert.ok(texts.some((text) => text.includes('/') && text.includes('*')));
  assert.ok(texts.some((text) => text.includes('"')));
  assert.ok(texts.some((text) => text.includes("'")));
  assert.equal(new Set(legends.map((legend) => legend.id)).size, legends.length);
});

test('string-aware comment stripping preserves the public sample inside CSS strings', () => {
  const source = [
    '/* INTERNAL-BATCH-TEST-001: base comment */',
    '.legend::before {',
    '  content: "a/*合法*/b";',
    '  color: #1d4ed8; /* conditional proof note BATCH-TEST */',
    '}'
  ].join('\n');

  const output = stripCssComments(source);

  assert.ok(output.includes('content: "a/*合法*/b"'), output);
  assert.ok(!/INTERNAL-BATCH-TEST|BATCH-TEST/.test(output));
  assert.equal(hasCssCommentToken(output), false);
  assert.deepEqual(extractCssStringLiterals(output), ['a/*合法*/b']);
});

test('a naive comment regex corrupts the legal legend, while the safe transformer does not', () => {
  const source = '.x::before { content: "a/*合法*/b"; } /* INTERNAL-BATCH-NAIVE */';
  const naive = source.replace(/\/\*[\s\S]*?\*\//g, '');

  // This documents the exact failure mode from the task: compressed/text-only
  // comparison can look plausible after the legal comment-shaped fragment is eaten.
  assert.ok(naive.includes('content: "ab"'), 'naive stripping should demonstrate corruption');

  const safe = stripCssComments(source);
  assert.ok(safe.includes('"a/*合法*/b"'));
  assert.ok(!safe.includes('INTERNAL-BATCH-NAIVE'));
  assert.equal(extractCssStringLiterals(safe)[0], 'a/*合法*/b');

  const compressed = compressCssText(source);
  assert.ok(compressed.includes('"a/*合法*/b"'));
  assert.ok(!compressed.includes('content:"ab"'));
});

test('escaped quotes and comment-shaped text inside strings are boundary-safe', () => {
  const source = String.raw`.probe::before { content: "q\"/* not a comment */\""; } /* BATCH-ESCAPED */`;
  const output = stripCssComments(source);

  assert.ok(output.includes(String.raw`content: "q\"/* not a comment */\""`), output);
  assert.equal(hasCssCommentToken(output), false);
  assert.deepEqual(extractCssStringLiterals(output), [
    'q"/* not a comment */"'
  ]);

  const singleQuoted = ".probe { content: 'A / B * C \\'x\\' /* keep */'; }";
  const singleOutput = stripCssComments(singleQuoted);
  assert.ok(singleOutput.includes('/* keep */'));
  assert.equal(extractCssStringLiterals(singleOutput)[0], "A / B * C 'x' /* keep */");
});

test('unterminated comments and strings fail loudly instead of silently publishing', () => {
  assert.throws(() => stripCssComments('/* missing end'), /Unterminated CSS block comment/);
  assert.throws(() => stripCssComments('content: "missing end;'), /Unterminated CSS string/);
});

test('build writes comment-free public CSS and passes batch/legend/conditional gates', () => {
  const result = buildPublicCss({ root });

  assert.equal(result.outputs.length, 3);
  const publicFiles = [
    'assets/css/base.css',
    'assets/css/themes/light.css',
    'assets/css/themes/dark.css'
  ];

  for (const relativePath of publicFiles) {
    const absolutePath = join(root, relativePath);
    assert.ok(existsSync(absolutePath), `${relativePath} exists`);
    const css = readFileSync(absolutePath, 'utf8');
    assert.ok(!/INTERNAL[-_ ]?BATCH|内部打样批号|BATCH[-_]?20\d{6}[-_]?\d+/i.test(css),
      `${relativePath} has zero internal batch markers`);
    assert.equal(hasCssCommentToken(css), false, `${relativePath} has no CSS comments`);
  }

  const baseCss = readFileSync(join(root, 'assets/css/base.css'), 'utf8');
  const cssStrings = extractCssStringLiterals(baseCss);
  for (const legend of legends) {
    assert.ok(cssStrings.includes(legend.text),
      `public base CSS preserves legend ${legend.id}: ${JSON.stringify(legend.text)}`);
  }

  const lightCss = readFileSync(join(root, 'assets/css/themes/light.css'), 'utf8');
  const darkCss = readFileSync(join(root, 'assets/css/themes/dark.css'), 'utf8');

  for (const [themeName, css] of [['light', lightCss], ['dark', darkCss]]) {
    assert.ok(css.includes('@media (max-width: 760px)'), `${themeName} narrow block`);
    assert.ok(css.includes('@media (min-width: 761px)'), `${themeName} wide block`);
    for (const legend of legends) {
      assert.ok(css.includes(`[data-legend-id="${legend.id}"]`));
      assert.ok(css.includes(legend.colors[themeName].wide));
      assert.ok(css.includes(legend.colors[themeName].narrow));
    }
  }
});

test('browser entry loads only shared base CSS in HTML and resolves separate theme addresses in JS', () => {
  const indexHtml = readFileSync(join(root, 'index.html'), 'utf8');
  const reviewHtml = readFileSync(join(root, 'review.html'), 'utf8');
  const appJs = readFileSync(join(root, 'assets/js/proof-app.js'), 'utf8');

  assert.ok(indexHtml.includes('href="assets/css/base.css"'));
  assert.ok(!indexHtml.includes('assets/css/themes/light.css'));
  assert.ok(!indexHtml.includes('assets/css/themes/dark.css'));
  assert.ok(indexHtml.includes('data-theme-choice="light"'));
  assert.ok(indexHtml.includes('data-theme-choice="dark"'));

  assert.ok(reviewHtml.includes('href="proof/internal/base.internal.css"'));
  assert.ok(!reviewHtml.includes('proof/internal/themes/light.internal.css"'));
  assert.ok(!reviewHtml.includes('proof/internal/themes/dark.internal.css"'));

  assert.ok(appJs.includes("light: 'assets/css/themes/light.css'"));
  assert.ok(appJs.includes("dark: 'assets/css/themes/dark.css'"));
  assert.ok(appJs.includes("light: 'proof/internal/themes/light.internal.css'"));
  assert.ok(appJs.includes("dark: 'proof/internal/themes/dark.internal.css'"));
});

test('public runtime is local-only, synthetic, and within a small CSS payload budget', () => {
  const runtimeFiles = [
    'index.html',
    'review.html',
    'assets/js/proof-app.js',
    'assets/data/legends.json',
    'assets/css/base.css',
    'assets/css/themes/light.css',
    'assets/css/themes/dark.css'
  ];

  for (const relativePath of runtimeFiles) {
    const content = readFileSync(join(root, relativePath), 'utf8');
    assert.ok(!/https?:\/\//i.test(content), `${relativePath} must not reference remote HTTP(S) targets`);
    if (relativePath.endsWith('.css')) {
      assert.ok(Buffer.byteLength(content, 'utf8') < 100_000,
        `${relativePath} should remain a small local stylesheet payload`);
    }
  }

  const legends = JSON.parse(readFileSync(join(root, 'assets/data/legends.json'), 'utf8'));
  assert.ok(legends.every((legend) => typeof legend.text === 'string' && legend.text.length <= 120));
});
