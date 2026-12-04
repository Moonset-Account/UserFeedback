// lib/builder.mjs
//
// 按产物指纹驱动的增量构建器。
//
// 核心模型：
//   - 一张动作依赖图：动作(act) 声明若干命名输出产物(out)，输入边精确到
//     上游的单个产物；输入可标记为 required / optional。
//   - 外部源输入(src)：由注入的 sourceProvider 提供内容，源内容变化会让
//     引用它的动作整体重跑。
//   - 每次 build() 按拓扑序执行：
//       * 动作的任一输入快照(源或上游产物的指纹/缺失状态)变化 -> 重跑；
//       * 重跑后逐产物比对指纹，只有内容变化/新增/消失的产物会让其
//         消费者重跑；输入未变的动作直接跳过(up-to-date)。
//       * 可选输出消失 -> 向下游传播 missing；必需输入消失 -> 该动作
//         及所属分支停止(skipped)。
//       * 只有整次动作成功且全部必需输出齐全才提交指纹；失败动作的
//         部分产物全部丢弃，并被标记 pending，下次构建强制重跑。
//
// 纯 ESM，零依赖，仅使用 Node 内置能力(crypto)。

import { createHash } from 'node:crypto';

/**
 * 计算产物/源内容的指纹。
 * 字符串按 UTF-8 编码；Buffer/Uint8Array 按原始字节。
 * @param {string|Uint8Array} content
 * @returns {string} 形如 `sha256:<hex>`
 */
export function fingerprint(content) {
  const hash = createHash('sha256');
  if (content instanceof Uint8Array) {
    hash.update(content);
  } else if (typeof content === 'string') {
    hash.update(content, 'utf8');
  } else {
    throw new TypeError(
      `fingerprint(): 内容必须是 string 或 Uint8Array，收到 ${typeof content}`,
    );
  }
  return `sha256:${hash.digest('hex')}`;
}

/**
 * 校验并规范化依赖图，返回内部使用的动作表。
 * 同时做拓扑排序（Kahn），存在环时抛出错误。
 */
function prepareGraph(graph) {
  if (!graph || typeof graph !== 'object' || !Array.isArray(graph.actions)) {
    throw new TypeError('graph.actions 必须是动作定义数组');
  }

  const actions = new Map();

  for (const raw of graph.actions) {
    if (!raw || typeof raw !== 'object' || typeof raw.name !== 'string' || raw.name === '') {
      throw new TypeError('每个动作必须拥有非空字符串 name');
    }
    if (actions.has(raw.name)) {
      throw new Error(`动作名重复: ${raw.name}`);
    }

    const outputs = new Map(); // name -> { required }
    for (const out of raw.outputs ?? []) {
      const name = typeof out === 'string' ? out : out?.name;
      if (typeof name !== 'string' || name === '') {
        throw new Error(`动作 ${raw.name} 存在非法输出声明`);
      }
      if (outputs.has(name)) {
        throw new Error(`动作 ${raw.name} 的输出声明重复: ${name}`);
      }
      outputs.set(name, { required: typeof out === 'string' ? true : out.required !== false });
    }

    const inputs = [];
    for (const inp of raw.inputs ?? []) {
      if (!inp || typeof inp !== 'object') {
        throw new Error(`动作 ${raw.name} 存在非法输入声明`);
      }
      const kind = inp.kind ?? 'action';
      if (kind !== 'action' && kind !== 'source') {
        throw new Error(`动作 ${raw.name} 的输入 kind 只能是 'action' 或 'source'`);
      }
      if (kind === 'action') {
        if (typeof inp.from !== 'string' || typeof inp.output !== 'string') {
          throw new Error(`动作 ${raw.name} 的动作输入必须声明 from 与 output`);
        }
      } else if (typeof inp.from !== 'string') {
        throw new Error(`动作 ${raw.name} 的源输入必须声明 from`);
      }
      inputs.push({
        kind,
        from: inp.from,
        output: inp.output ?? null,
        as: inp.as ?? (kind === 'action' ? `${inp.from}.${inp.output}` : inp.from),
        required: inp.required !== false,
      });
    }

    actions.set(raw.name, { name: raw.name, outputs, inputs, indegree: 0, deps: new Set() });
  }

  // 引用完整性检查
  for (const act of actions.values()) {
    for (const inp of act.inputs) {
      if (inp.kind === 'action') {
        const upstream = actions.get(inp.from);
        if (!upstream) {
          throw new Error(`动作 ${act.name} 引用了不存在的上游动作: ${inp.from}`);
        }
        if (!upstream.outputs.has(inp.output)) {
          throw new Error(
            `动作 ${act.name} 引用了 ${inp.from} 未声明的产物: ${inp.output}`,
          );
        }
        if (!act.deps.has(inp.from)) {
          act.deps.add(inp.from);
        }
      }
    }
  }

  // 拓扑排序（确定性：同层按名字排序，便于复现与测试）
  for (const act of actions.values()) {
    act.indegree = act.deps.size;
  }
  const indegree = new Map([...actions].map(([n, a]) => [n, a.indegree]));
  const dependents = new Map([...actions.keys()].map((n) => [n, new Set()]));
  for (const act of actions.values()) {
    for (const dep of act.deps) dependents.get(dep).add(act.name);
  }

  const ready = [...indegree.entries()]
    .filter(([, d]) => d === 0)
    .map(([n]) => n)
    .sort();
  const order = [];
  while (ready.length > 0) {
    const name = ready.shift();
    order.push(name);
    for (const child of [...dependents.get(name)].sort()) {
      const d = indegree.get(child) - 1;
      indegree.set(child, d);
      if (d === 0) {
        // 保持有序插入
        const idx = ready.findIndex((n) => n > child);
        if (idx === -1) ready.push(child);
        else ready.splice(idx, 0, child);
      }
    }
  }

  if (order.length !== actions.size) {
    const stuck = [...indegree.entries()].filter(([, d]) => d > 0).map(([n]) => n);
    throw new Error(`依赖图存在环，无法拓扑排序，涉及动作: ${stuck.join(', ')}`);
  }

  return { actions, order };
}

