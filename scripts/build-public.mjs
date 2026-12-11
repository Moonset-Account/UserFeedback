#!/usr/bin/env node
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { dirname, join, resolve } from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

export const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..');

export const CSS_ENTRIES = [
  {
    from: 'proof/internal/base.internal.css',
    to: 'assets/css/base.css',
    label: 'public base'
  },
  {
    from: 'proof/internal/themes/light.internal.css',
    to: 'assets/css/themes/light.css',
    label: 'public light theme'
  },
  {
    from: 'proof/internal/themes/dark.internal.css',
    to: 'assets/css/themes/dark.css',
    label: 'public dark theme'
  }
];

/**
 * Internal batch markers must never survive into a public CSS body.
 * The pattern is intentionally checked after comment removal as a second gate.
 */
export const INTERNAL_BATCH_PATTERN =
  /INTERNAL[-_ ]?BATCH|内部打样批号|BATCH[-_]?20\d{6}[-_]?\d+/i;

/**
 * Remove CSS block comments while treating quoted strings as opaque.
 *
 * A naive /\/\*.*?\*\//g transform is unsafe here because a legal legend can
 * contain the exact characters `/*合法* /` inside a CSS string. The state
 * machine only enters comment state outside quotes and honors CSS backslash
 * escapes inside strings.
 */
export function stripCssComments(input) {
  if (typeof input !== 'string') {
    throw new TypeError('CSS input must be a string');
  }

  let output = '';
  let state = 'normal'; // normal | comment | string
  let quote = '';

  for (let i = 0; i < input.length; i += 1) {
    const char = input[i];
    const next = input[i + 1];

    if (state === 'comment') {
      if (char === '*' && next === '/') {
        state = 'normal';
        i += 1;
        // Preserve a token separator where a comment replaced whitespace.
        output += ' ';
      }
      continue;
    }

    if (state === 'string') {
      output += char;
      if (char === '\\') {
        // Copy the escaped character verbatim so `\"` and `\\` stay valid.
        output += next ?? '';
        i += 1;
        continue;
      }
      if (char === quote) {
        state = 'normal';
        quote = '';
      }
      continue;
    }

    if (char === '"' || char === "'") {
      state = 'string';
      quote = char;
      output += char;
      continue;
    }

    if (char === '/' && next === '*') {
      state = 'comment';
      i += 1;
      continue;
    }

    output += char;
  }

  if (state === 'comment') {
    throw new Error('Unterminated CSS block comment');
  }
  if (state === 'string') {
    throw new Error('Unterminated CSS string literal');
  }

  // Do not globally collapse whitespace: runs of spaces inside a quoted legal
  // legend are part of the exact text and must survive publishing.
  return output;
}

/** Extract decoded CSS string literals, for example the legal sample a slash-star fragment. */
export function extractCssStringLiterals(css) {
  const literals = [];
  let quote = null;
  let raw = '';

  for (let i = 0; i < css.length; i += 1) {
    const char = css[i];

    if (quote) {
      if (char === '\\') {
        raw += char + (css[i + 1] ?? '');
        i += 1;
        continue;
      }
      if (char === quote) {
        literals.push(raw.replace(/\\(.)/gs, '$1'));
        quote = null;
        raw = '';
        continue;
      }
      raw += char;
      continue;
    }

    if (char === '"' || char === "'") {
      quote = char;
      raw = '';
    }
  }

  return literals;
}

/**
 * Whitespace compression used by regression checks. It is string-aware so
 * punctuation inside legal legend text is not treated as CSS syntax.
 */
export function compressCssText(css) {
  const commentFree = stripCssComments(css);
  let output = '';
  let quote = null;

  for (let i = 0; i < commentFree.length; i += 1) {
    const char = commentFree[i];

    if (quote) {
      output += char;
      if (char === '\\') {
        output += commentFree[i + 1] ?? '';
        i += 1;
        continue;
      }
      if (char === quote) quote = null;
      continue;
    }

    if (char === '"' || char === "'") {
      quote = char;
      output += char;
      continue;
    }

    if (/\s/.test(char)) {
      if (!output.endsWith(' ')) output += ' ';
      continue;
    }

    output += char;
  }

  return output.trim();
}

