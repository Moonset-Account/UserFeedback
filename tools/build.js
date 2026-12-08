// tools/build.js — 由 units/ 与 variants.json 生成 public/bundles/<variant>/。
// 每个变体产出：bundle.js（拼接资源）、bundle.manifest.json（轻量索引）、
// maps/<unit>.locmap.json（单元定位表，含原始源码行，供懒加载）。
// 用法：node tools/build.js [outDir]   （默认 public/bundles）

import { readFileSync, writeFileSync, mkdirSync, rmSync, readdirSync } from "node:fs";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";
import { computeLayout } from "../src/locator.js";

const rootDir = join(dirname(fileURLToPath(import.meta.url)), "..");

export function loadUnits(unitsDir) {
  const contents = new Map();
  const files = readdirSync(unitsDir).filter(function (f) { return f.endsWith(".unit.js"); }).sort();
  for (const f of files) {
    const name = f.replace(/\.unit\.js$/, "");
    // 归一化：去 CRLF、去末尾换行，保证行数计算唯一
    const text = readFileSync(join(unitsDir, f), "utf8").replace(/\r\n/g, "\n").replace(/\n+$/, "");
    const firstLine = text.split("\n", 1)[0];
    if (firstLine.indexOf("// unit: " + name) !== 0) {
      throw new Error("单元 " + name + " 首行必须是 `// unit: " + name + "` 标记注释");
    }
    contents.set(name, text);
  }
  return contents;
}

export function buildAll(outDir) {
  const unitsDir = join(rootDir, "units");
  const unitContents = loadUnits(unitsDir);
  const variants = JSON.parse(readFileSync(join(rootDir, "variants.json"), "utf8")).variants;
  rmSync(outDir, { recursive: true, force: true });
  const index = { variants: [] };
  for (const v of variants) {
    const { sections, bundleText } = computeLayout(unitContents, v.order, v.gaps);
    const dir = join(outDir, v.name);
    mkdirSync(join(dir, "maps"), { recursive: true });
    writeFileSync(join(dir, "bundle.js"), bundleText + "\n", "utf8");
    writeFileSync(join(dir, "bundle.manifest.json"), JSON.stringify({
      version: 1,
      file: "bundle.js",
      sections: sections
    }, null, 2) + "\n", "utf8");
    for (const s of sections) {
      writeFileSync(join(dir, s.map), JSON.stringify({
        version: 1,
        unit: s.unit,
        sources: ["units/" + s.unit + ".unit.js"],
        columnOffset: 0,
        lines: unitContents.get(s.unit).split("\n")
      }, null, 2) + "\n", "utf8");
    }
    index.variants.push(v.name);
  }
  writeFileSync(join(outDir, "index.json"), JSON.stringify(index, null, 2) + "\n", "utf8");
  return index.variants;
}

if (process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]) {
  const outDir = process.argv[2] || join(rootDir, "public", "bundles");
  const names = buildAll(outDir);
  console.log("已生成 " + names.length + " 个变体到 " + outDir + ": " + names.join(", "));
}