/** 比较两个输入快照条目；missing 是一种独立状态。 */
function sameEntry(a, b) {
  if (a == null || b == null) return a == null && b == null;
  return a.missing === b.missing && a.fingerprint === b.fingerprint;
}

export class IncrementalBuilder {
  /**
   * @param {object} options
   * @param {object} options.graph                 动作依赖图
   * @param {(action, ctx) => (object|Promise<object>)} options.execute
   *        注入的执行函数：接收动作定义与执行上下文，返回 `{ 输出名: 内容 }`
   *        （可选输出可直接缺键）。抛错表示动作失败。
   * @param {(name) => (string|Uint8Array|null|undefined|Promise<...>)} [options.sourceProvider]
   *        外部源内容提供者；返回 null/undefined 表示该源当前缺失。
   * @param {object} [options.initialState]        可由 serialize() 得到的历史状态
   * @param {(content) => string} [options.hasher] 自定义指纹函数（默认 sha256）
   */
  constructor({ graph, execute, sourceProvider, initialState, hasher } = {}) {
    if (typeof execute !== 'function') {
      throw new TypeError('IncrementalBuilder 需要注入 execute 执行函数');
    }
    const { actions, order } = prepareGraph(graph);
    this.actions = actions;
    this.order = order;
    this.execute = execute;
    this.sourceProvider = typeof sourceProvider === 'function' ? sourceProvider : null;
    this.hash = hasher ?? fingerprint;

    // state: actionName -> { pending, inputs: Map<as, entry>, outputs: Map<out, entry> }
    // entry: { fingerprint, content } 或 { missing: true }
    this.state = new Map();
    if (initialState) this.#loadState(initialState);
  }