export function hasCssCommentToken(css) {
  // After transformation there should be no comment state. This lightweight
  // scan is only a build gate; stripCssComments itself is the implementation.
  let quote = null;
  for (let i = 0; i < css.length; i += 1) {
    const char = css[i];
    if (quote) {
      if (char === '\\') i += 1;
      else if (char === quote) quote = null;
      continue;
    }
    if (char === '"' || char === "'") quote = char;
    else if (char === '/' && css[i + 1] === '*') return true;
  }
  return false;
}

export function buildPublicCss({ root = ROOT } = {}) {
  const legendsPath = join(root, 'assets', 'data', 'legends.json');
  const legends = JSON.parse(readFileSync(legendsPath, 'utf8'));
  const legendTexts = new Set(legends.map((legend) => legend.text));

  const outputs = [];

  for (const entry of CSS_ENTRIES) {
    const sourcePath = join(root, entry.from);
    const targetPath = join(root, entry.to);
    const source = readFileSync(sourcePath, 'utf8');
    const publicCss = stripCssComments(source);

    if (INTERNAL_BATCH_PATTERN.test(publicCss)) {
      throw new Error(
        `Public CSS still contains an internal batch marker: ${entry.to}`
      );
    }
    if (hasCssCommentToken(publicCss)) {
      throw new Error(`Public CSS still contains a CSS comment: ${entry.to}`);
    }

    mkdirSync(dirname(targetPath), { recursive: true });
    writeFileSync(targetPath, publicCss.endsWith('\n') ? publicCss : `${publicCss}\n`, 'utf8');
    outputs.push({ ...entry, bytes: Buffer.byteLength(publicCss, 'utf8') });
  }

  const publicBase = readFileSync(join(root, 'assets', 'css', 'base.css'), 'utf8');
  const cssStrings = new Set(extractCssStringLiterals(publicBase));
  for (const text of legendTexts) {
    if (!cssStrings.has(text)) {
      throw new Error(
        `Legend text is not preserved as a CSS string literal in public base.css: ${JSON.stringify(text)}`
      );
    }
  }

  for (const themeEntry of CSS_ENTRIES.slice(1)) {
    const themeName = themeEntry.to.includes('/light.') ? 'light' : 'dark';
    const themeCss = readFileSync(join(root, themeEntry.to), 'utf8');
    for (const legend of legends) {
      const selectorFragment = `[data-legend-id="${legend.id}"]`;
      if (!themeCss.includes(selectorFragment)) {
        throw new Error(
          `${themeEntry.to} is missing legend selector ${legend.id}`
        );
      }
      for (const mode of ['wide', 'narrow']) {
        const expectedColor = legend.colors[themeName][mode];
        if (!themeCss.includes(expectedColor)) {
          throw new Error(
            `${themeEntry.to} is missing ${mode} color ${expectedColor} for ${legend.id}`
          );
        }
      }
    }
    if (!themeCss.includes('@media (max-width: 760px)')) {
      throw new Error(`${themeEntry.to} is missing narrow conditional rule`);
    }
    if (!themeCss.includes('@media (min-width: 761px)')) {
      throw new Error(`${themeEntry.to} is missing wide conditional rule`);
    }
  }

  return { legends, outputs };
}

function isMainModule() {
  return Boolean(process.argv[1]) &&
    import.meta.url === pathToFileURL(resolve(process.argv[1])).href;
}

if (isMainModule()) {
  try {
    const { legends, outputs } = buildPublicCss();
    console.log(`Built ${outputs.length} public CSS files for ${legends.length} legends.`);
    for (const output of outputs) {
      console.log(`  ${output.from} -> ${output.to} (${output.bytes} bytes)`);
    }
    console.log('Gate passed: zero internal batch markers and zero CSS comments in public CSS.');
    console.log('Gate passed: all legal legend strings survived CSS string-aware comment stripping.');
  } catch (error) {
    console.error(`Build failed: ${error.message}`);
    process.exitCode = 1;
  }
}
