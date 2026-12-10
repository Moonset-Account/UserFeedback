'use strict';

/**
 * 纯逻辑测试：node --test tests/core.test.js
 * 只依赖 Node 内置 test/assert，不联网、不安装依赖。
 * 覆盖：公开样例、负坐标、跨接缝相位、111 宽边界、尺寸/红度规范化、
 *       周期平移不变量、RGBA 字节正确性与构造性能。
 */
const test = require('node:test');
const assert = require('node:assert/strict');
const Core = require('../tile-core.js');

const SAMPLE_REDS = [10, 40, 70, 100, 130, 160];

function redsOfRow(rgbaRow) {
  return rgbaRow.map((px) => px[0]);
}

test('公开样例：origin=(-2,1) 时首行前三红度为 [160,100,130]', () => {
  const row = Core.buildRowRGBA(SAMPLE_REDS, -2, 1, 0, 3);
  assert.deepEqual(redsOfRow(row), [160, 100, 130]);
  // 完整 RGBA：题面只给红度，故 G=B=0、A=255
  assert.deepEqual(row, [
    [160, 0, 0, 255],
    [100, 0, 0, 255],
    [130, 0, 0, 255]
  ]);
});

test('公开样例：首行沿该相位持续重复，W=12 得到 4 个周期', () => {
  const reds = Core.rowReds(SAMPLE_REDS, -2, 1, 0, 12);
  assert.deepEqual(reds, [
    160, 100, 130, 160, 100, 130,
    160, 100, 130, 160, 100, 130
  ]);
});

test('样例第二输出行(y=1)取素材第 0 行，但 x 相位仍为 (-2) 的旋转', () => {
  // y=1, oy=1 -> 素材行 ((1-1) mod 2)=0（[10,40,70]）
  // x 相位不变：col=mod(x+2,3) -> 行首序列 [col2=70, col0=10, col1=40]
  assert.deepEqual(Core.rowReds(SAMPLE_REDS, -2, 1, 1, 6), [
    70, 10, 40, 70, 10, 40
  ]);
});

test('原点 (0,0)：首行即素材第 0 行 [10,40,70] 周期', () => {
  assert.deepEqual(Core.rowReds(SAMPLE_REDS, 0, 0, 0, 6), [10, 40, 70, 10, 40, 70]);
  assert.deepEqual(Core.rowReds(SAMPLE_REDS, 0, 0, 1, 6), [100, 130, 160, 100, 130, 160]);
});

test('负坐标欧几里得取模：(-3,0) 等于向左平移一个完整 3 列周期', () => {
  assert.deepEqual(Core.rowReds(SAMPLE_REDS, -3, 0, 0, 6), [10, 40, 70, 10, 40, 70]);
  // 逐格核对 tileCoord
  assert.deepEqual(Core.tileCoord(0, 0, -3, 0), { col: 0, row: 0 });
  assert.deepEqual(Core.tileCoord(2, 0, -3, 0), { col: 2, row: 0 });
});

test('负坐标欧几里得取模：(0,-2) 等于向上平移一个完整 2 行周期', () => {
  assert.deepEqual(Core.rowReds(SAMPLE_REDS, 0, -2, 0, 3), [10, 40, 70]);
  assert.deepEqual(Core.rowReds(SAMPLE_REDS, 0, -2, 1, 3), [100, 130, 160]);
  assert.deepEqual(Core.tileCoord(0, 0, 0, -2), { col: 0, row: 0 });
});

test('任意负原点组合都只映射到六个素材格之一', () => {
  const origins = [
    [-1, -1], [-2, 1], [-3, -2], [-100, -99], [0, 0], [1, 2], [111, 24], [-111, -24]
  ];
  for (const [ox, oy] of origins) {
    for (let y = 0; y < 6; y++) {
      for (let x = 0; x < 37; x++) {
        const c = Core.tileCoord(x, y, ox, oy);
        assert.ok(c.col >= 0 && c.col < 3, `col out of range at ${x},${y} o=${ox},${oy}`);
        assert.ok(c.row >= 0 && c.row < 2, `row out of range at ${x},${y} o=${ox},${oy}`);
      }
    }
  }
});

test('周期平移不变量：原点加整周期 (3,2) 后整帧字节完全相同', () => {
  const cases = [[-2, 1], [-5, -3], [0, 0], [4, 3], [-111, 24]];
  for (const [ox, oy] of cases) {
    assert.ok(
      Core.framesEqualUnderPeriodShift(SAMPLE_REDS, ox, oy, 111, 6),
      `period invariance failed for (${ox},${oy})`
    );
  }
});

test('接缝位置：样例相位的纵向接缝边界为 1,4,7,…', () => {
  assert.deepEqual(Core.seamPositions(-2, 3, 111).slice(0, 5), [1, 4, 7, 10, 13]);
  assert.deepEqual(Core.seamPositions(0, 3, 111).slice(0, 4), [0, 3, 6, 9]);
  assert.deepEqual(Core.seamPositions(1, 2, 8), [1, 3, 5, 7]);
});

