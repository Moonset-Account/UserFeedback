/**
 * 文档模型：一段正文被拆成多个行内文本节点。
 * 每次读取节点文本都会计入 visits，用于考核批量定位的节点访问预算。
 */
export class Document {
  constructor(segments) {
    if (!Array.isArray(segments) || segments.length === 0) {
      throw new TypeError('segments 必须是非空字符串数组');
    }
    for (const s of segments) {
      if (typeof s !== 'string') throw new TypeError('每个节点必须是字符串');
    }
    this._segments = segments.slice();
    this.visits = 0;
  }

  /** 正文文本节点总数（含空节点） */
  get nodeCount() {
    return this._segments.length;
  }

  /** 读取第 index 个节点的文本，计一次节点访问 */
  textOf(index) {
    if (!Number.isInteger(index) || index < 0 || index >= this._segments.length) {
      throw new RangeError(`节点下标越界: ${index}`);
    }
    this.visits++;
    return this._segments[index];
  }

  /** 在 index 处插入一个新节点（空节点插入场景的模拟） */
  insertNode(index, text = '') {
    if (!Number.isInteger(index) || index < 0 || index > this._segments.length) {
      throw new RangeError(`插入位置越界: ${index}`);
    }
    if (typeof text !== 'string') throw new TypeError('节点文本必须是字符串');
    this._segments.splice(index, 0, text);
  }

  resetVisits() {
    this.visits = 0;
  }
}
