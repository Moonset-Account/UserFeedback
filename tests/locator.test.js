// tests/locator.test.js — 布局与边界定位（含零空行相邻、段间空行、非法输入）。
import { test, assert, assertEqual } from "./harness.js";
import { computeLayout, resolvePosition, findSection, crossCheck } from "../src/locator.js";

// 合成单元：A(3 行) B(1 行) C(4 行) D(2 行)，空行数 [0, 2, 1]
// 布局：A=1..3，B=4（零空行紧邻 A），空行 5..6，C=7..10，空行 11，D=12..13
function makeLayout() {
  const units = new Map([
    ["A", "// unit: A\na2\na3"],
    ["B", "// unit: B"],
    ["C", "// unit: C\nc2\nc3\nc4"],
    ["D", "// unit: D\nd2"]
  ]);
  const { sections, bundleText } = computeLayout(units, ["A", "B", "C", "D"], [0, 2, 1]);
  return { manifest: { version: 1, file: "bundle.js", sections: sections }, bundleText: bundleText };
}

test("布局偏移与行数计算正确", function () {
  const { manifest, bundleText } = makeLayout();
  assertEqual(manifest.sections.map(function (s) { return [s.unit, s.offset.line, s.lineCount]; }),
    [["A", 1, 3], ["B", 4, 1], ["C", 7, 4], ["D", 12, 2]], "sections");
  assertEqual(bundleText.split("\n").length, 13, "bundle 总行数");
  assertEqual(bundleText.split("\n")[4], "", "第 5 行为空行");
  assertEqual(bundleText.split("\n")[10], "", "第 11 行为空行");
});

test("每段首行与末行归属本段（含零空行相邻边界）", function () {
  const { manifest } = makeLayout();
  assertEqual(resolvePosition(manifest, 1, 1).unit, "A", "A 首行");
  assertEqual(resolvePosition(manifest, 3, 1).line, 3, "A 末行 -> 原始第 3 行");
  const b = resolvePosition(manifest, 4, 1);
  assert(b.kind === "unit" && b.unit === "B" && b.line === 1, "零空行时第 4 行必须是 B 首行，不得落入 A");
  assertEqual(resolvePosition(manifest, 7, 1).unit, "C", "空行之后第 7 行必须是 C 首行，不得落入空行/前段");
  const cLast = resolvePosition(manifest, 10, 1);
  assert(cLast.unit === "C" && cLast.line === 4, "C 末行 -> 原始第 4 行，不得落入后段");
  assertEqual(resolvePosition(manifest, 13, 1).unit, "D", "D 末行");
});

test("段间空行与越界行不归属任何单元", function () {
  const { manifest } = makeLayout();
  assertEqual(resolvePosition(manifest, 5, 1).kind, "gap", "空行 5");
  assertEqual(resolvePosition(manifest, 6, 1).kind, "gap", "空行 6");
  assertEqual(resolvePosition(manifest, 11, 1).kind, "gap", "空行 11");
  assertEqual(resolvePosition(manifest, 14, 1).kind, "gap", "文件末尾之外");
  assertEqual(findSection(manifest, 100), null, "远超末尾");
});

test("非法输入防御性处理", function () {
  const { manifest } = makeLayout();
  assertEqual(resolvePosition(manifest, 0, 1).kind, "invalid", "第 0 行");
  assertEqual(resolvePosition(manifest, -3, 1).kind, "invalid", "负行号");
  assertEqual(resolvePosition(manifest, 1.5, 1).kind, "invalid", "非整数行");
  assertEqual(resolvePosition(manifest, 1, 0).kind, "invalid", "第 0 列");
  assertEqual(resolvePosition(manifest, NaN, 1).kind, "invalid", "NaN 行号");
});

test("列号恒等映射（offset.column 为 0）", function () {
  const { manifest } = makeLayout();
  assertEqual(resolvePosition(manifest, 8, 17).column, 17, "列保持不变");
});

test("manifest 映射与扫描真值逐行一致", function () {
  const { manifest, bundleText } = makeLayout();
  assertEqual(crossCheck(manifest, bundleText), [], "应无不一致");
});

test("改变段顺序与空行数后布局随之正确变化", function () {
  const units = new Map([
    ["A", "// unit: A\na2\na3"],
    ["B", "// unit: B"],
    ["C", "// unit: C\nc2\nc3\nc4"],
    ["D", "// unit: D\nd2"]
  ]);
  const { sections, bundleText } = computeLayout(units, ["D", "A", "C", "B"], [3, 0, 5]);
  // D=1..2，空行 3..5，A=6..8，C=9..12（零空行），空行 13..17，B=18
  assertEqual(sections.map(function (s) { return [s.unit, s.offset.line, s.lineCount]; }),
    [["D", 1, 2], ["A", 6, 3], ["C", 9, 4], ["B", 18, 1]], "重排后 sections");
  const manifest = { sections: sections };
  const cFirst = resolvePosition(manifest, 9, 1);
  assert(cFirst.unit === "C" && cFirst.line === 1, "零空行时第 9 行必须是 C 首行，不得落入 A");
  assertEqual(resolvePosition(manifest, 17, 1).kind, "gap", "第 17 行为空行");
  assertEqual(resolvePosition(manifest, 18, 1).unit, "B", "第 18 行为 B 首行");
  assertEqual(crossCheck(manifest, bundleText), [], "重排后仍逐行一致");
});

test("构建参数校验（防御性）", function () {
  const units = new Map([["A", "// unit: A"]]);
  let threw = 0;
  try { computeLayout(units, ["A", "B"], [0]); } catch (e) { threw += 1; }
  try { computeLayout(units, ["A"], [0]); } catch (e) { threw += 1; }
  try { computeLayout(units, ["A"], [-1]); } catch (e) { threw += 1; }
  try { computeLayout(new Map([["A", "// unit: A\n\nx"]]), ["A"], []); } catch (e) { threw += 1; }
  assertEqual(threw, 4, "未知单元/gaps 长度错/负 gap/单元内空行 均应抛错");
});