  /**
   * 执行一次增量构建。
   * @param {object} [opts]
   * @param {(action, ctx) => ...} [opts.execute] 仅本次构建覆盖默认执行函数
   * @returns {Promise<object>} 构建报告
   */
  async build({ execute } = {}) {
    const runExecute = execute ?? this.execute;
    const report = {
      ran: [],
      skipped: [], // 输入未变、命中缓存的动作
      stopped: [], // 必需输入缺失而停止的动作（含其分支）
      failed: [], // 本次执行抛错的动作
      changes: {}, // actionName -> { added:[], modified:[], removed:[] }
      outputs: {}, // actionName -> { out: {fingerprint} | {missing:true} } 本次最终视图
    };

    // 本次构建视图：成功/命中的动作输出以最新内容为准，失败动作全部视为缺失
    const current = new Map();
    // 本次源内容解析结果
    const sourceView = new Map();

    for (const name of this.order) {
      const act = this.actions.get(name);
      const prior = this.state.get(name);

      // 1. 解析输入
      const inputSnapshot = new Map();
      let requiredMissing = null;

      for (const inp of act.inputs) {
        let entry;
        if (inp.kind === 'source') {
          if (!sourceView.has(inp.from)) {
            let content;
            try {
              content = this.sourceProvider ? await this.sourceProvider(inp.from) : null;
            } catch (err) {
              throw new Error(`源 ${inp.from} 的提供者抛出错误: ${err?.message ?? err}`);
            }
            if (content == null) {
              sourceView.set(inp.from, { missing: true });
            } else {
              sourceView.set(inp.from, { fingerprint: this.hash(content), content });
            }
          }
          entry = sourceView.get(inp.from);
        } else {
          const upView = current.get(inp.from);
          if (!upView || !upView.has(inp.output)) {
            entry = { missing: true };
          } else {
            entry = upView.get(inp.output);
          }
        }

        inputSnapshot.set(inp.as, entry);
        if (entry.missing && inp.required && requiredMissing === null) {
          requiredMissing = inp;
        }
      }

      // 2. 必需输入缺失 -> 分支停止（不执行、不提交任何状态）
      if (requiredMissing) {
        report.stopped.push({
          action: name,
          reason: `必需输入缺失: ${requiredMissing.kind === 'source' ? requiredMissing.from : `${requiredMissing.from}.${requiredMissing.output}`}`,
        });
        continue;
      }

      // 3. 判断是否需要重跑：
      //    a) 从未成功过 / 上次失败留下 pending 标记
      //    b) 任一输入快照与上次成功时不同（含 missing 状态变化）
      let dirty = !prior || prior.pending === true;
      if (!dirty) {
        for (const [as, entry] of inputSnapshot) {
          if (!sameEntry(prior.inputs.get(as), entry)) {
            dirty = true;
            break;
          }
        }
      }

      // 4. up-to-date：沿用上一次成功的输出（含其中的可选缺失）
      if (!dirty) {
        report.skipped.push(name);
        const view = new Map();
        for (const [out, entry] of prior.outputs) view.set(out, entry);
        current.set(name, view);
        continue;
      }

      // 5. 执行动作
      const ctx = this.#makeContext(act, inputSnapshot);
      let result;
      try {
        result = await runExecute(act, ctx);
      } catch (err) {
        // 失败：部分产物全部丢弃；标记 pending，下次强制重跑
        report.failed.push({ action: name, error: err instanceof Error ? err : new Error(String(err)) });
        this.#markPending(name, inputSnapshot);
        current.set(name, new Map()); // 本次视图：所有产物缺失
        continue;
      }

      if (result == null || typeof result !== 'object' || Array.isArray(result)) {
        const err = new Error(`动作 ${name} 的执行函数必须返回输出对象 { 输出名: 内容 }`);
        report.failed.push({ action: name, error: err });
        this.#markPending(name, inputSnapshot);
        current.set(name, new Map());
        continue;
      }

      // 6. 校验输出声明并计算指纹
      const outputMap = new Map();
      let badOutput = null;
      for (const key of Object.keys(result)) {
        if (!act.outputs.has(key)) {
          badOutput = key;
          break;
        }
        if (result[key] == null) continue; // 显式空值按"本次未产出"处理
        outputMap.set(key, { fingerprint: this.hash(result[key]), content: result[key] });
      }

      let failed = false;
      if (badOutput !== null) {
        report.failed.push({
          action: name,
          error: new Error(`动作 ${name} 返回了未声明的产物: ${badOutput}`),
        });
        failed = true;
      } else {
        for (const [out, decl] of act.outputs) {
          if (decl.required && !outputMap.has(out)) {
            report.failed.push({
              action: name,
              error: new Error(`动作 ${name} 缺少必需产物: ${out}`),
            });
            failed = true;
            break;
          }
        }
      }

      if (failed) {
        this.#markPending(name, inputSnapshot);
        current.set(name, new Map());
        continue;
      }

      // 7. 成功：逐产物比对，记录变化（与上次成功状态比；首次运行全部算 added）
      const changes = { added: [], modified: [], removed: [] };
      const oldOutputs = prior?.outputs ?? new Map();
      for (const [out, entry] of outputMap) {
        const old = oldOutputs.get(out);
        if (!old || old.missing) changes.added.push(out);
        else if (old.fingerprint !== entry.fingerprint) changes.modified.push(out);
      }
      for (const out of oldOutputs.keys()) {
        // 只统计当前图仍声明的产物；图里已删除的输出不再属于本动作
        if (act.outputs.has(out) && !outputMap.has(out)) changes.removed.push(out);
      }
      report.changes[name] = changes;
      report.ran.push(name);

      // 8. 只有整次成功才提交指纹集
      this.state.set(name, { pending: false, inputs: inputSnapshot, outputs: outputMap });
      current.set(name, outputMap);
    }

    // 汇总本次最终产物视图
    for (const name of this.order) {
      const act = this.actions.get(name);
      const view = current.get(name);
      const out = {};
      for (const outName of act.outputs.keys()) {
        const entry = view?.get(outName);
        out[outName] = entry ? { fingerprint: entry.fingerprint } : { missing: true };
      }
      report.outputs[name] = out;
    }

    report.ok = report.failed.length === 0 && report.stopped.length === 0;
    return report;
  }

