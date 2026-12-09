// scripts/audit-source.mjs
// ---------------------------------------------------------------------------
// Static source audit for the delivered product surface.
//
// Checks (all zero-dependency, local only):
//   1. index.html exists and declares EXACTLY two <template> opening tags
//      (#tpl-jia, #tpl-yi) with matching closing tags.
//   2. The runtime product files (index.html + assets/*) contain no literal
//      restricted probe phrase (probes are decoded from code points in
//      assets/safety.js, which is the scanner definition and is exempt).
//   3. The card runtime never builds markup by inserting a <template> literal
//      (templates are only cloned from the two declared nodes).
//   4. The browser test page itself declares no <template> tags.
//
// Exit code 0 = audit passed; 1 = violations.
// ---------------------------------------------------------------------------

import { readFile } from 'node:fs/promises';
import { existsSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { RESTRICTED_MARKERS } from '../assets/safety.js';

const here = path.dirname(fileURLToPath(import.meta.url));
export const WORKSPACE_ROOT = path.resolve(here, '..');

const PRODUCT_FILES = [
  'index.html',
  'assets/cards-data.js',
  'assets/card-page.js',
  'assets/styles.css',
];

const SCANNER_DEFINITION = 'assets/safety.js';

const ALL_TEXT_SCAN_GLOBS_LIKE = [
  'index.html',
  'assets/cards-data.js',
  'assets/card-page.js',
  'assets/safety.js',
  'assets/styles.css',
  'tests/verify.html',
  'tests/verify.js',
  'tests/node/cards-data.test.mjs',
  'tests/node/source-audit.test.mjs',
  'scripts/audit-source.mjs',
  'scripts/serve.mjs',
  'scripts/run-browser-tests.mjs',
];

async function read(relativePath) {
  const absolute = path.join(WORKSPACE_ROOT, relativePath);
  return readFile(absolute, 'utf8');
}

function countMatches(text, regex) {
  const matches = text.match(regex);
  return matches ? matches.length : 0;
}

export async function runSourceAudit(root = WORKSPACE_ROOT) {
  const violations = [];
  const observations = [];
  const readAt = async (relativePath) => {
    const absolute = path.join(root, relativePath);
    if (!existsSync(absolute)) {
      violations.push({ check: 'file-exists', file: relativePath, detail: 'missing' });
      return null;
    }
    return readFile(absolute, 'utf8');
  };

  const indexHtml = await readAt('index.html');
  if (indexHtml !== null) {
    // Count actual markup tags, not mentions inside HTML comments.
    const markupOnly = indexHtml.replace(/<!--[\s\S]*?-->/g, '');
    const openCount = countMatches(markupOnly, /<template\b[^>]*>/gi);
    const closeCount = countMatches(markupOnly, /<\/template>/gi);
    // Raw occurrences are reported too, so comment text cannot hide a drift.
    const rawOpenMentions = countMatches(indexHtml, /<template\b/gi);
    observations.push({ check: 'template-open-tags', value: openCount });
    observations.push({ check: 'template-close-tags', value: closeCount });
    observations.push({ check: 'template-raw-mentions', value: rawOpenMentions });
    if (openCount !== 2) {
      violations.push({ check: 'template-count', file: 'index.html', detail: `expected 2 opening <template> tags, found ${openCount}` });
    }
    if (closeCount !== 2) {
      violations.push({ check: 'template-close-count', file: 'index.html', detail: `expected 2 closing tags, found ${closeCount}` });
    }
    for (const id of ['tpl-jia', 'tpl-yi']) {
      if (!indexHtml.includes(`id="${id}"`)) {
        violations.push({ check: 'template-id', file: 'index.html', detail: `missing id="${id}"` });
      }
    }
    // The two templates must be direct body children ("top-level reusable样板").
    const bodyTemplateSection = indexHtml.slice(indexHtml.indexOf('<body'));
    const topLevelPattern = /<body[^>]*>[\s\S]*?<template id="tpl-jia"[\s\S]*?<\/template>\s*<template id="tpl-yi"/;
    if (!topLevelPattern.test(bodyTemplateSection)) {
      violations.push({
        check: 'top-level-templates',
        file: 'index.html',
        detail: 'the two templates are not declared consecutively as body-level roots',
      });
    }
  }

  // Literal restricted-phrase scan over every source file that ships or tests
  // the product (the scanner encodes its probes, so even its own bytes must
  // not contain the decoded phrases).
  for (const relativePath of ALL_TEXT_SCAN_GLOBS_LIKE) {
    const text = await readAt(relativePath);
    if (text === null) continue;
    for (const marker of RESTRICTED_MARKERS) {
      if (text.includes(marker)) {
        violations.push({
          check: 'literal-restricted-marker',
          file: relativePath,
          detail: `source bytes contain a decoded probe phrase (length ${marker.length})`,
        });
      }
    }
  }

  // The runtime card module must clone templates, never parse a <template>
  // literal into the document.
  const cardPage = await readAt('assets/card-page.js');
  if (cardPage !== null) {
    if (/['"`]<template/i.test(cardPage) || /<template\s/i.test(cardPage)) {
      violations.push({
        check: 'no-template-literal-in-runtime',
        file: 'assets/card-page.js',
        detail: 'runtime source contains a <template> literal; templates must only be cloned',
      });
    }
    if (!cardPage.includes('template.content.cloneNode(true)')) {
      violations.push({
        check: 'clone-template',
        file: 'assets/card-page.js',
        detail: 'expected template.content.cloneNode(true) instantiation path',
      });
    }
  }

  // The browser test runner page must not add its own templates.
  const verifyHtml = await readAt('tests/verify.html');
  if (verifyHtml !== null) {
    const verifyTemplates = countMatches(verifyHtml, /<template\b/gi);
    if (verifyTemplates !== 0) {
      violations.push({
        check: 'verify-page-template-count',
        file: 'tests/verify.html',
        detail: `test runner must declare 0 <template> tags, found ${verifyTemplates}`,
      });
    }
  }

  // No external network references in the product entry/runtime (offline task).
  if (indexHtml !== null) {
    const externalRefs = indexHtml.match(/(?:src|href)\s*=\s*["']https?:\/\//gi) ?? [];
    if (externalRefs.length > 0) {
      violations.push({ check: 'no-external-refs', file: 'index.html', detail: `${externalRefs.length} external URL references` });
    }
  }

  return {
    ok: violations.length === 0,
    root,
    observations,
    violations,
    scannedFiles: ALL_TEXT_SCAN_GLOBS_LIKE,
    markerCount: RESTRICTED_MARKERS.length,
  };
}

async function main() {
  const report = await runSourceAudit();
  console.log('— 源码静态审计 —');
  for (const observation of report.observations) {
    console.log(`  ${observation.check}: ${observation.value}`);
  }
  console.log(`  受限探针（码点构造）: ${report.markerCount} 个`);
  console.log(`  扫描文件: ${report.scannedFiles.length} 个`);
  if (report.ok) {
    console.log('RESULT: PASS — 两个顶层样板、无字面受限内容、克隆实例化路径成立、无外部引用。');
    return 0;
  }
  console.error('RESULT: FAIL — 发现以下问题：');
  for (const violation of report.violations) {
    console.error(`  [${violation.check}] ${violation.file ?? ''} ${violation.detail ?? ''}`);
  }
  return 1;
}

const invokedDirectly = process.argv[1]
  && import.meta.url === pathToFileURL(path.resolve(process.argv[1])).href;

if (invokedDirectly) {
  main().then((code) => process.exit(code)).catch((error) => {
    console.error(error);
    process.exit(2);
  });
}
