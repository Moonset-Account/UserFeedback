import test from "node:test";
import assert from "node:assert/strict";
import {
  createExcerpt,
  createExcerptWithAudit,
  PLACEHOLDER,
  ELLIPSIS,
} from "../index.mjs";

test("基本：单个命中 + 前后文，坐标按码点相对于摘录", () => {
  const r = createExcerpt({
    text: "hello world foo",
    hits: [{ start: 6, end: 11 }],
    context: 2,
  });
  assert.equal(r.text, "o world f");
  assert.deepEqual(r.highlights, [{ start: 2, end: 7 }]);
});

test("受限段：相接的段合并为一个固定占位符", () => {
  const r = createExcerpt({
    text: "abcdefgh",
    restricted: [
      { start: 1, end: 3 },
      { start: 3, end: 5 },
    ],
    hits: [{ start: 5, end: 8 }],
    context: 100,
  });
  assert.equal(r.text, `a${PLACEHOLDER}fgh`);
  assert.deepEqual(r.highlights, [{ start: 2, end: 5 }]);
});

test("受限段：相交的段合并为一个占位符", () => {
  const r = createExcerpt({
    text: "abcdefgh",
    restricted: [
      { start: 1, end: 4 },
      { start: 2, end: 5 },
    ],
    hits: [{ start: 5, end: 8 }],
    context: 100,
  });
  assert.equal(r.text, `a${PLACEHOLDER}fgh`);
});

test("受限段：不相接的段各自成为占位符", () => {
  const r = createExcerpt({
    text: "abcdefgh",
    restricted: [
      { start: 1, end: 2 },
      { start: 4, end: 5 },
    ],
    hits: [{ start: 5, end: 8 }],
    context: 100,
  });
  assert.equal(r.text, `a${PLACEHOLDER}cd${PLACEHOLDER}fgh`);
});

test("命中与受限段相交即整段撤去高亮，未碰到的保留", () => {
  const text = "hello secret world"; // secret = [6,12)
  const restricted = [{ start: 6, end: 12 }];
  const good = { start: 0, end: 5 }; // "hello"
  const cases = [
    [{ start: 6, end: 12 }], // 与受限段重合
    [{ start: 5, end: 13 }], // 覆盖受限段
    [{ start: 8, end: 10 }], // 落在受限段内部
    [{ start: 10, end: 15 }], // 部分相交
  ];
  for (const bad of cases) {
    const r = createExcerpt({ text, restricted, hits: [good, ...bad], context: 0 });
    assert.equal(r.text, "hello");
    assert.deepEqual(r.highlights, [{ start: 0, end: 5 }]);
  }
});

test("命中仅与受限段边界相接（端点相等）不算碰到，高亮保留", () => {
  const text = "hello secret world"; // secret = [6,12)
  const restricted = [{ start: 6, end: 12 }];
  const left = createExcerpt({ text, restricted, hits: [{ start: 3, end: 6 }], context: 0 });
  assert.equal(left.text, "lo ");
  assert.deepEqual(left.highlights, [{ start: 0, end: 3 }]);
  const right = createExcerpt({ text, restricted, hits: [{ start: 12, end: 15 }], context: 0 });
  assert.equal(right.text, " wo");
  assert.deepEqual(right.highlights, [{ start: 0, end: 3 }]);
});

test("前后文预算在公开文本上计算（占位符算 1 码点，而非原段长度）", () => {
  const r = createExcerpt({
    text: "abXYZcd hit here",
    restricted: [{ start: 2, end: 5 }], // "XYZ" -> 1 个占位符
    hits: [{ start: 8, end: 11 }], // "hit"
    context: 3,
  });
  // 公开文本 "ab█cd hit here"，命中公开坐标 [6,9)，窗口 [3,12)
  assert.equal(r.text, "cd hit he");
  assert.deepEqual(r.highlights, [{ start: 3, end: 6 }]);
});

test("重叠/相接的命中只显示一次，合并为单个高亮", () => {
  const r = createExcerpt({
    text: "abcdefghij",
    hits: [
      { start: 1, end: 5 },
      { start: 3, end: 7 },
      { start: 2, end: 4 },
    ],
    context: 0,
  });
  assert.equal(r.text, "bcdefg");
  assert.deepEqual(r.highlights, [{ start: 0, end: 6 }]);
});

test("不相交的窗口以省略号连接，高亮坐标相对于连接后的摘录", () => {
  const r = createExcerpt({
    text: "aa bb cc",
    hits: [
      { start: 0, end: 2 },
      { start: 6, end: 8 },
    ],
    context: 0,
  });
  assert.equal(r.text, `aa${ELLIPSIS}cc`);
  assert.deepEqual(r.highlights, [
    { start: 0, end: 2 },
    { start: 3, end: 5 },
  ]);
});

test("保密性：两份原文仅在受限段内部不同（长度与文字），公开结果逐项相等", () => {
  const a = createExcerpt({
    text: "abcSECRETxyz",
    restricted: [{ start: 3, end: 9 }],
    hits: [{ start: 9, end: 12 }],
    context: 1,
  });
  const b = createExcerpt({
    text: "abcXXxyz",
    restricted: [{ start: 3, end: 5 }],
    hits: [{ start: 5, end: 8 }],
    context: 1,
  });
  assert.deepEqual(a, b);
  assert.equal(a.text, `${PLACEHOLDER}xyz`);
  assert.deepEqual(a.highlights, [{ start: 1, end: 4 }]);
});