test('宽度边界：W=1 与 W=111 均合法且行长度精确', () => {
  const w1 = Core.buildRowRGBA(SAMPLE_REDS, -2, 1, 0, 1);
  assert.equal(w1.length, 1);
  assert.deepEqual(w1[0], [160, 0, 0, 255]);

  const w111 = Core.buildRowRGBA(SAMPLE_REDS, -2, 1, 0, 111);
  assert.equal(w111.length, 111);
  // x=110: col=mod(110+2,3)=1；y=0 时 row=mod(-1,2)=1 -> 素材索引 4 -> 红度 130
  assert.equal(w111[110][0], 130);
  // x=109: col=mod(111,3)=0 -> 索引 3 -> 100
  assert.equal(w111[109][0], 100);
});

test('宽度规范化：超出 1..111 的输入被夹到边界，非法值回退', () => {
  assert.equal(Core.normalizeWidth(112), 111);
  assert.equal(Core.normalizeWidth(9999), 111);
  assert.equal(Core.normalizeWidth(0), 1);
  assert.equal(Core.normalizeWidth(-5), 1);
  assert.equal(Core.normalizeWidth('111'), 111);
  assert.equal(Core.normalizeWidth('abc'), 12); // fallback 默认宽
  assert.equal(Core.normalizeWidth(2.9), 2); // 截断为整数
});

test('高度与原点、红度规范化边界', () => {
  assert.equal(Core.normalizeHeight(100), Core.HEIGHT_MAX);
  assert.equal(Core.normalizeHeight(0), Core.HEIGHT_MIN);
  assert.equal(Core.normalizeOriginX(123456), Core.ORIGIN_LIMIT);
  assert.equal(Core.normalizeOriginY(-123456), -Core.ORIGIN_LIMIT);
  assert.equal(Core.normalizeRed(256), 255);
  assert.equal(Core.normalizeRed(-1), 0);
  assert.deepEqual(Core.normalizeReds([1, 2, 3, 4, 5, 999]), [1, 2, 3, 4, 5, 255]);
});

test('buildFrameBytes：长度、Alpha 与逐像素映射正确（W=111,H=2 边界帧）', () => {
  const bytes = Core.buildFrameBytes(SAMPLE_REDS, -2, 1, 111, 2);
  assert.equal(bytes.length, 111 * 2 * 4);
  // 所有像素不透明
  for (let i = 3; i < bytes.length; i += 4) assert.equal(bytes[i], 255);
  // 首像素 (0,0) = [160,0,0,255]
  assert.deepEqual(Array.from(bytes.slice(0, 4)), [160, 0, 0, 255]);
  // 末像素 (110,1)：col=1；row=mod(1-1,2)=0 -> 素材索引 1 -> 红度 40
  const last = bytes.length - 4;
  assert.deepEqual(Array.from(bytes.slice(last, last + 4)), [40, 0, 0, 255]);
});

test('全量确定性扫描：随机但固定的一组状态下字节与逐格公式一致', () => {
  let seed = 20261211;
  const rand = () => { seed = (seed * 1103515245 + 12345) & 0x7fffffff; return seed / 0x7fffffff; };
  for (let t = 0; t < 200; t++) {
    const ox = Math.floor(rand() * 41) - 20;
    const oy = Math.floor(rand() * 11) - 5;
    const W = 1 + Math.floor(rand() * 111);
    const H = 1 + Math.floor(rand() * 6);
    const reds = SAMPLE_REDS.map((v) => Math.floor(rand() * 256));
    const bytes = Core.buildFrameBytes(reds, ox, oy, W, H);
    for (let y = 0; y < H; y++) {
      for (let x = 0; x < W; x++) {
        const c = Core.tileCoord(x, y, ox, oy);
        const r = reds[c.row * 3 + c.col];
        const p = (y * W + x) * 4;
        assert.equal(bytes[p], r, `R mismatch t=${t} at (${x},${y})`);
        assert.equal(bytes[p + 1], 0);
        assert.equal(bytes[p + 2], 0);
        assert.equal(bytes[p + 3], 255);
      }
    }
  }
});

test('性能：111×24 帧构造 1000 次应在合理时间内完成', () => {
  const t0 = process.hrtime.bigint();
  let checksum = 0;
  for (let i = 0; i < 1000; i++) {
    const b = Core.buildFrameBytes(SAMPLE_REDS, (i % 13) - 6, (i % 5) - 2, 111, 24);
    checksum += b[0] + b[b.length - 1];
  }
  const ms = Number(process.hrtime.bigint() - t0) / 1e6;
  assert.ok(checksum > 0);
  assert.ok(ms < 500, `core build too slow: ${ms.toFixed(1)}ms for 1000 frames`);
});
