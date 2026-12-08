// tools/verify.js — 无头核验：与浏览器完全相同的流水线（检查器 → 懒加载解析），
// 对每一个变体（不同段顺序 / 不同空行数）按同一要求核对：
//   1. manifest 映射与独立扫描真值逐行一致（含首行/末行边界）；
//   2. 每条诊断都恢复到正确的单元名与原始行列，原文行与 bundle 行一致；
//   3. 只有 gamma 报错时，打开的单元定位表恰好为 1 份（回归：不得打开 4 份）。
// 用法：node tools/verify.js   （自行构建到临时目录，不依赖 public/）

import { readFileSync, mkdtempSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { buildAll } from "./build.js";
import { checkBundle, MARKER } from "../src/checker.js";
import { resolvePosition, crossCheck, attributeByScan } from "../src/locator.js";
import { createTableLoader, resolveDiagnostics } from "../src/loader.js";

let failures = 0;
function check(cond, label) {
  if (cond) {
    console.log("  ok   " + label);
  } else {
    failures += 1;
    console.error("  FAIL " + label);
  }
}

export async function verifyVariant(dir, name) {
  console.log("变体 " + name);
  const bundleText = readFileSync(join(dir, "bundle.js"), "utf8").replace(/\n+$/, "");
  const manifest = JSON.parse(readFileSync(join(dir, "bundle.manifest.json"), "utf8"));
  const bundleLines = bundleText.split("\n");
  const totalLines = bundleLines.length;

  // 1. 全量逐行交叉核对（覆盖每段首行、末行与全部空行）
  const mismatches = crossCheck(manifest, bundleText);
  check(mismatches.length === 0,
    "manifest 映射与扫描真值逐行一致（不一致 " + mismatches.length + " 处）");

  // 2. 显式边界探针：每段首行/末行归属本段，段后空行归属 gap
  let boundaryOk = true;
  for (const s of manifest.sections) {
    const first = resolvePosition(manifest, s.offset.line, 1);
    const last = resolvePosition(manifest, s.offset.line + s.lineCount - 1, 1);
    if (first.kind !== "unit" || first.unit !== s.unit || first.line !== 1) boundaryOk = false;
    if (last.kind !== "unit" || last.unit !== s.unit || last.line !== s.lineCount) boundaryOk = false;
    const after = resolvePosition(manifest, s.offset.line + s.lineCount, 1);
    const idx = manifest.sections.indexOf(s);
    const isLast = idx === manifest.sections.length - 1;
    const nextStart = isLast ? null : manifest.sections[idx + 1].offset.line;
    if (isLast || nextStart > s.offset.line + s.lineCount) {
      if (after.kind !== "gap") boundaryOk = false; // 段后紧邻空行/文件末尾之外
    } else if (after.kind !== "unit" || after.unit !== manifest.sections[idx + 1].unit || after.line !== 1) {
      boundaryOk = false; // 零空行时下一行必须是后段首行
    }
  }
  check(boundaryOk, "首行/末行/零空行相邻边界全部正确");
  check(resolvePosition(manifest, 0, 1).kind === "invalid", "第 0 行为非法输入");
  check(resolvePosition(manifest, totalLines + 1, 1).kind === "gap", "文件末尾之外不归属任何单元");

  // 3. 诊断解析与定位表懒加载
  const diagnostics = checkBundle(bundleText);
  const loader = createTableLoader(async function (url) {
    return JSON.parse(readFileSync(join(dir, url), "utf8"));
  });
  const results = await resolveDiagnostics(manifest, diagnostics, loader);
  const truth = attributeByScan(bundleText);

  let resolveOk = true;
  results.forEach(function (r, i) {
    const d = diagnostics[i];
    const t = truth[d.line - 1];
    if (!t) { resolveOk = false; return; }
    if (r.status !== "ok" || r.unit !== t.unit || r.line !== t.line) { resolveOk = false; return; }
    if (r.column !== d.column) { resolveOk = false; return; } // 列恒等映射
    if (r.sourceText !== bundleLines[d.line - 1]) { resolveOk = false; return; } // 原文行一致
    if (r.sourceText.indexOf(MARKER) !== d.column - 1) { resolveOk = false; } // 列指向标记
  });
  check(resolveOk, "全部 " + results.length + " 条诊断恢复到正确单元名与原始行列");

  const erroringUnits = new Set(results.map(function (r) { return r.unit; }));
  check(loader.openCount() === erroringUnits.size,
    "打开定位表 " + loader.openCount() + " 份 == 报错单元数 " + erroringUnits.size);
  check(erroringUnits.size === 1 && erroringUnits.has("gamma") && loader.openCount() === 1,
    "样例仅 gamma 报错，本次访问只打开 1 份定位表（回归：不得为 4）");

  console.log("  信息 诊断 " + diagnostics.length + " 条，报错单元 [" +
    Array.from(erroringUnits).join(", ") + "]，打开定位表 [" + loader.openedUrls().join(", ") + "]");
}

async function main() {
  const outDir = mkdtempSync(join(tmpdir(), "bundle-verify-"));
  const names = buildAll(outDir);
  for (const name of names) {
    await verifyVariant(join(outDir, name), name);
  }
  console.log(failures === 0 ? "\n核验通过：所有变体满足同一要求" : "\n核验失败：" + failures + " 项");
  process.exit(failures === 0 ? 0 : 1);
}

if (process.argv[1] && import.meta.url === "file://" + process.argv[1]) {
  main();
}