test("保密性：受限段内的隐藏命中不影响公开结果（隐藏命中数不泄漏）", () => {
  const base = {
    text: "abcSECRETxyz",
    restricted: [{ start: 3, end: 9 }],
    context: 1,
  };
  const without = createExcerpt({ ...base, hits: [{ start: 9, end: 12 }] });
  const withHidden = createExcerpt({
    ...base,
    hits: [
      { start: 9, end: 12 },
      { start: 3, end: 9 },
      { start: 4, end: 8 },
    ],
  });
  assert.deepEqual(withHidden, without);
});

test("公开接口不携带原偏移、敏感段长度或隐藏命中数", () => {
  const r = createExcerpt({
    text: "abcSECRETxyz",
    restricted: [{ start: 3, end: 9 }],
    hits: [
      { start: 3, end: 9 }, // 隐藏命中
      { start: 9, end: 12 },
    ],
    context: 1,
  });
  assert.deepEqual(Object.keys(r).sort(), ["highlights", "text"]);
  for (const h of r.highlights) {
    assert.deepEqual(Object.keys(h).sort(), ["end", "start"]);
  }
  // 公开坐标上界不超过摘录长度，无法反推原文偏移
  for (const h of r.highlights) {
    assert.ok(h.end <= Array.from(r.text).length);
  }
});

test("审核映射：公开字符可追溯回原文码点索引，占位符映射到段起始", () => {
  const { excerpt, audit } = createExcerptWithAudit({
    text: "abXYZcd",
    restricted: [{ start: 2, end: 5 }],
    hits: [{ start: 0, end: 2 }],
    context: 3,
  });
  assert.equal(excerpt.text, `ab${PLACEHOLDER}cd`);
  assert.deepEqual(audit.map, [0, 1, 2, 5, 6]);
  assert.deepEqual(audit.segments, [
    { publicStart: 2, publicEnd: 3, originalStart: 2, originalEnd: 5 },
  ]);
});

test("审核映射：省略号连接符映射为 null", () => {
  const { excerpt, audit } = createExcerptWithAudit({
    text: "aa bb cc",
    hits: [
      { start: 0, end: 2 },
      { start: 6, end: 8 },
    ],
    context: 0,
  });
  assert.equal(excerpt.text, `aa${ELLIPSIS}cc`);
  assert.deepEqual(audit.map, [0, 1, null, 6, 7]);
});

test("Unicode：偏移按码点计数，代理对（emoji）算 1 个码点", () => {
  const r = createExcerpt({
    text: "a😀b😀c",
    restricted: [{ start: 1, end: 2 }], // 第一个 emoji
    hits: [{ start: 3, end: 4 }], // 第二个 emoji
    context: 0,
  });
  assert.equal(r.text, "😀");
  assert.deepEqual(r.highlights, [{ start: 0, end: 1 }]);
  // 高亮坐标是码点坐标，不是 UTF-16 码元坐标
  assert.equal(r.highlights[0].end, 1);
  assert.equal(r.text.length, 2);
});

test("边界：无命中 / 空文本 / 零长命中 -> 空摘录", () => {
  assert.deepEqual(createExcerpt({ text: "hello", hits: [], context: 3 }), {
    text: "",
    highlights: [],
  });
  assert.deepEqual(createExcerpt({ text: "", hits: [], context: 0 }), {
    text: "",
    highlights: [],
  });
  assert.deepEqual(
    createExcerpt({ text: "hello", hits: [{ start: 2, end: 2 }], context: 3 }),
    { text: "", highlights: [] }
  );
});

test("边界：受限段覆盖全文时所有命中被撤去，摘录为空", () => {
  const r = createExcerpt({
    text: "abc",
    restricted: [{ start: 0, end: 3 }],
    hits: [{ start: 0, end: 3 }],
    context: 2,
  });
  assert.deepEqual(r, { text: "", highlights: [] });
});

test("边界：前后文超出文本范围时钳制到文本边界", () => {
  const r = createExcerpt({
    text: "abc",
    hits: [{ start: 0, end: 1 }],
    context: 100,
  });
  assert.equal(r.text, "abc");
  assert.deepEqual(r.highlights, [{ start: 0, end: 1 }]);
});

test("边界：零长受限段被忽略", () => {
  const r = createExcerpt({
    text: "abc",
    restricted: [{ start: 1, end: 1 }],
    hits: [{ start: 0, end: 3 }],
    context: 0,
  });
  assert.equal(r.text, "abc");
  assert.deepEqual(r.highlights, [{ start: 0, end: 3 }]);
});

test("校验：非法输入抛出异常", () => {
  assert.throws(() => createExcerpt({ text: 1 }), TypeError);
  assert.throws(() => createExcerpt({ text: "abc", context: -1 }), RangeError);
  assert.throws(() => createExcerpt({ text: "abc", context: 1.5 }), RangeError);
  assert.throws(
    () => createExcerpt({ text: "abc", hits: [{ start: 2, end: 1 }] }),
    RangeError
  );
  assert.throws(
    () => createExcerpt({ text: "abc", hits: [{ start: 0, end: 4 }] }),
    RangeError
  );
  assert.throws(
    () => createExcerpt({ text: "abc", restricted: [{ start: -1, end: 2 }] }),
    RangeError
  );
  assert.throws(
    () => createExcerpt({ text: "abc", hits: [{ start: 0.5, end: 2 }] }),
    TypeError
  );
});
