/**
 * 随题合成样例生成器（仅使用合成输入，不访问网络、不读取任何凭据）。
 *
 * 产出：
 *   data/keys.json        两代各 16 字节的固定合成 AES-128-GCM 密钥（hex）
 *   data/annotations.json 21 条密封批注信封：
 *                           - 版本按序号交替：奇数条 v1（旧钥），偶数条 v2（新钥）
 *                           - 每条 IV 为唯一 12 字节
 *                           - 信封分开携带 ver / iv / tag(16B) / ciphertext
 *                           - 序号为 7 的倍数（7、14、21）时，把标签最后一个字节的末位翻转
 *   data/expected.json    生成期已知的明文与期望状态，供 Node 测试与浏览器自检比对
 *
 * 输出确定性：种子 PRNG 生成 IV，GCM 对相同 (key, iv, plaintext) 结果确定，
 * 因此重复运行 `node scripts/generate-fixtures.mjs` 得到字节一致的文件；
 * `--check` 只比对不写入，供 verify.sh / CI 校验样例未被改动。
 */

import { writeFile, readFile } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
import path from 'node:path';
import { webcrypto } from 'node:crypto';

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

/** 固定的合成样本密钥（绝非真实凭据；仅用于本地题面验证）。各 16 字节 = 32 hex 字符。 */
export const SAMPLE_KEYS = [
  {
    version: 1,
    label: 'v1 旧钥（轮换前）',
    encoding: 'hex',
    rawKeyHex: '2f7c9a41e83b6d05c1f2a94e7d8b3601',
  },
  {
    version: 2,
    label: 'v2 新钥（轮换后）',
    encoding: 'hex',
    rawKeyHex: '9c31e7b40a5d6f2813c8e04a7b9d25f6',
  },
];

/** 21 条合成审稿摘要（虚构内容，仅用于功能验证）。 */
const SUMMARIES = [
  '建议补充第三季度的跨城市复现样本，否则结论的外推范围受限。',
  '图 3 的误差棒未标注置信水平，请统一改为 95% 置信区间。',
  '摘要中“显著提升”缺少效应量支撑，请补充具体数值与检验结果。',
  '文献 [12] 与本文方法差异较大，需说明未纳入对比的原因。',
  '实验部分缺少硬件与运行时版本信息，复现性不足，建议增加环境表。',
  '第 4 节对换钥过渡期的描述与交替收到的记录统计口径不一致，请核对。',
  '结论不应超出实验实际覆盖的两代密钥与本地静态部署场景。',
  '表 2 中两组样本量均为 128，正文却写成 126，请统一修正。',
  '建议增加消融实验，分别评估 IV 唯一性与认证标签校验的作用。',
  '相关工作对纯前端、本地解密与数据最小化的约束讨论不足，建议补威胁模型。',
  '公式 (5) 的版本下标排版有误，应与正文 v1/v2 的命名保持一致。',
  '匿名化说明不够明确，请在附录交代作者编号的生成与映射规则。',
  '数据采集跨度仅六周，建议在“局限性”中明确说明时间范围。',
  '参考文献格式不统一，[3] 缺少卷号与页码，请按目标期刊模板补齐。',
  '建议把损坏标签记录的处理流程写成伪代码，便于实现与核验逐项对照。',
  '引言第二段逻辑跳跃，建议补充从协作批注到密封存储的过渡论述。',
  '性能章节只报告了平均值，建议补充 P95 解密耗时与密钥导入次数。',
  '附录中的密钥是固定合成样例，请添加显著声明，避免被误当作真实凭据。',
  '讨论部分对本地静态服务适用边界的表述准确，可保留。',
  '图 1 中“标签校验”箭头方向与文字描述相反，请修正流程图。',
  '整体结构完整，修改上述问题后可进入二审；请逐条回复审稿意见。',
];

