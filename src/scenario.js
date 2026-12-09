/*
 * 题面场景编排（全部为合成输入，确定性可复现）：
 *  - 四份附件原文 A/B/C/D，每份恰好 256 字节，共 1 KiB
 *  - 连续保存 32 个正文版本，每版按固定顺序引用其中两份
 *  - 第 17 次保存起，附件名 a.bin 与 c.bin 所承载的内容互换
 *    （同名附件换成不同内容），旧版本仍按哈希引用旧内容
 */

const ATTACHMENT_SIZE = 256;
export const ROUND_SAVES = 32;

/* 生成 256 字节、彼此不同的确定性附件 */
export function makeAttachment(seed) {
  const bytes = new Uint8Array(ATTACHMENT_SIZE);
  bytes[0] = seed & 0xff;
  bytes[1] = 0x56;
  bytes[2] = 0x99;
  bytes[3] = 0x21;
  for (let i = 4; i < ATTACHMENT_SIZE; i++) {
    bytes[i] = (i * 7 + seed) & 0xff;
  }
  return bytes;
}

/* 返回 { A, B, C, D } 四份附件，每份 256 字节 */
export function makeFourAttachments() {
  return {
    A: makeAttachment(0x0a),
    B: makeAttachment(0x0b),
    C: makeAttachment(0x0c),
    D: makeAttachment(0x0d),
  };
}

/* 每版引用的两份内容（按读取顺序），8 步一循环，重复 4 轮 = 32 */
const PAIR_PLAN = [
  ['A', 'B'], ['B', 'A'],
  ['C', 'D'], ['D', 'C'],
  ['A', 'C'], ['C', 'A'],
  ['B', 'D'], ['D', 'B'],
];

export function pairForSave(saveId) {
  return PAIR_PLAN[(saveId - 1) % PAIR_PLAN.length];
}

/* 第 17 次保存起 a.bin / c.bin 同名承载不同内容 */
export const NORMAL_NAMES = { A: 'a.bin', B: 'b.bin', C: 'c.bin', D: 'd.bin' };
export const SWAPPED_NAMES = { A: 'c.bin', B: 'b.bin', C: 'a.bin', D: 'd.bin' };

export function nameMapForSave(saveId) {
  return saveId >= 17 ? SWAPPED_NAMES : NORMAL_NAMES;
}

/* 某一版按顺序应写入的附件（名称 + 字节） */
export function attachmentsForSave(saveId, contents) {
  const map = nameMapForSave(saveId);
  return pairForSave(saveId).map((letter) => ({
    name: map[letter],
    data: contents[letter],
  }));
}

export function bodyForSave(saveId) {
  return `正文第 ${saveId} 次连续保存：草稿内容版本 ${saveId}（共 ${ROUND_SAVES} 次）。`;
}

/* 跑完整 32 次保存，返回每次保存结果与最终统计 */
export async function runRound(store) {
  const contents = makeFourAttachments();
  const saves = [];
  for (let saveId = 1; saveId <= ROUND_SAVES; saveId++) {
    const result = await store.saveVersion(
      bodyForSave(saveId),
      attachmentsForSave(saveId, contents),
    );
    saves.push(result);
  }
  const versions = await store.listVersions();
  const stats = await store.blobStats();
  return { contents, saves, versions, stats };
}

/*
 * 独立边界场景：同名附件换不同内容 + 倒序读取旧版本。
 * 新建 store 后运行，轮末附件区应为 X/Y/Z 三份各 256 字节 = 768 字节。
 */
export async function runNameReplacementEdge(store) {
  const X = makeAttachment(0x11);
  const Y = makeAttachment(0x22);
  const Z = makeAttachment(0x33);

  const v1 = await store.saveVersion('边界场景第 1 版', [
    { name: 'note.bin', data: X },
    { name: 'other.bin', data: Y },
  ]);
  const v2 = await store.saveVersion('边界场景第 2 版：note.bin 换成不同内容', [
    { name: 'note.bin', data: Z },
    { name: 'other.bin', data: Y },
  ]);
  const v3 = await store.saveVersion('边界场景第 3 版：同一批内容倒序引用', [
    { name: 'other.bin', data: Y },
    { name: 'note.bin', data: Z },
  ]);
  /* 第 4 版重新用回 X 的字节：内容已存在，不应新增附件区占用 */
  const v4 = await store.saveVersion('边界场景第 4 版：note.bin 换回最初的字节', [
    { name: 'note.bin', data: X },
    { name: 'other.bin', data: Y },
  ]);

  const stats = await store.blobStats();
  return { X, Y, Z, v1, v2, v3, v4, stats };
}
