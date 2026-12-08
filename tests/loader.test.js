// tests/loader.test.js — 定位表懒加载：只在一段报错时最多打开一份定位表（核心回归）。
import { test, assert, assertEqual } from "./harness.js";
import { computeLayout } from "../src/locator.js";
import { createTableLoader, resolveDiagnostics } from "../src/loader.js";

// 布局：A=1..3，B=4，空行 5..6，C=7..10，空行 11，D=12..13
function makeManifest() {
  const units = new Map([
    ["A", "// unit: A\na2\na3"],
    ["B", "// unit: B"],
    ["C", "// unit: C\nc2\nc3\nc4"],
    ["D", "// unit: D\nd2"]
  ]);
  const { sections } = computeLayout(units, ["A", "B", "C", "D"], [0, 2, 1]);
  return { version: 1, file: "bundle.js", sections: sections };
}

function fakeLoader(calls) {
  return createTableLoader(async function (url) {
    calls.push(url);
    const unit = /maps\/(\w+)\.locmap\.json/.exec(url)[1];
    return { version: 1, unit: unit, sources: ["units/" + unit + ".unit.js"], columnOffset: 0,
      lines: ["// unit: " + unit, "x", "y", "z"] };
  });
}

test("只有一段报错时恰好打开一份定位表（回归：不得打开四份）", async function () {
  const calls = [];
  const loader = fakeLoader(calls);
  const diags = [
    { severity: "error", line: 8, column: 3, message: "m1" },
    { severity: "error", line: 10, column: 1, message: "m2" },
    { severity: "error", line: 7, column: 5, message: "m3" }
  ];
  const results = await resolveDiagnostics(makeManifest(), diags, loader);
  assertEqual(loader.openCount(), 1, "三条诊断都在 C 段，只能打开一份定位表");
  assertEqual(calls, ["maps/C.locmap.json"], "只请求 C 的定位表");
  assert(results.every(function (r) { return r.status === "ok" && r.unit === "C"; }), "全部归属 C");
  assertEqual(results.map(function (r) { return r.line; }), [2, 4, 1], "原始行号且顺序与输入一致");
});

test("两段报错打开两份，空行诊断不打开任何定位表", async function () {
  const calls = [];
  const loader = fakeLoader(calls);
  const diags = [
    { severity: "error", line: 4, column: 1, message: "in B" },
    { severity: "error", line: 5, column: 1, message: "in gap" },
    { severity: "error", line: 13, column: 2, message: "in D" }
  ];
  const results = await resolveDiagnostics(makeManifest(), diags, loader);
  assertEqual(loader.openCount(), 2, "B 与 D 各一份");
  assertEqual(results[0].unit, "B", "第 4 行 -> B");
  assert(results[1].status === "gap" && results[1].unit === null, "空行诊断标记为 gap");
  assertEqual(results[2].unit, "D", "第 13 行 -> D");
});

test("同一单元的重复诊断命中缓存，不重复打开", async function () {
  const loader = fakeLoader([]);
  const diags = [];
  for (let i = 0; i < 5; i += 1) diags.push({ severity: "error", line: 12, column: 1, message: "m" });
  await resolveDiagnostics(makeManifest(), diags, loader);
  assertEqual(loader.openCount(), 1, "5 条诊断同一单元仍只打开一次");
});

test("解析结果恢复单元名、原始行列与原文行", async function () {
  const loader = fakeLoader([]);
  const results = await resolveDiagnostics(makeManifest(),
    [{ severity: "error", line: 9, column: 7, message: "m" }], loader);
  const r = results[0];
  assert(r.unit === "C" && r.line === 3 && r.column === 7, "bundle 9:7 -> C 单元 3:7");
  assertEqual(r.sourceText, "y", "原文行取自 C 定位表第 3 行");
  assertEqual(r.source, "units/C.unit.js", "原始来源路径");
});
