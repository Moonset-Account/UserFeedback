import { test } from 'node:test';
import assert from 'node:assert/strict';
import { buildSnapshot, indexTree, resolveNodeName } from '../src/snapshot.mjs';

/** 取快照中每个控件的 [role, name] 二元组，便于断言。 */
function pairs(snapshot) {
  return snapshot.controls.map((c) => [c.role, c.name]);
}

test('同一隐藏标签被两个控件引用：一条引用链经过保密容器时两处各自取到正确名称，且编号连续无缺口', () => {
  const tree = {
    id: 'n1',
    role: 'window',
    name: '工作台',
    children: [
      // 普通隐藏标签：不输出，但可以被显式引用供名。
      { id: 'n2', hidden: true, text: '共享隐藏标签' },
      // 保密容器：整棵子树不输出、不供名。
      {
        id: 'n3',
        protected: true,
        children: [
          { id: 'n4', text: '保密内部文字' },
          // 隐藏标签被保密容器“再引用”，使经过此处的引用链穿过保密节点。
          { id: 'n5', references: ['n2'], text: '保密中转' },
        ],
      },
      // 控件 A：直接引用隐藏标签，应取到标签文字。
      { id: 'n6', role: 'button', references: ['n2'] },
      // 控件 B：先引用保密链 n5（不可用），再直接引用 n2（可用）。
      { id: 'n7', role: 'button', references: ['n5', 'n2'] },
      // 控件 C：只有经过保密容器的链，回退到自身名称。
      { id: 'n8', role: 'button', name: '自身按钮', references: ['n5'] },
      // 无 role 的结构容器，其下的控件仍要输出。
      {
        id: 'n9',
        children: [{ id: 'n10', role: 'checkbox', name: '记住选择' }],
      },
    ],
  };

  const snapshot = buildSnapshot(tree);

  assert.deepEqual(pairs(snapshot), [
    ['window', '工作台'],
    ['button', '共享隐藏标签'],
    ['button', '共享隐藏标签'],
    ['button', '自身按钮'],
    ['checkbox', '记住选择'],
  ]);

  // 原树编号 n2..n10 被裁剪后，快照编号必须连续且从 0 开始，没有缺口。
  assert.deepEqual(snapshot.controls.map((c) => c.index), [0, 1, 2, 3, 4]);

  // 输出只含 index/role/name 三个字段，不保留原树 id。
  for (const control of snapshot.controls) {
    assert.deepEqual(Object.keys(control).sort(), ['index', 'name', 'role']);
    assert.ok(!('id' in control));
  }

  // 保密文字绝不泄露到任何读出名称中。
  assert.ok(!JSON.stringify(snapshot).includes('保密内部文字'));
  assert.ok(!JSON.stringify(snapshot).includes('保密中转'));
  // 隐藏标签本身不作为控件输出。
  assert.ok(!snapshot.controls.some((c) => c.name === '共享隐藏标签' && c.role === undefined));
});

test('取名优先级：可用引用 > 自身名称 > 子树文字，引用按顺序取第一个可用项', () => {
  const tree = {
    id: 'root',
    role: 'group',
    children: [
      { id: 'labelA', hidden: true, text: '第一个引用' },
      { id: 'labelB', hidden: true, text: '第二个引用' },
      // 第一个引用可用：自身名称与子树文字都被覆盖。
      {
        id: 'b1',
        role: 'button',
        name: '自己的名字',
        references: ['labelA', 'labelB'],
        children: [{ id: 't1', text: '子树文字' }],
      },
      // 第一个引用悬空：跳过并使用第二个引用。
      { id: 'b2', role: 'button', references: ['missing', 'labelB'] },
      // 全部引用不可用：回退自身名称。
      { id: 'b3', role: 'button', name: '回退名称', references: ['missing'] },
      // 引用与自身名称都不可用：回退子树可见文字（多段按树顺序空格拼接）。
      {
        id: 'b4',
        role: 'button',
        references: ['missing'],
        children: [
          { id: 't2', text: '开头' },
          { id: 't3', text: '结尾' },
        ],
      },
      // 任何来源都没有：名称为空字符串，但控件仍可导航并输出。
      { id: 'b5', role: 'button' },
    ],
  };

  // 根容器没有名称与可用引用，按规则回退为整棵可见子树的拼接文字
  // （隐藏标签 labelA/labelB 不计入）。
  assert.deepEqual(pairs(buildSnapshot(tree)), [
    ['group', '子树文字 开头 结尾'],
    ['button', '第一个引用'],
    ['button', '第二个引用'],
    ['button', '回退名称'],
    ['button', '开头 结尾'],
    ['button', ''],
  ]);
});

test('引用成环：跳过回边，同节点其余引用与其他节点的引用照常生效', () => {
  const tree = {
    id: 'root',
    role: 'window',
    children: [
      // a <-> b 构成二环节点，二者自身都没有名称。
      { id: 'a', references: ['b'] },
      { id: 'b', references: ['a'] },
      // 控件引用环上节点 a：两条边都被识别为回边而跳过，回退自身名称。
      { id: 'c1', role: 'button', name: '回退按钮', references: ['a'] },
      // 自引用也是回边：跳过自身引用，回退自身名称。
      { id: 'c2', role: 'button', name: '自引用按钮', references: ['c2'] },
      // 链 a -> b -> good：good 不在当前解析链上，环只影响回边本身。
      // 重新构造一条能从环中“走出去”的链：d -> e -> d 成环，但 e 还有第二个可用引用。
      { id: 'good', hidden: true, text: '可达标签' },
      { id: 'd', references: ['e'] },
      { id: 'e', references: ['d', 'good'] },
      { id: 'c3', role: 'button', references: ['d'] },
    ],
  };

  assert.deepEqual(pairs(buildSnapshot(tree)), [
    ['window', ''],
    ['button', '回退按钮'],
    ['button', '自引用按钮'],
    ['button', '可达标签'],
  ]);
});