  /** 供测试/调试核对：某动作上次成功提交的输入快照（只读副本）。 */
  getInputSnapshot(actionName) {
    const rec = this.state.get(actionName);
    if (!rec) return null;
    return new Map([...rec.inputs].map(([k, v]) => [k, { ...v }]));
  }

  /** 某动作是否因上次失败而等待强制重跑。 */
  isPending(actionName) {
    return this.state.get(actionName)?.pending === true;
  }

  #makeContext(act, inputSnapshot) {
    const inputs = {};
    for (const [as, entry] of inputSnapshot) {
      inputs[as] = entry.missing ? null : entry.content;
    }
    return {
      inputs,
      // 便捷访问：按 "动作.产物" 取内容，缺失为 null
      input(key) {
        return inputs[key] ?? null;
      },
    };
  }

  #markPending(name, inputSnapshot) {
    // 保留上次成功输出作为历史指纹，但 pending 强制下次重跑；
    // 本次构建的 current 视图已将其全部置为缺失。
    const prior = this.state.get(name);
    this.state.set(name, {
      pending: true,
      inputs: inputSnapshot,
      outputs: prior?.outputs ?? new Map(),
    });
  }

  /** 序列化为可 JSON 持久化的纯对象（内容以字符串形式保存）。 */
  serialize() {
    const actions = {};
    for (const [name, rec] of this.state) {
      const inputs = {};
      for (const [as, e] of rec.inputs) {
        inputs[as] = e.missing ? { missing: true } : { fingerprint: e.fingerprint, content: bufferToJson(e.content) };
      }
      const outputs = {};
      for (const [out, e] of rec.outputs) {
        outputs[out] = e.missing ? { missing: true } : { fingerprint: e.fingerprint, content: bufferToJson(e.content) };
      }
      actions[name] = { pending: rec.pending, inputs, outputs };
    }
    return { version: 1, actions };
  }

  #loadState(saved) {
    if (!saved || saved.version !== 1 || typeof saved.actions !== 'object') {
      throw new TypeError('initialState 格式无法识别（需要 serialize() 产生的 version 1 状态）');
    }
    for (const [name, rec] of Object.entries(saved.actions)) {
      if (!this.actions.has(name)) continue; // 图中已删除的动作直接忽略
      const inputs = new Map();
      const outputs = new Map();
      for (const [as, e] of Object.entries(rec.inputs ?? {})) {
        inputs.set(as, e.missing ? { missing: true } : { fingerprint: e.fingerprint, content: jsonToBuffer(e.content) });
      }
      for (const [out, e] of Object.entries(rec.outputs ?? {})) {
        outputs.set(out, e.missing ? { missing: true } : { fingerprint: e.fingerprint, content: jsonToBuffer(e.content) });
      }
      this.state.set(name, { pending: rec.pending === true, inputs, outputs });
    }
  }
}

function bufferToJson(content) {
  if (content instanceof Uint8Array) return { __binary__: true, base64: Buffer.from(content).toString('base64') };
  return content;
}

function jsonToBuffer(value) {
  if (value && typeof value === 'object' && value.__binary__ === true) {
    return Buffer.from(value.base64, 'base64');
  }
  return value;
}
