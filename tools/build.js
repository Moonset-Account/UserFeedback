#!/usr/bin/env node
'use strict';

/** Zero-dependency build for exact-size synthetic static assets. */
const fs = require('node:fs');
const path = require('node:path');

const root = path.resolve(__dirname, '..');
const src = path.join(root, 'src');
const site = path.join(root, 'site');
const assets = path.join(site, 'assets');
const marker = Buffer.from('/* __SYNTHETIC_PADDING__ */\n');
const targets = {
  'base.js': ['base.template.js', 4096],
  'left.js': ['left.template.js', 12288],
  'right.js': ['right.template.js', 20480]
};

function rmrf(target) {
  fs.rmSync(target, { recursive: true, force: true });
}

function exactPadding(template, target) {
  const markerIndex = template.indexOf(marker);
  if (markerIndex < 0) throw new Error('missing synthetic padding marker');
  const withoutMarker = Buffer.concat([
    template.subarray(0, markerIndex),
    template.subarray(markerIndex + marker.length)
  ]);
  const prefix = Buffer.from('// Synthetic padding keeps the generated chunk at an exact KiB size.\n/*');
  const suffix = Buffer.from('*/\n');
  const bodySize = target - withoutMarker.length - prefix.length - suffix.length;
  if (bodySize <= 0) throw new Error('target is smaller than required runtime code');
  const padding = Buffer.concat([prefix, Buffer.alloc(bodySize, 0x78), suffix]);
  const result = Buffer.concat([withoutMarker, padding]);
  if (result.length !== target) throw new Error(`padding produced ${result.length}, expected ${target}`);
  return result;
}

rmrf(site);
fs.mkdirSync(assets, { recursive: true });
fs.copyFileSync(path.join(src, 'index.html'), path.join(site, 'index.html'));

const manifest = {};
for (const [outputName, [templateName, target]] of Object.entries(targets)) {
  const template = fs.readFileSync(path.join(src, templateName));
  const output = exactPadding(template, target);
  fs.writeFileSync(path.join(assets, outputName), output);
  manifest[outputName] = {
    bytes: output.length,
    kibibytes: output.length / 1024,
    exact_target: target
  };
}

const browserTest = path.join(root, 'tests', 'browser.html');
if (fs.existsSync(browserTest)) {
  fs.copyFileSync(browserTest, path.join(site, 'browser-test.html'));
}
fs.writeFileSync(
  path.join(site, 'asset-manifest.json'),
  JSON.stringify(manifest, null, 2) + '\n',
  'utf8'
);
console.log(JSON.stringify(manifest, null, 2));
console.log(`site directory: ${site}`);
