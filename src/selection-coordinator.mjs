// selection-coordinator.mjs
// 竞态安全的句子选择协调器。
// 每次 select 都会拿到一个单调递增的 token；完成回执只有在 token 仍为
// 最新时才会被确认（confirm），乱序到达的旧回执被静默丢弃，因此读者
// 能看到、能读到的始终是最后选中的句子。

export class SelectionCoordinator {
  #token = 0;
  #onCommit;

  constructor({ onCommit } = {}) {
    this.#onCommit = onCommit;
    /** 最近一次选择（尚未确认也算） */
    this.latest = null;
    /** 最近一次被回执确认的选择 */
    this.committed = null;
    /** 确认提交次数，测试用 */
    this.commitCount = 0;
  }

  /**
   * 登记一次选择。
   * @param {*} value 任意句子对象
   * @returns {{token:number, selected:object, confirm:() => boolean, isCurrent:() => boolean}}
   */
  select(value) {
    const token = ++this.#token;
    const selected = { token, value };
    this.latest = selected;
    let settled = false;

    return {
      token,
      selected,
      /** 回执到达时调用；仅最新 token 返回 true 并触发 onCommit */
      confirm: () => {
        if (settled) return false; // 回执只允许确认一次
        settled = true;
        if (token !== this.#token) return false; // 旧句回执：丢弃
        this.committed = selected;
        this.commitCount += 1;
        this.#onCommit?.(selected);
        return true;
      },
      isCurrent: () => token === this.#token,
    };
  }
}
