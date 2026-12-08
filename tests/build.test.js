// tests/build.test.js — 真实构建产物的集成测试（所有变体，含重排与变空行数）。
import { mkdtempSync, readFileSync, readdirSync } from "node:fs";
import { join } from "node:path";
import { tmpdir } from "node:os";
import { test, assert, assertEqual } from "./harness.js";
import { buildAll, loadUnits } from "../tools/build.js";
import { crossCheck, resolvePosition } from "../src/locator.js";
import { checkBundle } from "../src/checker.js";
import { createTableLoader, resolveDiagnostics } from "../src/loader.js";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const rootDir = join(dirname(fileURLToPath(import.meta.url)), "..");

function buildTmp() {
  const outDir = mkdtempSync(join(tmpdir(), "bundle-build-test-"));
  const names = buildAll(outDir);
  return { outDir: outDir, names: names };
}

test("构建产出全部变体且结构完整", function () {
  const { outDir, names } = buildTmp();
  assertEqual(names, ["default", "reordered", "wide-gaps"], "三个变体");
  for (const name of names) {
    const dir = join(outDir, name);
    const manifest = JSON.parse(readFileSync(join(dir, "bundle.manifest.json"), "utf8"));
    assertEqual(manifest.sections.length, 4, name + " 四个段");
    const maps = readdirSync(join(dir, "maps")).sort();
    assertEqual(maps.length, 4, name + " 四份定位表文件");
    for (const s of manifest.sections) {
      JSON.parse(readFileSync(join(dir, s.map), "utf8")); // 每份定位表可解析
    }
  }
});

test("每个变体：manifest 映射与扫描真值逐行一致，空行数符合配置", function () {
  const { outDir, names } = buildTmp();
  const variants = JSON.parse(readFileSync(join(rootDir, "variants.json"), "utf8")).variants;
  for (const name of names) {
    const dir = join(outDir, name);
    const bundleText = readFileSync(join(dir, "bundle.js"), "utf8").replace(/\n+$/, "");
    const manifest = JSON.parse(readFileSync(join(dir, "bundle.manifest.json"), "utf8"));
    assertEqual(crossCheck(manifest, bundleText), [], name + " 逐行一致");
    const v = variants.find(function (x) { return x.name === name; });
    const expectedBlank = v.gaps.reduce(function (a, b) { return a + b; }, 0);
    const actualBlank = bundleText.split("\n").filter(function (l) { return l.trim() === ""; }).length;
    assertEqual(actualBlank, expectedBlank, name + " 空行总数");
  }
});

test("每个变体：定位表内容与单元源文件一致", function () {
  const { outDir, names } = buildTmp();
  const units = loadUnits(join(rootDir, "units"));
  for (const name of names) {
    const manifest = JSON.parse(readFileSync(join(outDir, name, "bundle.manifest.json"), "utf8"));
    for (const s of manifest.sections) {
      const table = JSON.parse(readFileSync(join(outDir, name, s.map), "utf8"));
      assertEqual(table.lines, units.get(s.unit).split("\n"), name + "/" + s.unit + " 定位表行内容");
    }
  }
});

test("每个变体：仅 gamma 报错，端到端只打开一份定位表", async function () {
  const { outDir, names } = buildTmp();
  for (const name of names) {
    const dir = join(outDir, name);
    const bundleText = readFileSync(join(dir, "bundle.js"), "utf8").replace(/\n+$/, "");
    const manifest = JSON.parse(readFileSync(join(dir, "bundle.manifest.json"), "utf8"));
    const diagnostics = checkBundle(bundleText);
    assert(diagnostics.length === 2, name + " 应有两条诊断（gamma 中两处标记）");
    const loader = createTableLoader(async function (url) {
      return JSON.parse(readFileSync(join(dir, url), "utf8"));
    });
    const results = await resolveDiagnostics(manifest, diagnostics, loader);
    assert(results.every(function (r) { return r.status === "ok" && r.unit === "gamma"; }),
      name + " 全部诊断归属 gamma");
    assertEqual(loader.openCount(), 1, name + " 只打开一份定位表（回归：不得为 4）");
    assertEqual(loader.openedUrls(), ["maps/gamma.locmap.json"], name + " 打开的是 gamma 的表");
    // 原始行列：gamma 段内第 3、4 行，列与 bundle 列一致
    assertEqual(results.map(function (r) { return r.line; }).sort(), [3, 4], name + " 原始行号");
    results.forEach(function (r, i) {
      assertEqual(r.column, diagnostics[i].column, name + " 列恒等");
      assert(r.sourceText.indexOf("__MISSING__") === r.column - 1, name + " 列指向标记");
    });
  }
});

test("每个变体：段首/段末/空行边界探针", function () {
  const { outDir, names } = buildTmp();
  for (const name of names) {
    const manifest = JSON.parse(readFileSync(join(outDir, name, "bundle.manifest.json"), "utf8"));
    manifest.sections.forEach(function (s, i) {
      const first = resolvePosition(manifest, s.offset.line, 1);
      const last = resolvePosition(manifest, s.offset.line + s.lineCount - 1, 1);
      assert(first.unit === s.unit && first.line === 1, name + "/" + s.unit + " 首行归本段");
      assert(last.unit === s.unit && last.line === s.lineCount, name + "/" + s.unit + " 末行归本段");
      const after = resolvePosition(manifest, s.offset.line + s.lineCount, 1);
      const next = manifest.sections[i + 1];
      if (!next || next.offset.line > s.offset.line + s.lineCount) {
        assertEqual(after.kind, "gap", name + "/" + s.unit + " 段后为空行或末尾之外");
      } else {
        assert(after.unit === next.unit && after.line === 1, name + " 零空行时紧邻后段首行");
      }
    });
  }
});