test('解析链中途经过保密节点时整条路径不可用，换一条不经过保密容器的引用仍可取到名称', () => {
  const tree = {
    id: 'root',
    role: 'window',
    children: [
      { id: 'secretLabel', hidden: true, text: '保密标签' },
      // 受保护中转节点：引用了一个普通隐藏标签，但自身在保密子树内。
      {
        id: 'vault',
        protected: true,
        references: ['secretLabel'],
        children: [{ id: 'vaultChild', text: '机密' }],
      },
      { id: 'openLabel', hidden: true, text: '公开标签' },
      // 第一条链经过保密节点 -> 不可用；第二条链正常 -> 取公开标签。
      { id: 'btn', role: 'button', references: ['vault', 'openLabel'] },
      // 只走保密链：引用结果为 null，回退子树文字；保密文字不得混入。
      {
        id: 'panel',
        role: 'group',
        references: ['vault'],
        children: [{ id: 'ptext', text: '面板文字' }],
      },
    ],
  };

  const snapshot = buildSnapshot(tree);
  assert.deepEqual(pairs(snapshot), [
    // 根窗口自身无名称，但可见子树里有“面板文字”，按子树文字回退。
    ['window', '面板文字'],
    ['button', '公开标签'],
    ['group', '面板文字'],
  ]);
  assert.ok(!JSON.stringify(snapshot).includes('保密标签'));
  assert.ok(!JSON.stringify(snapshot).includes('机密'));
});

test('子树文字只取可见且非保密的文字：隐藏分支与保密分支均被排除', () => {
  const tree = {
    id: 'root',
    role: 'group',
    children: [
      {
        id: 'card',
        role: 'button',
        children: [
          { id: 'vis1', text: '可见一' },
          { id: 'hid', hidden: true, text: '隐藏文字', children: [{ id: 'hc', text: '隐藏后代' }] },
          {
            id: 'sec',
            protected: true,
            text: '保密文字',
            children: [{ id: 'sc', text: '保密后代' }],
          },
          { id: 'vis2', text: '可见二' },
        ],
      },
    ],
  };

  assert.deepEqual(pairs(buildSnapshot(tree)), [
    ['group', '可见一 可见二'],
    ['button', '可见一 可见二'],
  ]);
});

test('被显式引用的隐藏节点可以继续通过自身引用链或自身名称供名', () => {
  const tree = {
    id: 'root',
    role: 'window',
    children: [
      // 隐藏节点自身有名称：引用它取自身名称，而非子树文字。
      { id: 'hidNamed', hidden: true, name: '隐藏控件名', text: '不应取到的文字' },
      { id: 'b1', role: 'button', references: ['hidNamed'] },
      // 隐藏节点再引用另一个隐藏标签：链式引用照常解析。
      { id: 'hidChain', hidden: true, references: ['finalLabel'] },
      { id: 'finalLabel', hidden: true, text: '最终标签' },
      { id: 'b2', role: 'button', references: ['hidChain'] },
    ],
  };

  assert.deepEqual(pairs(buildSnapshot(tree)), [
    ['window', ''],
    ['button', '隐藏控件名'],
    ['button', '最终标签'],
  ]);
});

test('空白名称、空白引用与无 children 的叶子节点均按不可用处理，不报错', () => {
  const tree = {
    id: 'root',
    role: 'window',
    name: '   ',
    references: [null, '', '   '],
    children: [
      { id: 'blankName', role: 'button', name: '   ' },
      { id: 'leaf', role: 'checkbox' },
      { id: 'textLeaf', role: 'link', text: '  链接文字  ' },
    ],
  };

  // 根窗口的空白名称与空白引用均不可用；可见子树只剩链接文字。
  assert.deepEqual(pairs(buildSnapshot(tree)), [
    ['window', '链接文字'],
    ['button', ''],
    ['checkbox', ''],
    ['link', '链接文字'],
  ]);
});

test('resolveNodeName 与 indexTree 公开 API 可单独使用，且每次解析互不污染环状态', () => {
  const tree = {
    id: 'r',
    role: 'group',
    children: [
      { id: 'x', references: ['y'] },
      { id: 'y', references: ['x'], name: 'Y 的名字' },
      { id: 'lab', hidden: true, text: '标签' },
    ],
  };
  const { nodes, inProtectedSubtree } = indexTree(tree);

  // x -> y：y 自身有名称，环回边 y -> x 被跳过，取 Y 的名字。
  assert.equal(resolveNodeName(nodes.get('x'), nodes, inProtectedSubtree), 'Y 的名字');
  // 直接解析 y：第一条引用 y -> x，x 再回到 y 时是回边，跳过，取自身名称。
  assert.equal(resolveNodeName(nodes.get('y'), nodes, inProtectedSubtree), 'Y 的名字');
  // 连续两次解析同一节点，结果稳定（路径状态不串用）。
  assert.equal(resolveNodeName(nodes.get('x'), nodes, inProtectedSubtree), 'Y 的名字');
  assert.equal(resolveNodeName(nodes.get('lab'), nodes, inProtectedSubtree), '标签');
});

test('非法输入：root 非对象、节点缺 id、id 重复时抛出明确错误', () => {
  assert.throws(() => buildSnapshot(null), TypeError);
  assert.throws(() => buildSnapshot({ children: [{ role: 'button' }] }), TypeError);
  assert.throws(
    () => buildSnapshot({ id: 'a', children: [{ id: 'a', role: 'button' }] }),
    /重复/,
  );
});
