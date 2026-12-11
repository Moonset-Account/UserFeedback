// 定位条目存储：
// - 内部缓存保留完整原始 sourceUrl；
// - 外发索引只投影出卷别/公开稿号/行/列四个字段；
// - 卷别 + 公开稿号 + 行 + 列构成唯一键。

import { buildLocationKey, toPublicManuscriptId } from "./minimizer.js";

function normalizePositiveInt(value, label) {
  if (typeof value === "number") {
    if (!Number.isInteger(value) || value < 1) {
      throw new Error(`${label}必须是 >= 1 的整数`);
    }
    return value;
  }
  if (typeof value === "string" && /^\d+$/.test(value.trim())) {
    const n = Number(value.trim());
    if (n < 1) throw new Error(`${label}必须是 >= 1 的整数`);
    return n;
  }
  throw new Error(`${label}必须是 >= 1 的整数`);
}

function normalizeVolume(value) {
  if (typeof value !== "string") throw new Error("卷别必须是非空字符串");
  const v = value.trim();
  if (!v) throw new Error("卷别不能为空");
  return v;
}

function normalizePublicId(value) {
  if (typeof value !== "string") throw new Error("公开稿号必须是非空字符串");
  const v = value.trim();
  if (!v) throw new Error("公开稿号不能为空");
  return v;
}

export class LocationStore {
  #entries = new Map();

  get size() {
    return this.#entries.size;
  }

  /** 收入一条排版机错误定位条目，返回内部记录（含完整原始 URL）。 */
  add({ volume, sourceUrl, row, column }) {
    const v = normalizeVolume(volume);
    if (typeof sourceUrl !== "string" || !sourceUrl.trim()) {
      throw new Error("sourceUrl 不能为空");
    }
    const r = normalizePositiveInt(row, "行");
    const c = normalizePositiveInt(column, "列");
    const publicId = toPublicManuscriptId(sourceUrl); // 非法路径在此抛错
    const key = buildLocationKey({ volume: v, publicId, row: r, column: c });
    if (this.#entries.has(key)) {
      throw new Error("重复条目：卷别 + 公开稿号 + 行列 已存在，拒绝写入");
    }
    const record = {
      volume: v,
      publicId,
      row: r,
      column: c,
      sourceUrl: sourceUrl.trim(),
    };
    this.#entries.set(key, record);
    return record;
  }

  /** 收件页唯一找回：卷别 + 公开稿号 + 行 + 列，找不到返回 null。 */
  find(volume, publicId, row, column) {
    const key = buildLocationKey({
      volume: normalizeVolume(volume),
      publicId: normalizePublicId(publicId),
      row: normalizePositiveInt(row, "行"),
      column: normalizePositiveInt(column, "列"),
    });
    return this.#entries.get(key) ?? null;
  }

  /** 内部缓存视图：完整原始地址保留在此，绝不外发。 */
  allInternal() {
    return [...this.#entries.values()];
  }

  /** 外发索引视图：仅四个最小字段，按稳定顺序排列。 */
  allPublic() {
    return this.allInternal()
      .map(({ volume, publicId, row, column }) => ({
        volume,
        publicId,
        row,
        column,
      }))
      .sort(
        (a, b) =>
          a.volume.localeCompare(b.volume) ||
          a.publicId.localeCompare(b.publicId) ||
          a.row - b.row ||
          a.column - b.column,
      );
  }

  toPublicJSON() {
    return JSON.stringify(this.allPublic(), null, 2);
  }

  toInternalJSON() {
    return JSON.stringify(this.allInternal(), null, 2);
  }

  volumes() {
    return [...new Set(this.allInternal().map((e) => e.volume))].sort();
  }

  publicIds() {
    return [...new Set(this.allInternal().map((e) => e.publicId))].sort();
  }
}
