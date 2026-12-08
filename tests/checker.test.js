// tests/checker.test.js — 合成诊断检查器。
import { test, assertEqual } from "./harness.js";
import { checkBundle, MARKER } from "../src/checker.js";

test("定位标记的行列（1 基）", function () {
  const text = "clean line\n  call " + MARKER + "(1)\nend";
  const diags = checkBundle(text);
  assertEqual(diags.length, 1, "一条诊断");
  // "  call " 共 7 个字符，标记首字符在第 8 列
  assertEqual([diags[0].line, diags[0].column], [2, 8], "行列指向标记首字符");
  assertEqual(diags[0].severity, "error", "严重级别");
});

test("同一行多个标记各自成条", function () {
  // "__MISSING__" 长 11，第二个标记首字符下标 16 -> 第 17 列
  const text = MARKER + "() + " + MARKER + "()";
  const diags = checkBundle(text);
  assertEqual(diags.map(function (d) { return d.column; }), [1, 17], "两列");
});

test("干净文本无诊断", function () {
  assertEqual(checkBundle("a\nb\nc"), [], "应为空");
  assertEqual(checkBundle(""), [], "空文本");
});