/** mulberry32 确定性伪随机数发生器。 */
function mulberry32(seed) {
  let a = seed >>> 0;
  return function next() {
    a |= 0;
    a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

function bytesToBase64(bytes) {
  return Buffer.from(bytes).toString('base64');
}

function hexToBytes(hex) {
  return Uint8Array.from(hex.match(/.{2}/g).map((pair) => Number.parseInt(pair, 16)));
}

async function encryptEnvelope({ cryptoKey, iv, plaintext, subtle }) {
  const plainBytes = new TextEncoder().encode(JSON.stringify(plaintext));
  const sealed = new Uint8Array(
    await subtle.encrypt({ name: 'AES-GCM', iv, tagLength: 128 }, cryptoKey, plainBytes),
  );
  // WebCrypto 输出为 ciphertext || tag(16)。题面要求信封显式携带认证标签，故拆分。
  const ciphertext = sealed.slice(0, sealed.length - 16);
  const tag = sealed.slice(sealed.length - 16);
  return { ciphertext, tag };
}

/**
 * 构建完整数据集（不写盘）。测试可直接调用以构造更大的边界/性能数据集。
 * @param {object} [options]
 * @param {number} [options.count=21] 记录条数（默认与题面样例一致的 21 条）
 * @param {number} [options.seed=20261211] 确定性种子
 * @param {number} [options.corruptEvery=7] 每隔 N 条翻转一次标签末位
 * @param {Array} [options.keys=SAMPLE_KEYS] 两代密钥定义
 */
export async function buildDataset(options = {}) {
  const { count = 21, seed = 20261211, corruptEvery = 7, keys = SAMPLE_KEYS } = options;
  const subtle = webcrypto.subtle;
  const random = mulberry32(seed);
  const ivSeen = new Set();

  // 生成器侧同样按版本各导入一次加密密钥。
  const cryptoKeys = new Map();
  for (const keyEntry of keys) {
    cryptoKeys.set(
      keyEntry.version,
      await subtle.importKey(
        'raw',
        hexToBytes(keyEntry.rawKeyHex),
        { name: 'AES-GCM' },
        false,
        ['encrypt'],
      ),
    );
  }

  const records = [];
  const expectedRecords = [];
  const corruptSeqs = [];

  for (let i = 1; i <= count; i += 1) {
    const seq = i;
    // 同一页交替收到旧版/新版：奇数序号 -> v1，偶数序号 -> v2。
    const versionEntry = keys[(i - 1) % keys.length];
    const ver = versionEntry.version;

    // 唯一 12 字节 IV：前 4 字节放序号计数器，后 8 字节由确定性 PRNG 填充。
    const iv = new Uint8Array(12);
    new DataView(iv.buffer).setUint32(0, seq, false);
    for (let j = 4; j < 12; j += 1) iv[j] = Math.floor(random() * 256);
    const ivKey = bytesToBase64(iv);
    if (ivSeen.has(ivKey)) throw new Error(`IV 唯一性检查失败：seq=${seq}`);
    ivSeen.add(ivKey);

    const authorNo = `AUTH-${String(seq).padStart(3, '0')}`;
    const summary = SUMMARIES[(seq - 1) % SUMMARIES.length];
    const plaintext = { authorNo, summary };

    const { ciphertext, tag } = await encryptEnvelope({
      cryptoKey: cryptoKeys.get(ver),
      iv,
      plaintext,
      subtle,
    });

    const corrupted = corruptEvery > 0 && seq % corruptEvery === 0;
    if (corrupted) {
      // 题面规则：翻转标签末位（标签最后一个字节的最低位）。
      tag[tag.length - 1] ^= 0x01;
      corruptSeqs.push(seq);
    }

    records.push({
      seq,
      envelope: {
        ver,
        iv: ivKey,
        tag: bytesToBase64(tag),
        ciphertext: bytesToBase64(ciphertext),
      },
    });

    expectedRecords.push({
      seq,
      ver,
      authorNo,
      summary,
      expect: corrupted ? 'tag-corrupt' : 'ok',
    });
  }

  const keysDoc = {
    format: 'sealed-annotation-keys/v1',
    sample: true,
    warning: '以下为随题合成的固定样本密钥，仅用于本地功能验证，不是任何真实凭据。',
    algorithm: 'AES-128-GCM',
    keyBytes: 16,
    keys,
  };

  const annotations = {
    format: 'sealed-annotations/v1',
    sample: true,
    description:
      '合成题面样例：两代 16 字节 AES-128-GCM 密钥；每条消息使用唯一 12 字节 IV；' +
      `每隔 ${corruptEvery} 条（序号 ${corruptSeqs.join('、')}）翻转标签末位。`,
    keyVersions: keys.map((k) => k.version),
    corruptRule: { every: corruptEvery, position: 'tag-last-byte-lowest-bit', corruptSeqs },
    records,
  };

  const expected = {
    format: 'sealed-annotations-expected/v1',
    sample: true,
    corruptSeqs,
    records: expectedRecords,
  };

  return { keysDoc, annotations, expected };
}

export async function writeGeneratedFiles() {
  const { keysDoc, annotations, expected } = await buildDataset();
  await writeFile(path.join(ROOT, 'data', 'keys.json'), `${JSON.stringify(keysDoc, null, 2)}\n`, 'utf8');
  await writeFile(
    path.join(ROOT, 'data', 'annotations.json'),
    `${JSON.stringify(annotations, null, 2)}\n`,
    'utf8',
  );
  await writeFile(path.join(ROOT, 'data', 'expected.json'), `${JSON.stringify(expected, null, 2)}\n`, 'utf8');
  console.log(
    `[generate-fixtures] wrote data/keys.json, data/annotations.json, data/expected.json ` +
      `(${annotations.records.length} records, corrupt seqs: ${annotations.corruptRule.corruptSeqs.join(', ')})`,
  );
}

async function checkGeneratedFiles() {
  const { keysDoc, annotations, expected } = await buildDataset();
  const files = [
    ['data/keys.json', keysDoc],
    ['data/annotations.json', annotations],
    ['data/expected.json', expected],
  ];
  let drift = false;
  for (const [rel, value] of files) {
    const actual = await readFile(path.join(ROOT, rel), 'utf8').catch(() => null);
    const wanted = `${JSON.stringify(value, null, 2)}\n`;
    if (actual === null) {
      console.error(`[check] 缺少 ${rel}，请先运行 node scripts/generate-fixtures.mjs`);
      drift = true;
    } else if (actual !== wanted) {
      console.error(`[check] ${rel} 与生成器输出不一致，请重新运行生成器`);
      drift = true;
    } else {
      console.log(`[check] ${rel} 与确定性生成结果一致`);
    }
  }
  if (drift) process.exitCode = 1;
}

// 仅在直接作为脚本执行时写盘/校验；被测试 import 时只导出 buildDataset。
const invokedPath = process.argv[1] ? path.resolve(process.argv[1]) : '';
if (invokedPath === fileURLToPath(import.meta.url)) {
  if (process.argv.includes('--check')) {
    await checkGeneratedFiles();
  } else {
    await writeGeneratedFiles();
  }
}
