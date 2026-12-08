// 全部为本地合成输入，不含任何真实来源数据。

// 样例一：32 条正序清单，每四条隐藏一项（第 4、8、…、32 条为内部条目）。
export function sample32() {
  const items = [];
  for (let i = 1; i <= 32; i += 1) {
    const internal = i % 4 === 0;
    items.push({
      text: `可见条目 ${i} 的条文文字`,
      ...(internal ? { internal: true, text: `内部条目 ${i}（审核后删除，不得出现在公开 DOM）` } : {}),
    });
  }
  return { start: 1, reversed: false, items };
}

// 样例二：45 条倒序清单（起始值 45），同样每四条隐藏一项（原第 4、8、…、44 条）。
export function sampleReverse45() {
  const items = [];
  for (let i = 1; i <= 45; i += 1) {
    const internal = i % 4 === 0;
    items.push({
      text: `倒序可见条目 ${i}`,
      ...(internal ? { internal: true, text: `倒序内部条目 ${i}（禁止公开）` } : {}),
    });
  }
  return { start: 45, reversed: true, items };
}

// 样例三：嵌套清单，子层独立编号（子层 start=10、正序；另一个子层倒序 start=3）。
export function nestedSample() {
  return {
    start: 1,
    reversed: false,
    items: [
      { text: '外层第一条' },
      {
        text: '外层第二条（含子清单）',
        children: [
          { text: '子层 A-1' },
          { text: '子层 A-2', internal: true },
          { text: '子层 A-3' },
        ],
        start: 10,
      },
      { internal: true, text: '外层第三条（内部，整棵子树一并删除）', children: [
        { text: '不应出现的内部子条文' },
      ] },
      {
        text: '外层第四条（含倒序子清单）',
        reversed: true,
        start: 3,
        children: [
          { text: '倒序子层 B-1' },
          { text: '倒序子层 B-2' },
        ],
      },
      { text: '外层第五条' },
    ],
  };
}

// 样例四：中途重置条号（第 3 条重置为 50）。
export function resetSample() {
  return {
    start: 1,
    items: [
      { text: '重置前第一条' },
      { text: '重置前第二条' },
      { text: '重置条（法定编号跳到 50）', reset: 50 },
      { text: '重置后第一条（51）' },
      { internal: true, text: '内部条目（占位 52）' },
      { text: '重置后第二条（53）' },
    ],
  };
}

// 样例五：边界与畸形输入（防御性数据最小化验证专用）。
export function defensiveSamples() {
  return [
    { label: '空清单', input: {}, expectedVisible: 0 },
    { label: '全部内部', input: { items: [{ text: 'a', internal: true }, { text: 'b', internal: true }] }, expectedVisible: 0 },
    { label: '畸形条目被丢弃', input: { items: [null, 42, 'x', [], { text: '唯一有效条目' }] }, expectedVisible: 1 },
    {
      label: '重置后接倒序',
      input: {
        reversed: true,
        start: 20,
        items: [
          { text: '倒序第一条 20' },
          { text: '倒序第二条 19' },
          { text: '重置为 5 后继续倒序', reset: 5 },
          { text: '应为 4' },
          { text: '应为 3' },
        ],
      },
      expectedVisible: 5,
    },
  ];
}

// 样例六：标记注入尝试（公开 DOM 必须按纯文本转义，不得变成可执行标记）。
export function injectionSample() {
  return {
    items: [
      { text: '正常条文' },
      { text: '<img src=x onerror="window.__xssFired=true">' },
      { text: '<script>window.__xssFired=true</script>' },
      { text: '<b onclick="window.__xssFired=true">加粗文字</b>' },
    ],
  };
}

// 性能合成输入：count 条、约每四条一项内部，可选嵌套。
export function largeList(count, withNested = false) {
  const items = [];
  for (let i = 1; i <= count; i += 1) {
    const internal = i % 4 === 0;
    const item = { text: `性能合成条目 ${i}`, ...(internal ? { internal: true } : {}) };
    if (withNested && i % 7 === 0) {
      item.children = [
        { text: `嵌套 ${i}-1` },
        { text: `嵌套 ${i}-2`, internal: true },
        { text: `嵌套 ${i}-3` },
      ];
    }
    items.push(item);
  }
  return { start: 1, reversed: false, items };
}
