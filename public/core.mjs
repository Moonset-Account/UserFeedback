/**
 * 印版站 · 发布物校验核心
 *
 * 该模块同时被浏览器页面与 Node 测试导入，保证“页面里跑的校验”与“测试里跑的校验”
 * 是同一份实现。
 *
 * 发布物模型：
 *   - 每个修订号固定由两个不可拆散的块组成：版式块 4096 字节 + 校验块 4096 字节。
 *   - 校验块内嵌版式块的 SHA-256，跨代拼装必然被拒。
 */

export const BLOCK_BYTES = 4096;

const HEX = Array.from({ length: 256 }, (_, i) => i.toString(16).padStart(2, '0'));

function toBytes(value) {
  if (value instanceof Uint8Array) return value;
  if (value instanceof ArrayBuffer) return new Uint8Array(value);
  if (ArrayBuffer.isView(value)) {
    return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
  }
  return null;
}

export async function sha256Hex(value) {
  const view = toBytes(value);
  if (!view) throw new TypeError('块必须是字节数组');
  const digest = await globalThis.crypto.subtle.digest('SHA-256', view);
  const bytes = new Uint8Array(digest);
  let out = '';
  for (const byte of bytes) out += HEX[byte];
  return out;
}

function decodeBlock(view) {
  const text = new TextDecoder('utf-8', { fatal: true }).decode(view);
  const trimmed = text.replace(/[\s\0]+$/u, '');
  const value = JSON.parse(trimmed);
  if (!value || typeof value !== 'object' || Array.isArray(value)) {
    throw new Error('块内容不是 JSON 对象');
  }
  return value;
}

/**
 * 校验一对发布物。
 *
 * @param {object} input
 * @param {Uint8Array} input.layoutBytes 版式块原始字节
 * @param {Uint8Array} input.verifyBytes 校验块原始字节
 * @param {string} input.entryRev 本页入口给出的修订号（唯一可信来源）
 * @param {object|null} input.catalogEntry 发布清单中该修订号的登记信息
 * @returns {Promise<{ok:boolean, errors:Array<{code:string,message:string}>, rev?:string,
 *   generation?:number, layout?:object, verify?:object,
 *   layoutSha256?:string, verifySha256?:string, entryRev:string}>}
 */
export async function verifyPair({ layoutBytes, verifyBytes, entryRev, catalogEntry = null }) {
  const errors = [];
  const fail = (code, message) => errors.push({ code, message });

  const layoutView = toBytes(layoutBytes);
  const verifyView = toBytes(verifyBytes);

  if (!layoutView || layoutView.length !== BLOCK_BYTES) {
    fail('LAYOUT_SIZE', `版式块必须为 ${BLOCK_BYTES} 字节`);
  }
  if (!verifyView || verifyView.length !== BLOCK_BYTES) {
    fail('VERIFY_SIZE', `校验块必须为 ${BLOCK_BYTES} 字节`);
  }
  if (errors.length > 0) {
    return { ok: false, errors, entryRev };
  }

  let layout;
  let verify;
  try {
    layout = decodeBlock(layoutView);
  } catch (error) {
    fail('LAYOUT_JSON', `版式块无法解析: ${error.message}`);
  }
  try {
    verify = decodeBlock(verifyView);
  } catch (error) {
    fail('VERIFY_JSON', `校验块无法解析: ${error.message}`);
  }
  if (errors.length > 0) {
    return { ok: false, errors, entryRev, layout, verify };
  }

  if (layout.kind !== 'layout') fail('LAYOUT_KIND', '版式块类型不是 layout');
  if (verify.kind !== 'verify') fail('VERIFY_KIND', '校验块类型不是 verify');

  if (typeof layout.rev !== 'string' || layout.rev.length === 0) {
    fail('LAYOUT_REV', '版式块缺少修订号');
  } else if (layout.rev !== entryRev) {
    fail('ENTRY_REV_MISMATCH', `版式块修订号 ${layout.rev} 与本页入口 ${entryRev} 不一致`);
  }
  if (typeof verify.rev !== 'string' || verify.rev.length === 0) {
    fail('VERIFY_REV', '校验块缺少修订号');
  } else if (verify.rev !== layout.rev) {
    fail('PAIR_REV_MISMATCH', `校验块修订号 ${verify.rev} 与版式块 ${layout.rev} 不一致`);
  }

  if (typeof verify.layoutId !== 'string' || verify.layoutId !== layout.layoutId) {
    fail('PAIR_LAYOUT_ID_MISMATCH', '校验块未锚定同一版式编号');
  }
  if (verify.generation !== layout.generation) {
    fail('PAIR_GENERATION_MISMATCH', '版式块与校验块代次不一致');
  }
  if (!Number.isInteger(layout.generation) || layout.generation < 1) {
    fail('LAYOUT_GENERATION', '版式块代次非法');
  }
  if (verify.layoutBytes !== BLOCK_BYTES) {
    fail('PAIR_LAYOUT_BYTES_MISMATCH', `校验块声明的版式块长度不是 ${BLOCK_BYTES}`);
  }

  if (!Array.isArray(layout.cells) || layout.cells.length !== 3) {
    fail('LAYOUT_SCHEMA', '版式块必须包含 3 个版式单元');
  } else if (
    layout.cells.some(
      (cell) =>
        !cell ||
        typeof cell !== 'object' ||
        typeof cell.slot !== 'string' ||
        typeof cell.ink !== 'string',
    )
  ) {
    fail('LAYOUT_SCHEMA', '版式单元字段非法');
  }

  if (catalogEntry) {
    if (
      Number.isInteger(catalogEntry.generation) &&
      catalogEntry.generation !== layout.generation
    ) {
      fail('CATALOG_GENERATION_MISMATCH', '发布清单登记的代次与版式块不一致');
    }
  }

  const layoutSha256 = await sha256Hex(layoutView);
  const verifySha256 = await sha256Hex(verifyView);

  if (
    typeof verify.layoutSha256 !== 'string' ||
    verify.layoutSha256.toLowerCase() !== layoutSha256
  ) {
    fail('LAYOUT_HASH_MISMATCH', '校验块内嵌的版式块摘要不匹配');
  }
  if (catalogEntry && typeof catalogEntry.layoutSha256 === 'string') {
    if (catalogEntry.layoutSha256.toLowerCase() !== layoutSha256) {
      fail('CATALOG_LAYOUT_HASH_MISMATCH', '发布清单登记的版式块摘要不匹配');
    }
  }
  if (catalogEntry && typeof catalogEntry.verifySha256 === 'string') {
    if (catalogEntry.verifySha256.toLowerCase() !== verifySha256) {
      fail('CATALOG_VERIFY_HASH_MISMATCH', '发布清单登记的校验块摘要不匹配');
    }
  }

  const ok = errors.length === 0;
  return {
    ok,
    errors,
    entryRev,
    rev: ok ? layout.rev : undefined,
    generation: ok ? layout.generation : undefined,
    layout,
    verify,
    layoutSha256,
    verifySha256,
  };
}
