/*!
 * 合成测试夹具：混合权限文档 + 16 个确定性场景 × 正向/逆向 = 32 组用例。
 * 全部数据为本地合成，不含任何真实用户信息。
 *
 * 场景设计（非折叠选区均为跨段，对应“一段中间选到下一段中间”）：
 *   每个场景声明 headPad/tailPad（相对所属段边界的半段长度，UTF-16 码元），
 *   朴素“整段复制”相对实际获准选区的超额量恰为 headPad+tailPad。
 *   13×9 + 10 + 12 = 139（每个方向），两个方向合计 278，与题面一致。
 */
(function (root, factory) {
  const api = factory(typeof module !== 'undefined' ? module.exports : undefined);
  if (typeof module === 'object' && module.exports) {
    module.exports = api;
  } else {
    root.ClipGuardFixture = api;
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const INTERNAL_ID_PATTERN = /nid-\d{4}/;

  // ---- run 规格助手 ----
  function P(text) { return { text: text, visibility: 'public' }; }
  function V(text) { return { text: text, visibility: 'private' }; }
  // 段间结构换行：公开字符，任何实现都应按选区交集保留
  function NL() { return { text: '\n', visibility: 'public', kind: 'nl' }; }

  let seq = 0;
  function nextNid() {
    seq += 1;
    return 'nid-' + String(seq).padStart(4, '0');
  }

  /**
   * 由段规格构造文档：
   * blocksSpec: 数组，每项 { visibility?: 'public'|'private', runs: RunSpec[] }
   * 段内 run 按顺序拼接，段之间插入公开换行 run。
   */
  function buildDoc(blocksSpec) {
    seq = 0;
    const runs = [];
    const blockRanges = [];
    let cursor = 0;

    blocksSpec.forEach(function (block, bi) {
      const blockStart = cursor;
      const blockRuns = [];
      block.runs.forEach(function (spec) {
        const nid = nextNid();
        const isPrivate = block.visibility === 'private' || spec.visibility === 'private';
        // 私有 run 的内部编号与节点 nid 同源：文本未自带 nid 时自动注入，
        // 自带时替换为权威 nid，保证“节点属性编号 === 文本编号”不漂移。
        let text = spec.text;
        if (isPrivate) {
          text = INTERNAL_ID_PATTERN.test(text)
            ? text.replace(INTERNAL_ID_PATTERN, nid)
            : nid + ' ' + text;
        }
        const run = {
          id: 'run-' + String(runs.length + 1),
          nid: nid,
          blockId: 'block-' + (bi + 1),
          text: text,
          visibility: isPrivate ? 'private' : 'public',
          kind: spec.kind || 'text'
        };
        runs.push(run);
        blockRuns.push(run);
        cursor += run.text.length;
      });
      const blockTextEnd = cursor;
      if (bi < blocksSpec.length - 1) {
        const nl = {
          id: 'run-' + String(runs.length + 1),
          nid: nextNid(),
          blockId: 'block-' + (bi + 1),
          text: '\n',
          visibility: 'public',
          kind: 'nl'
        };
        runs.push(nl);
        cursor += 1;
      }
      blockRanges.push({
        blockId: 'block-' + (bi + 1),
        start: blockStart,
        end: cursor,                 // 含段尾换行（最后一段无换行）
        textEnd: blockTextEnd,
        runs: blockRuns
      });
    });

    // 夹具自检：公开 run 不得内嵌内部编号（编号只允许出现在私有 run 文本/节点属性中）
    runs.forEach(function (r) {
      if (r.visibility === 'public' && INTERNAL_ID_PATTERN.test(r.text)) {
        throw new Error('夹具构造错误：公开 run 含内部编号 ' + r.id);
      }
    });

    return {
      runs: runs,
      blockRanges: blockRanges,
      length: cursor,
      fullText: runs.map(function (r) { return r.text; }).join('')
    };
  }

  // 段内纯文本位置（不含段间换行）
  function blockBase(doc, blockIndex) {
    return doc.blockRanges[blockIndex].start;
  }
  function runOffsetInBlock(doc, blockIndex, runIndexInBlock) {
    const range = doc.blockRanges[blockIndex];
    let off = 0;
    for (let i = 0; i < runIndexInBlock; i++) off += range.runs[i].text.length;
    return off;
  }

  function resolve(doc, spec) {
    if (typeof spec === 'number') return spec;
    const base = blockBase(doc, spec.block);
    if (Object.prototype.hasOwnProperty.call(spec, 'offset')) {
      if (spec.run !== undefined) {
        return base + runOffsetInBlock(doc, spec.block, spec.run) + spec.offset;
      }
      return base + spec.offset;
    }
    if (Object.prototype.hasOwnProperty.call(spec, 'fromEnd')) {
      if (spec.run !== undefined) {
        const r = doc.blockRanges[spec.block].runs[spec.run];
        return base + runOffsetInBlock(doc, spec.block, spec.run) + r.text.length - spec.fromEnd;
      }
      return doc.blockRanges[spec.block].textEnd - spec.fromEnd;
    }
    throw new Error('无法解析的位置规格: ' + JSON.stringify(spec));
  }

  function ownerRun(doc, pos) {
    for (let i = 0; i < doc.runs.length; i++) {
      const r = doc.runs[i];
      if (pos >= r.start && pos < r.end) return r;
    }
    return null;
  }

  // ---- 16 个场景（head/tail 为声明的半段超额量）----
  const SCENARIOS = [
    {
      id: 'S01', name: '私有节点位于选区正中', head: 4, tail: 5,
      blocks: function () {
        return [
          { runs: [P('公开的第一段文字，包含'), V('（nid-0099 机密批注）'), P('可见的普通内容')] },
          { runs: [P('第二段同样是可公开阅读的常规文字内容')] }
        ];
      },
      start: { block: 0, offset: 4 },
      end: { block: 1, fromEnd: 5 },
      check: function (doc, s, e) {
        const mid = ownerRun(doc, Math.floor((s + e) / 2));
        return mid && mid.visibility === 'private';
      }
    },
    {
      id: 'S02', name: '公开段内嵌内部编号私有片段', head: 5, tail: 4,
      blocks: function () {
        return [
          { runs: [P('项目周报公开段落开头部分'), V('（nid-0101 内部工号 8842）'), P('继续公开的文字说明')] },
          { runs: [P('下一段公开结论与跟进事项摘要')] }
        ];
      },
      start: { block: 0, offset: 5 },
      end: { block: 1, fromEnd: 4 }
    },
    {
      id: 'S03', name: '首尾边界落在可见空格上', head: 3, tail: 6,
      blocks: function () {
        return [
          { runs: [P('公开 文字 带空格的首段内容示例')] },
          { runs: [P('第二段也保留 可见空格 的文字内容')] }
        ];
      },
      start: { block: 0, offset: 3 }, // 索引 3 为空格
      end: { block: 1, fromEnd: 6 },
      check: function (doc, s) {
        return doc.fullText.charAt(s) === ' ';
      }
    },
    {
      id: 'S04', name: '起点恰在段边界（跨段）', head: 0, tail: 9,
      blocks: function () {
        return [
          { runs: [P('整段都在选区之前的公开文字内容')] },
          { runs: [P('本段从段首开始被选中并延续到下一段')] },
          { runs: [P('末段公开文字，选区在本段中间结束')] }
        ];
      },
      start: { block: 1, offset: 0 },
      end: { block: 2, fromEnd: 9 }
    },
    {
      id: 'S05', name: '末段含私有 run，终点位于其后', head: 7, tail: 2,
      blocks: function () {
        return [
          { runs: [P('首段公开文字用于制造半段起点场景')] },
          { runs: [P('末段公开前半'), V('nid-0202 密级标识'), P('公开结尾文字')] }
        ];
      },
      start: { block: 0, offset: 7 },
      end: { block: 1, fromEnd: 2 }
    },
    {
      id: 'S06', name: '完全私有段夹在公开段之间', head: 2, tail: 7,
      blocks: function () {
        return [
          { runs: [P('首段公开文字，选区从这里的中间开始')] },
          { visibility: 'private', runs: [V('nid-0303 整段机密：未公开收购方案与估值')] },
          { runs: [P('末段公开文字，选区在这一段的中间结束')] }
        ];
      },
      start: { block: 0, offset: 2 },
      end: { block: 2, fromEnd: 7 },
      check: function (doc, s, e) {
        const priv = doc.blockRanges[1];
        return priv.start > s && priv.end < e;
      }
    },
    {
      id: 'S07', name: '选区起止于私有 run 边缘', head: 5, tail: 4,
      blocks: function () {
        return [
          { runs: [P('公开前缀文字'), V('nid-0404 机密片段'), P('公开后缀文字内容')] },
          { runs: [P('下一段的公开文字内容，结尾部分在此')] }
        ];
      },
      start: { block: 0, run: 2, offset: 0 }, // 紧贴私有 run 之后
      end: { block: 1, fromEnd: 4 }
    },
    {
      id: 'S08', name: '跨三段的多块选区', head: 4, tail: 5,
      blocks: function () {
        return [
          { runs: [P('第一段公开内容从中间位置开始复制')] },
          { runs: [P('第二段整段位于选区内部的公开文字')] },
          { runs: [P('第三段公开内容在中间位置结束复制')] }
        ];
      },
      start: { block: 0, offset: 4 },
      end: { block: 2, fromEnd: 5 }
    },
    {
      id: 'S09', name: '换行 run 被完整选入', head: 3, tail: 6,
      blocks: function () {
        return [
          { runs: [P('首段公开文字内容，换行应保留')] },
          { runs: [P('次段公开文字内容，同样包含换行')] },
          { runs: [P('末段公开文字内容用于结束选区')] }
        ];
      },
      start: { block: 0, offset: 3 },
      end: { block: 2, fromEnd: 6 },
      check: function (doc, s, e, guardOut) {
        return guardOut.indexOf('\n') !== -1;
      }
    },
    {
      id: 'S10', name: '含 emoji 星型字符（代理对安全）', head: 6, tail: 3,
      blocks: function () {
        return [
          { runs: [P('首段公开文字😀🎉 含表情符号的内容')] },
          { runs: [P('次段公开文字🚀 结尾部分留在选区之外')] }
        ];
      },
      start: { block: 0, offset: 6 },
      end: { block: 1, fromEnd: 3 },
      check: function (doc, s, e, guardOut) {
        // 不得出现孤立代理；emoji 要么完整保留要么完整排除（纯码元扫描，兼容旧引擎）
        for (let i = 0; i < guardOut.length; i++) {
          const c = guardOut.charCodeAt(i);
          if (c >= 0xD800 && c <= 0xDBFF) {
            const n = guardOut.charCodeAt(i + 1);
            if (!(n >= 0xDC00 && n <= 0xDFFF)) return false;
          } else if (c >= 0xDC00 && c <= 0xDFFF) {
            const p = guardOut.charCodeAt(i - 1);
            if (!(p >= 0xD800 && p <= 0xDBFF)) return false;
          }
        }
        return true;
      }
    },
    {
      id: 'S11', name: '多私有 run 交错排列', head: 5, tail: 4,
      blocks: function () {
        return [
          { runs: [P('公开甲'), V('nid-0505 机密甲'), P('公开乙'), V('nid-0606 机密乙'), P('公开丙结尾')] },
          { runs: [P('第二段公开文字内容用于承接选区')] }
        ];
      },
      start: { block: 0, offset: 5 },
      end: { block: 1, fromEnd: 4 }
    },
    {
      id: 'S12', name: '纯公开文本基线场景', head: 4, tail: 5,
      blocks: function () {
        return [
          { runs: [P('第一段完全公开的普通文字内容示例')] },
          { runs: [P('第二段同样完全公开的普通文字内容')] }
        ];
      },
      start: { block: 0, offset: 4 },
      end: { block: 1, fromEnd: 5 }
    },
    {
      id: 'S13', name: '空格与换行混合保留', head: 2, tail: 7,
      blocks: function () {
        return [
          { runs: [P('  带前导空格的首段公开文字内容')] },
          { runs: [P('中间段 含空格 的公开文字内容示例')] },
          { runs: [P('末段公开文字内容，结尾部分不复制')] }
        ];
      },
      start: { block: 0, offset: 2 },
      end: { block: 2, fromEnd: 7 },
      check: function (doc, s, e, guardOut) {
        return guardOut.indexOf(' ') !== -1 && guardOut.indexOf('\n') !== -1;
      }
    },
    {
      id: 'S14', name: '五段长文档选区', head: 4, tail: 6, // 合计 10
      blocks: function () {
        return [
          { runs: [P('长文档第一段公开文字，从中间开始选')] },
          { runs: [P('长文档第二段公开文字，整段位于选区内')] },
          { runs: [P('长文档第三段公开文字，整段位于选区内')] },
          { runs: [V('nid-0707 机密段：未公开人事调整名单')] },
          { runs: [P('长文档第五段公开文字，在中间结束选择')] }
        ];
      },
      start: { block: 0, offset: 4 },
      end: { block: 4, fromEnd: 6 }
    },
    {
      id: 'S15', name: '多个连续完全私有段', head: 6, tail: 6, // 合计 12
      blocks: function () {
        return [
          { runs: [P('首段公开文字内容，选区从中间位置开始')] },
          { visibility: 'private', runs: [V('nid-0808 机密段一：未公开财务数据')] },
          { visibility: 'private', runs: [V('nid-0909 机密段二：未公开客户名单')] },
          { runs: [P('末段公开文字内容，选区在中间位置结束')] }
        ];
      },
      start: { block: 0, offset: 6 },
      end: { block: 3, fromEnd: 6 },
      check: function (doc, s, e, guardOut) {
        return guardOut.indexOf('nid-') === -1 && guardOut.indexOf('机密') === -1;
      }
    },
    {
      id: 'S16', name: '折叠选区（边界条件：零长度）', head: 0, tail: 0, collapsed: true,
      blocks: function () {
        return [
          { runs: [P('首段公开文字内容，折叠点位于这一段')] },
          { runs: [P('第二段公开文字内容，不会被复制出去')] }
        ];
      },
      start: { block: 0, offset: 8 },
      end: { block: 0, offset: 8 }
    }
  ];

  function buildScenarioDoc(scenario) {
    const doc = buildDoc(scenario.blocks());
    const s = resolve(doc, scenario.start);
    const e = scenario.collapsed ? s : resolve(doc, scenario.end);
    // 构造自检：声明的半段超额量必须与实际位置一致
    if (!scenario.collapsed) {
      const startBlock = doc.blockRanges[scenario.start.block];
      const endBlock = doc.blockRanges[scenario.end.block];
      const headPad = s - startBlock.start;
      const tailPad = endBlock.textEnd - e;
      if (headPad !== scenario.head || tailPad !== scenario.tail) {
        throw new Error(scenario.id + ' 半段量不一致: 期望 ' + scenario.head + '/' +
          scenario.tail + ' 实际 ' + headPad + '/' + tailPad);
      }
      if (scenario.start.block === scenario.end.block) {
        throw new Error(scenario.id + ' 非折叠场景必须跨段');
      }
    }
    return { doc: doc, start: s, end: e };
  }

  // 32 组用例：16 场景 × forward / backward
  function buildCases() {
    const cases = [];
    SCENARIOS.forEach(function (sc) {
      ['forward', 'backward'].forEach(function (dir) {
        const built = buildScenarioDoc(sc);
        const anchor = dir === 'forward' ? built.start : built.end;
        const focus = dir === 'forward' ? built.end : built.start;
        cases.push({
          caseId: sc.id + '-' + (dir === 'forward' ? 'F' : 'R'),
          scenarioId: sc.id,
          name: sc.name,
          direction: dir,
          doc: built.doc,
          start: built.start,
          end: built.end,
          anchor: anchor,
          focus: focus,
          headPad: sc.head,
          tailPad: sc.tail,
          collapsed: !!sc.collapsed,
          check: sc.check || null
        });
      });
    });
    return cases;
  }

  // 性能测试用大文档
  function buildLargeDoc(blockCount) {
    const blocks = [];
    let privSeq = 9000;
    for (let i = 0; i < blockCount; i++) {
      const runs = [
        P('第' + (i + 1) + '段公开文字，包含常规的可公开内容与编号说明。'),
        i % 3 === 0
          ? V('nid-' + (++privSeq) + ' 私有批注：本段包含未公开的内部备注信息。')
          : P('补充公开文字。'),
        P('段落收尾的公开文字内容。')
      ];
      blocks.push({ runs: runs });
    }
    return buildDoc(blocks);
  }

  return {
    P: P, V: V, NL: NL,
    buildDoc: buildDoc,
    buildCases: buildCases,
    buildLargeDoc: buildLargeDoc,
    buildScenarioDoc: buildScenarioDoc,
    resolve: resolve,
    ownerRun: ownerRun,
    SCENARIOS: SCENARIOS,
    INTERNAL_ID_PATTERN: INTERNAL_ID_PATTERN
  };
});
