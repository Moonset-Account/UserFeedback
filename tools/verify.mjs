// 无浏览器核验：用 Node 的 crypto 复算题面要求的可观察结果并打印出来。
// 只读本仓库 fixtures/，不联网。
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { ByteMeter, PublishManifest } from '../src/core.js';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const index = JSON.parse(fs.readFileSync(path.join(ROOT, 'fixtures/index.json'), 'utf8'));
const read = (rel) => new Uint8Array(fs.readFileSync(path.join(ROOT, rel)));
const sha = (bytes) => crypto.createHash('sha256').update(Buffer.from(bytes)).digest('hex');

const meter = new ByteMeter();
const manifest = new PublishManifest({ meter });

for (const build of index.builds) {
  for (const rel of build.files) {
    await manifest.upsert({ buildId: build.id, relPath: rel, bytes: read(`${build.root}/${rel}`) });
  }
}

const before = manifest.externalView();
const fpRound1 = manifest.fingerprint;
console.log('第一轮：', before.length, '个可见文件');
console.log('  内容字节合计：', meter.totalContentBytes, '（含空文件 0 字节）');
console.log('  清单指纹：', fpRound1);

const uiA = before.find((e) => e.path === 'build-a/assets/ui.js');
const uiB = before.find((e) => e.path === 'build-b/assets/ui.js');
const mapA = before.find((e) => e.path === 'build-a/assets/ui.js.map');
const mapB = before.find((e) => e.path === 'build-b/assets/ui.js.map');

const bytesA = read('fixtures/build-a/assets/ui.js');
const bytesB = read('fixtures/build-b/assets/ui.js');
let diff = 0;
for (let i = 0; i < bytesA.length; i += 1) if (bytesA[i] !== bytesB[i]) diff += 1;

console.log('\n两个 ui.js：');
console.log('  长度：', uiA.bytes, '/', uiB.bytes, '；字节差异数：', diff);
console.log('  build-a：', uiA.sha256);
console.log('  build-b：', uiB.sha256);
console.log('  各自公开路径：', uiA.path, '|', uiB.path);

console.log('\n两个 ui.js.map（同名不同目录）：');
console.log('  摘要相同：', mapA.sha256 === mapB.sha256, mapA.sha256);
const assetA = manifest.list().find((e) => e.path === mapA.path).assetId;
const assetB = manifest.list().find((e) => e.path === mapB.path).assetId;
console.log('  资产 ID 不同：', assetA !== assetB, assetA, assetB);

// 第二轮：只改一个文件，顺序调换。
meter.resetRound();
const previous = manifest.list().find((e) => e.path === `${index.revision.buildId}/${index.revision.path}`);
await manifest.upsert({
  buildId: index.revision.buildId,
  relPath: index.revision.path,
  bytes: read(`${index.revision.root}/${index.revision.path}`),
});
manifest.reverseOrder();
const after = manifest.list().find((e) => e.path === previous.path);

console.log('\n第二轮：');
console.log('  变更文件：', previous.path);
console.log('  长度不变：', previous.bytes, '→', after.bytes);
console.log('  摘要更新：', previous.sha256 !== after.sha256);
console.log('  资产 ID 稳定：', previous.assetId === after.assetId, after.assetId);
console.log('  修订号：', previous.revision, '→', after.revision);
console.log('  本轮内容字节：', meter.roundContentBytes, '（变更文件长度：', after.bytes, '）');
console.log('  本轮元数据字节：', meter.roundMetaBytes, '；本轮摘要次数：', meter.roundDigests);
console.log('  顺序调换后指纹：', manifest.fingerprint, '（与第一轮不同，因内容已变）');
console.log('  重复调换顺序指纹不变：', (() => {
  const fp = manifest.fingerprint;
  manifest.setOrder(manifest.order.slice().reverse());
  return manifest.fingerprint === fp;
})());

console.log('\n对外视图字段：', Object.keys(before[0]).sort().join(', '));
console.log('外部可见的 ui.js.map 摘要与 Node 直接计算一致：', mapA.sha256 === sha(read('fixtures/build-a/assets/ui.js.map')));
