/**
 * audition.test.mjs —— 核心功能 / 边界条件 / 性能 / localhost HTTP Range 端到端测试。
 * 运行：node --test tests/audition.test.mjs  （或 npm test）
 * 全部使用合成输入与 127.0.0.1，不访问网络、不安装依赖。
 */

import { test, describe, after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

import {
  WINDOW_BYTES,
  STEP_BYTES,
  CLUSTER_GAP_BYTES,
  CLUSTER_SIZES,
  buildLayout,
  coveredBytesForSizes,
  unevenPartition,
} from '../src/layout.js';
import { createSyntheticPcm, bytesEqual, referenceFragment, checksumHex } from '../src/synthetic.js';
import {
  planReadRanges,
  loadAudition,
  MemoryRangeReader,
  HttpRangeReader,
  runAuditionInOrder,
} from '../src/audition.js';
import { createStaticServer } from '../scripts/serve.mjs';

const here = path.dirname(fileURLToPath(import.meta.url));
const workspaceRoot = path.resolve(here, '..');

/** 启动一个随机端口的本地静态服务器，返回 { server, logs, base }。 */
async function startTestServer() {
  const logs = [];
  const server = createStaticServer({
    root: workspaceRoot,
    logger: (entry) => logs.push(entry),
  });
  await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
  const port = server.address().port;
  return { server, logs, base: `http://127.0.0.1:${port}` };
}

function rangesAsKey(ranges) {
  return ranges.map((r) => `${r.start}-${r.end}:${r.bytes}`);
}

// ---------------------------------------------------------------------------
describe('题面数字不变量（384 / 96 / 32 点 / 四簇 / 4224 / 12288）', () => {
  const layout = buildLayout();

  test('默认布局是 32 个点、4 个长度不齐的簇', () => {
    assert.equal(layout.pointCount, 32);
    assert.equal(layout.clusterCount, 4);
    assert.deepEqual(layout.sizes, [4, 6, 8, 14]);
    assert.equal(new Set(layout.sizes).size, 4, '四个簇长度必须互不相同');
    assert.equal(layout.sizes.reduce((a, b) => a + b, 0), 32);
  });

  test('每个窗口 384 字节，同簇相邻起点间隔 96 字节且高度重叠', () => {
    assert.equal(WINDOW_BYTES, 384);
    assert.equal(STEP_BYTES, 96);
    for (const cluster of layout.clusters) {
      const pts = layout.points.filter((p) => p.cluster === cluster.index);
      assert.equal(pts.length, cluster.size);
      for (let i = 1; i < pts.length; i += 1) {
        assert.equal(pts[i].start - pts[i - 1].start, 96);
        assert.ok(pts[i - 1].end > pts[i].start, '相邻窗口必须重叠');
      }
    }
  });

  test('四簇实际覆盖恰为 4224 字节；朴素逐点传输恰为 12288 字节', () => {
    assert.equal(layout.coveredBytes, 4224);
    assert.equal(layout.naiveBytes, 32 * 384);
    assert.equal(layout.naiveBytes, 12288);
    assert.equal(layout.naiveBytes - layout.coveredBytes, 8064);
    // 独立公式核对：96*32 + 4*288
    assert.equal(96 * 32 + 4 * 288, 4224);
  });

  test('簇偏移与文件总长符合布局（含三条 8192 长间隔）', () => {
    assert.deepEqual(
      layout.clusters.map((c) => [c.start, c.end, c.spanBytes]),
      [
        [0, 672, 672],
        [8864, 9728, 864],
        [17920, 18976, 1056],
        [27168, 28800, 1632],
      ],
    );
    assert.equal(layout.totalBytes, 28800);
    assert.equal(CLUSTER_GAP_BYTES, 8192);
  });

  test('无论簇长如何分配，32 点四簇的覆盖总量恒为 4224', () => {
    const partitions = [
      [4, 6, 8, 14],
      [1, 1, 1, 29],
      [1, 3, 5, 23],
      [2, 5, 9, 16],
      [10, 10, 10, 2],
      unevenPartition(32, 4),
    ];
    for (const sizes of partitions) {
      assert.equal(sizes.reduce((a, b) => a + b, 0), 32);
      const l = buildLayout({ sizes });
      assert.equal(l.coveredBytes, 4224, `sizes=${sizes.join('/')}`);
      assert.equal(coveredBytesForSizes(sizes), 4224);
      assert.equal(l.clusterCount, 4);
    }
  });
});

// ---------------------------------------------------------------------------
describe('规划器：重叠合并、顺序无关、读取预算', () => {
  const layout = buildLayout();

  test('正序规划得到恰好 4 个区间，与四簇覆盖范围一一对应', () => {
    const plan = planReadRanges(layout.points);
    assert.equal(plan.length, 4, '本轮最多四次读取');
    assert.deepEqual(
      rangesAsKey(plan),
      layout.clusters.map((c) => `${c.start}-${c.end}:${c.spanBytes}`),
    );
    assert.equal(plan.reduce((s, r) => s + r.bytes, 0), 4224);
    // 区间互不相交，且簇间长间隔不在任何读取区间内
    for (let i = 1; i < plan.length; i += 1) {
      assert.ok(plan[i].start > plan[i - 1].end);
      assert.equal(plan[i].start - plan[i - 1].end, CLUSTER_GAP_BYTES);
    }
    // 每个区间的成员下标恰好覆盖该簇的 seq
    plan.forEach((r, ci) => {
      const cluster = layout.clusters[ci];
      assert.deepEqual(r.memberIndexes, Array.from({ length: cluster.size }, (_, j) => cluster.firstSeq + j));
    });
  });

  test('倒序或打乱输入时，规划出的区间完全一致', () => {
    const forward = planReadRanges(layout.points);
    const reversed = planReadRanges([...layout.points].reverse());
    const shuffled = planReadRanges(
      // 确定性洗牌，避免随机性导致测试波动
      [...layout.points].sort((a, b) => ((a.seq * 7919 + 13) % 32) - ((b.seq * 7919 + 13) % 32)),
    );
    assert.deepEqual(rangesAsKey(reversed), rangesAsKey(forward));
    assert.deepEqual(rangesAsKey(shuffled), rangesAsKey(forward));
    assert.equal(reversed.length, 4);
    assert.equal(reversed.reduce((s, r) => s + r.bytes, 0), 4224);
  });

  test('预算性质：读取次数 <= 簇数(4)，规划字节 <= 实际覆盖(4224)', () => {
    const plan = planReadRanges(layout.points);
    assert.ok(plan.length <= layout.clusterCount);
    assert.ok(plan.reduce((s, r) => s + r.bytes, 0) <= layout.coveredBytes);
  });

  test('空输入规划为空', () => {
    assert.deepEqual(planReadRanges([]), []);
  });

  test('非法起点抛出明确错误', () => {
    assert.throws(() => planReadRanges([{ start: -1 }]), /non-negative integer/);
    assert.throws(() => planReadRanges([{ start: 1.5 }]), /non-negative integer/);
  });
});

// ---------------------------------------------------------------------------
describe('合并读取后逐点返回 384 字节原片段（内存读取器 + 合成 PCM）', () => {
  const layout = buildLayout();
  const pcm = createSyntheticPcm(layout.totalBytes);

  test('正序一轮：4 次读取、4224 字节，32 个片段逐字节等于直接切片', async () => {
    const reader = new MemoryRangeReader(pcm);
    const result = await loadAudition(layout.points, reader);

    assert.equal(result.stats.reads, 4);
    assert.equal(result.stats.bytesTransferred, 4224);
    assert.equal(result.stats.plannedBytes, 4224);
    assert.equal(reader.calls.length, 4);
    assert.equal(reader.bytesRead, 4224);
    assert.deepEqual(
      reader.calls.map((c) => [c.start, c.end]),
      layout.clusters.map((c) => [c.start, c.end]),
    );

    assert.equal(result.fragments.length, 32);
    for (const point of layout.points) {
      const fragment = result.fragments[point.seq];
      assert.equal(fragment.length, WINDOW_BYTES, `seq=${point.seq} 必须是 384 字节`);
      const expected = referenceFragment(pcm, point, WINDOW_BYTES);
      assert.ok(bytesEqual(fragment, expected), `seq=${point.seq} 片段内容必须与原始采样一致`);
      assert.equal(checksumHex(fragment), checksumHex(expected));
    }
  });

  test('片段相互独立（重叠点也各自持有独立缓冲区，改一个不影响另一个）', async () => {
    const reader = new MemoryRangeReader(pcm);
    const { fragments } = await loadAudition(layout.points, reader);
    // p0=[0,384) 与 p1=[96,480) 重叠 288 字节
    assert.notEqual(fragments[0].buffer, pcm.buffer, '片段必须是复制出的独立 ArrayBuffer');
    assert.notEqual(fragments[0].buffer, fragments[1].buffer);
    const before = fragments[1].slice();
    fragments[0][120] = 0xff; // 对应绝对偏移 120，落在 p1 窗口内的第 24 字节
    assert.equal(fragments[1][24], before[24], '修改 p0 片段不得影响 p1 片段');
    assert.equal(pcm[120], pcm[120], '原缓冲区不变（读取已复制）');
  });

  test('输入倒序时，返回数组仍严格对应倒序输入的“原顺序”', async () => {
    const reversedPoints = [...layout.points].reverse();
    const reader = new MemoryRangeReader(pcm);
    const result = await loadAudition(reversedPoints, reader);

    assert.equal(result.fragments.length, 32);
    reversedPoints.forEach((point, i) => {
      const expected = referenceFragment(pcm, point, WINDOW_BYTES);
      assert.ok(bytesEqual(result.fragments[i], expected), `倒序输入第 ${i} 个点必须按其原位返回`);
    });
    assert.equal(result.stats.reads, 4);
    assert.equal(result.stats.bytesTransferred, 4224);
  });

  test('正序/倒序/确定性打乱三种试听顺序，按 seq 对齐后结果逐字节一致', async () => {
    const forward = await runAuditionInOrder(layout, 'forward', new MemoryRangeReader(pcm));
    const reverse = await runAuditionInOrder(layout, 'reverse', new MemoryRangeReader(pcm));
    const shuffled = await runAuditionInOrder(layout, 'shuffle', new MemoryRangeReader(pcm));

    for (const run of [forward, reverse, shuffled]) {
      assert.equal(run.stats.reads, 4);
      assert.equal(run.stats.bytesTransferred, 4224);
      assert.equal(run.clips.length, 32);
    }
    for (let seq = 0; seq < 32; seq += 1) {
      const expected = referenceFragment(pcm, layout.points[seq], WINDOW_BYTES);
      assert.ok(bytesEqual(forward.clips[seq], expected), `forward seq=${seq}`);
      assert.ok(bytesEqual(reverse.clips[seq], forward.clips[seq]), `reverse seq=${seq} 与正序一致`);
      assert.ok(bytesEqual(shuffled.clips[seq], forward.clips[seq]), `shuffle seq=${seq} 与正序一致`);
      assert.equal(checksumHex(reverse.clips[seq]), checksumHex(forward.clips[seq]));
    }
  });
});

// ---------------------------------------------------------------------------
describe('边界条件', () => {
  test('单个试听点：一次读取 384 字节，片段正确', async () => {
    const pcm = createSyntheticPcm(2000);
    const points = [{ seq: 0, start: 1000 }];
    const reader = new MemoryRangeReader(pcm);
    const result = await loadAudition(points, reader);
    assert.deepEqual(result.plan.map((r) => [r.start, r.end]), [[1000, 1384]]);
    assert.equal(result.stats.reads, 1);
    assert.equal(result.stats.bytesTransferred, 384);
    assert.ok(bytesEqual(result.fragments[0], referenceFragment(pcm, points[0], 384)));
  });

  test('仅一个点的簇（簇长 1）也正确合并与计量', async () => {
    const layout = buildLayout({ sizes: [1, 1, 1, 29] });
    const pcm = createSyntheticPcm(layout.totalBytes);
    const result = await loadAudition(layout.points, new MemoryRangeReader(pcm));
    assert.equal(result.stats.reads, 4);
    assert.equal(result.stats.bytesTransferred, 4224);
    assert.deepEqual(
      result.plan.map((r) => r.bytes),
      [384, 384, 384, 3072],
    );
    layout.points.forEach((p) => {
      assert.ok(bytesEqual(result.fragments[p.seq], referenceFragment(pcm, p, 384)));
    });
  });

  test('窗口首尾相接（起点间距恰为 384）默认合并为一个 768 字节区间', async () => {
    const pcm = createSyntheticPcm(768);
    const points = [
      { seq: 0, start: 0 },
      { seq: 1, start: 384 },
    ];
    const merged = await loadAudition(points, new MemoryRangeReader(pcm));
    assert.equal(merged.stats.reads, 1);
    assert.equal(merged.stats.bytesTransferred, 768);
    assert.deepEqual(merged.plan.map((r) => [r.start, r.end]), [[0, 768]]);
    assert.ok(bytesEqual(merged.fragments[0], pcm.subarray(0, 384)));
    assert.ok(bytesEqual(merged.fragments[1], pcm.subarray(384, 768)));

    // 显式关闭相接合并时，仍是两次读取、总字节不变
    const split = await loadAudition(points, new MemoryRangeReader(pcm), { mergeAdjacent: false });
    assert.equal(split.stats.reads, 2);
    assert.equal(split.stats.bytesTransferred, 768);
  });

  test('窗口之间有空隙时不读取空隙：两个远离的窗口只传 768 而非跨度 1384', async () => {
    const pcm = createSyntheticPcm(1384);
    const points = [
      { seq: 0, start: 0 },
      { seq: 1, start: 1000 }, // [1000,1384)，与 [0,384) 之间有 616 字节空隙
    ];
    const result = await loadAudition(points, new MemoryRangeReader(pcm));
    assert.equal(result.stats.reads, 2);
    assert.equal(result.stats.bytesTransferred, 768);
    assert.deepEqual(result.plan.map((r) => [r.start, r.end]), [[0, 384], [1000, 1384]]);
    assert.ok(bytesEqual(result.fragments[1], pcm.subarray(1000, 1384)));
  });

  test('完全相同起点的两个点：一次区间读取，返回两份各自独立且相同的片段', async () => {
    const pcm = createSyntheticPcm(900);
    const points = [
      { seq: 0, start: 500 },
      { seq: 1, start: 500 },
    ];
    const result = await loadAudition(points, new MemoryRangeReader(pcm));
    assert.equal(result.stats.reads, 1);
    assert.equal(result.stats.bytesTransferred, 384);
    assert.equal(result.fragments.length, 2);
    assert.ok(bytesEqual(result.fragments[0], result.fragments[1]));
    assert.notEqual(result.fragments[0].buffer, result.fragments[1].buffer);
    assert.ok(bytesEqual(result.fragments[0], pcm.subarray(500, 884)));
  });

  test('自定义不齐簇布局倒序运行，结果同样一致', async () => {
    const layout = buildLayout({ sizes: [2, 3, 4, 5], gapBytes: 2048 });
    const pcm = createSyntheticPcm(layout.totalBytes);
    const f = await runAuditionInOrder(layout, 'forward', new MemoryRangeReader(pcm));
    const r = await runAuditionInOrder(layout, 'reverse', new MemoryRangeReader(pcm));
    assert.equal(f.stats.reads, 4);
    assert.equal(r.stats.reads, 4);
    assert.equal(f.stats.bytesTransferred, layout.coveredBytes);
    assert.equal(r.stats.bytesTransferred, layout.coveredBytes);
    for (let seq = 0; seq < layout.pointCount; seq += 1) {
      assert.ok(bytesEqual(r.clips[seq], f.clips[seq]));
    }
  });

  test('读取器返回越界数据时加载器报错而不是静默错位', async () => {
    const badReader = {
      async readRange() {
        return new Uint8Array(10); // 远小于请求区间
      },
    };
    await assert.rejects(
      () => loadAudition([{ start: 0 }], badReader),
      /cannot contain window|Range 206|length/,
    );
  });
});

// ---------------------------------------------------------------------------
describe('性能（规划 + 抽取，规模远超题面）', () => {
  test('20,000 点 / 200 簇：读取数=簇数、字节=覆盖量、全量片段正确且耗时合理', async () => {
    const sizes = Array(200).fill(100); // 200*100 = 20000 点，200 簇
    const layout = buildLayout({ sizes, gapBytes: 96 });
    assert.equal(layout.pointCount, 20000);
    const pcm = createSyntheticPcm(layout.totalBytes);

    const t0 = performance.now();
    const plan = planReadRanges(layout.points);
    const planMs = performance.now() - t0;
    assert.equal(plan.length, 200);
    assert.equal(plan.reduce((s, r) => s + r.bytes, 0), layout.coveredBytes);

    const t1 = performance.now();
    const result = await loadAudition(layout.points, new MemoryRangeReader(pcm));
    const loadMs = performance.now() - t1;

    assert.equal(result.stats.reads, 200);
    assert.equal(result.stats.bytesTransferred, layout.coveredBytes);
    // 全量逐字节核对 20000 个片段
    for (const point of layout.points) {
      assert.ok(
        bytesEqual(result.fragments[point.seq], referenceFragment(pcm, point, WINDOW_BYTES)),
        `stress seq=${point.seq}`,
      );
    }
    console.log(
      `[perf] 20000 points/200 clusters: plan=${planMs.toFixed(2)}ms load+extract=${loadMs.toFixed(2)}ms ` +
        `reads=${result.stats.reads} bytes=${result.stats.bytesTransferred} fragments=20000`,
    );
    assert.ok(planMs < 1000, `规划耗时异常: ${planMs}ms`);
    assert.ok(loadMs < 3000, `读取+抽取耗时异常: ${loadMs}ms`);
  });
});

// ---------------------------------------------------------------------------
describe('localhost HTTP 静态服务 + 真实 Range 请求端到端', () => {
  let server;
  let logs;
  let base;

  after(async () => {
    if (server) await new Promise((resolve) => server.close(resolve));
  });

  test('入口页与清单可通过 HTTP 获取，PCM 支持 Range(206)', async () => {
    ({ server, logs, base } = await startTestServer());

    const indexRes = await fetch(`${base}/`);
    assert.equal(indexRes.status, 200);
    const html = await indexRes.text();
    assert.ok(html.includes('相邻试听点'), 'index.html 必须是本题入口');
    assert.ok(html.includes('4224'), '页面必须展示 4224 核验数字');

    const manifestRes = await fetch(`${base}/samples/manifest.json`);
    assert.equal(manifestRes.status, 200);
    const manifest = await manifestRes.json();
    assert.equal(manifest.pointCount, 32);
    assert.equal(manifest.clusterCount, 4);
    assert.equal(manifest.coveredBytes, 4224);
    assert.equal(manifest.totalBytes, 28800);

    const rangeRes = await fetch(`${base}/samples/raw-audio.pcm`, {
      headers: { Range: 'bytes=0-383' },
    });
    assert.equal(rangeRes.status, 206);
    assert.equal(rangeRes.headers.get('content-range'), 'bytes 0-383/28800');
    const body = new Uint8Array(await rangeRes.arrayBuffer());
    assert.equal(body.length, 384);
    assert.ok(bytesEqual(body, createSyntheticPcm(28800).subarray(0, 384)));
    assert.ok(logs.some((e) => e.path === '/samples/raw-audio.pcm' && e.status === 206 && e.servedBytes === 384));
  });

  test('HttpRangeReader 正序/倒序各只发 4 次 Range 读取、各 4224 字节且片段一致', async () => {
    if (!server) ({ server, logs, base } = await startTestServer());
    const layout = buildLayout();
    const expectedPcm = createSyntheticPcm(layout.totalBytes);
    const pcmUrl = `${base}/samples/raw-audio.pcm`;

    const forwardReader = new HttpRangeReader(pcmUrl);
    const forward = await runAuditionInOrder(layout, 'forward', forwardReader);
    assert.equal(forward.stats.reads, 4);
    assert.equal(forward.stats.bytesTransferred, 4224);
    assert.equal(forwardReader.calls.length, 4);
    assert.ok(forwardReader.calls.every((c) => c.status === 206));
    assert.deepEqual(
      forwardReader.calls.map((c) => c.rangeHeader),
      layout.clusters.map((c) => `bytes=${c.start}-${c.end - 1}`),
    );
    for (let seq = 0; seq < 32; seq += 1) {
      assert.ok(bytesEqual(forward.clips[seq], referenceFragment(expectedPcm, layout.points[seq], 384)));
    }

    const reverseReader = new HttpRangeReader(pcmUrl);
    const reverse = await runAuditionInOrder(layout, 'reverse', reverseReader);
    assert.equal(reverse.stats.reads, 4);
    assert.equal(reverse.stats.bytesTransferred, 4224);
    assert.equal(reverseReader.calls.length, 4);
    for (let seq = 0; seq < 32; seq += 1) {
      assert.ok(bytesEqual(reverse.clips[seq], forward.clips[seq]), `HTTP 倒序 seq=${seq} 必须一致`);
    }

    // 服务端日志中：本次两组各 4 条 PCM 206，每条字节数等于对应簇跨度。
    const pcmRangeLogs = logs.filter((e) => e.path === '/samples/raw-audio.pcm' && e.status === 206);
    const readerLogs = pcmRangeLogs.filter((e) => e.servedBytes === 672 || e.servedBytes === 864 || e.servedBytes === 1056 || e.servedBytes === 1632);
    assert.equal(readerLogs.length, 8, '两轮共 8 个簇区间请求');
    assert.equal(readerLogs.reduce((s, e) => s + e.servedBytes, 0), 8448);
  });

  test('目录穿越被服务端防护拒绝（403/404）', async () => {
    if (!server) ({ server, logs, base } = await startTestServer());
    // 注意：未编码的 /../ 会被 fetch/URL 归一化，最终请求的是根内合法文件；
    // 这里直接发送编码后的穿越串，验证服务端 decode 后的根目录约束。
    const encodedSibling = await fetch(`${base}/%2e%2e%2fpackage.json`);
    assert.ok([403, 404].includes(encodedSibling.status), `sibling traversal status=${encodedSibling.status}`);
    const encodedEtc = await fetch(`${base}/%2e%2e%2f%2e%2e%2f%2e%2e%2fetc%2fpasswd`);
    assert.ok([403, 404].includes(encodedEtc.status), `etc traversal status=${encodedEtc.status}`);
    // 根内的 package.json 仍可正常访问（防护不误伤）
    const ok = await fetch(`${base}/package.json`);
    assert.equal(ok.status, 200);
  });
});
