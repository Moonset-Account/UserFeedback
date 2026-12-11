// 共享测试定义：浏览器（tests/browser.html）与 Node（tests/run-node.mjs）
// 使用同一组真实正常与边界条件测试，杜绝两套结果。

import {
  auditMinimization,
  buildLocationKey,
  countOccurrences,
  extractPathSegments,
  safeDecodeURIComponent,
  toPublicManuscriptId,
} from "../src/minimizer.js";
import { LocationStore } from "../src/store.js";
import { SAMPLE_ENTRIES, SENSITIVE_TOKENS } from "../src/data/samples.js";

export function registerTests(t) {
  t.test("正常：百分号编码非 ASCII 文件名照常显示为 校稿.pdf", () => {
    t.equal(
      toPublicManuscriptId(
        "http://operator.alice@localhost:8081/typeset/internal/queue37/2026/drafts/%E6%A0%A1%E7%A8%BF.pdf?station=3",
      ),
      "校稿.pdf",
    );
    t.equal(
      safeDecodeURIComponent("%E5%8D%B0%E5%88%B7%E5%8D%95%E5%85%83%20%E7%AC%AC%E4%B8%80%E7%A8%BF"),
      "印刷单元 第一稿",
    );
  });

  t.test("正常：卷A/卷B 同名稿件各自保留，卷别可区分两条", () => {
    const store = new LocationStore();
    const a = store.add(SAMPLE_ENTRIES[0]);
    const b = store.add(SAMPLE_ENTRIES[1]);
    t.equal(a.publicId, "校稿.pdf");
    t.equal(b.publicId, "校稿.pdf");
    t.equal(store.size, 2);
    const foundA = store.find("卷A", "校稿.pdf", 12, 4);
    const foundB = store.find("卷B", "校稿.pdf", 12, 4);
    t.ok(foundA && foundA.volume === "卷A", "卷A 可找回");
    t.ok(foundB && foundB.volume === "卷B", "卷B 可找回");
    t.ok(foundA !== foundB, "两条不是同一记录");
    t.equal(store.find("卷A", "校稿.pdf", 12, 5), null, "行列不匹配时找不到");
  });

  t.test("最小化：外发索引中全部敏感 token 出现次数为 0", () => {
    const store = new LocationStore();
    SAMPLE_ENTRIES.forEach((e) => store.add(e));
    const publicJSON = store.toPublicJSON();
    const result = auditMinimization(publicJSON, SENSITIVE_TOKENS);
    t.ok(
      result.pass,
      `外发文本出现敏感内容：${JSON.stringify(result.findings)}`,
    );
    t.equal(result.tokensChecked, SENSITIVE_TOKENS.length);
    // 逐 token 复核计数接口
    for (const token of SENSITIVE_TOKENS) {
      t.equal(
        countOccurrences(publicJSON, token),
        0,
        `外发索引中 ${token} 出现次数应为 0`,
      );
    }
  });

  t.test("对照：内部缓存仍保有完整原始地址且包含敏感片段", () => {
    const store = new LocationStore();
    SAMPLE_ENTRIES.forEach((e) => store.add(e));
    const internalJSON = store.toInternalJSON();
    t.ok(internalJSON.includes("operator.alice"), "内部缓存保留用户名");
    t.ok(internalJSON.includes("queue37"), "内部缓存保留目录前缀");
    t.ok(internalJSON.includes("station=3"), "内部缓存保留查询参数");
    t.ok(internalJSON.includes("%E6%A0%A1%E7%A8%BF.pdf"), "内部缓存保留原始编码文件名");
    const publicJSON = store.toPublicJSON();
    t.ok(!publicJSON.includes("sourceUrl"), "外发索引不存在 sourceUrl 字段");
  });

  t.test("边界：坏百分号/截断 UTF-8 降级解码，不抛错且不泄漏查询串", () => {
    const id = toPublicManuscriptId(
      "http://localhost:8082/typeset/internal/bad-encode/bad%ZZfile%E6.txt?station=3",
    );
    t.equal(id, "bad%ZZfile�.txt");
    t.ok(!id.includes("station"), "查询参数未进入公开稿号");
    t.equal(
      safeDecodeURIComponent("%E6%A0%A1%ZZ"),
      "校%ZZ",
      "坏序列被隔离，相邻合法序列正常解码",
    );
  });

  t.test("边界：文件名中编码的斜杠/反斜杠/竖线不破坏路径层级", () => {
    const segs = extractPathSegments(
      "http://localhost:8081/typeset/internal/weird%2Fname%5Cwith%7Cbars.pdf?station=3",
    );
    t.equal(segs[segs.length - 1], "weird_name_with|bars.pdf");
    t.equal(
      toPublicManuscriptId(
        "http://localhost:8081/a/b/weird%2Fname%5Cwith%7Cbars.pdf",
      ),
      "weird_name_with|bars.pdf",
    );
  });

  t.test("边界：反斜杠路径、无 scheme、file 风格路径均可剥离查询", () => {
    t.equal(
      toPublicManuscriptId("typeset/internal/scratch/%E6%9B%B4%E6%AD%A3%E8%A1%A8.tsv?cache=1"),
      "更正表.tsv",
    );
    t.equal(
      toPublicManuscriptId(
        "file://server/typeset/internal/queue02/%E5%B0%81%E9%9D%A2%E7%A8%BF.pdf?station=3",
      ),
      "封面稿.pdf",
    );
    t.equal(
      toPublicManuscriptId(
        "http://localhost:8082/typeset\\internal\\bad-encode\\bad%ZZfile%E6.txt?station=3",
      ),
      "bad%ZZfile�.txt",
    );
  });

  t.test("边界：userinfo（用户名/口令）、片段、主机都不进入公开稿号", () => {
    t.equal(
      toPublicManuscriptId("http://alice:p%40ss@localhost:9000/dir/name.pdf#frag?notquery"),
      "name.pdf",
    );
    const segs = extractPathSegments("http://alice:p%40ss@localhost:9000/dir/name.pdf#x");
    t.ok(!segs.some((s) => s.includes("alice") || s.includes("ss")), "分段无 userinfo");
  });

  t.test("边界：非法行列、空卷别、空路径被拒绝，错误信息明确", () => {
    const store = new LocationStore();
    t.throws(() => store.add({ volume: "卷A", sourceUrl: "http://localhost/a/x.pdf", row: 0, column: 1 }), /行/);
    t.throws(() => store.add({ volume: "卷A", sourceUrl: "http://localhost/a/x.pdf", row: 1, column: -2 }), /列/);
    t.throws(() => store.add({ volume: "卷A", sourceUrl: "http://localhost/a/x.pdf", row: "1.5", column: 1 }), /行/);
    t.throws(() => store.add({ volume: "  ", sourceUrl: "http://localhost/a/x.pdf", row: 1, column: 1 }), /卷别/);
    t.throws(() => store.add({ volume: "卷A", sourceUrl: "http://localhost/?station=3", row: 1, column: 1 }), /公开稿号/);
    t.throws(() => store.find("卷A", "x.pdf", 0, 1), /行/);
  });

  t.test("边界：相同四元组重复写入被拒绝；不同卷别不算重复", () => {
    const store = new LocationStore();
    store.add(SAMPLE_ENTRIES[0]);
    t.throws(() => store.add(SAMPLE_ENTRIES[0]), /重复条目/);
    t.doesNotThrow(() => store.add(SAMPLE_ENTRIES[1]));
    // 行列不同即不同定位
    t.doesNotThrow(() =>
      store.add({
        volume: "卷A",
        sourceUrl: "http://localhost/dir/%E6%A0%A1%E7%A8%BF.pdf?station=3",
        row: 12,
        column: 5,
      }),
    );
  });

  t.test("边界：控制字符（含 NUL）被清洗，不进入公开稿号", () => {
    const id = toPublicManuscriptId(
      "http://localhost/dir/name%00with%01ctrl%09.pdf?station=3",
    );
    t.equal(id, "namewithctrl.pdf");
    t.ok(!/[\u0000-\u001f]/.test(id));
  });

  t.test("往返：全部样例入库后，可凭四元组逐条找回且公开字段一致", () => {
    const store = new LocationStore();
    SAMPLE_ENTRIES.forEach((e) => store.add(e));
    t.equal(store.size, SAMPLE_ENTRIES.length);
    for (const pub of store.allPublic()) {
      const found = store.find(pub.volume, pub.publicId, pub.row, pub.column);
      t.ok(found, `${pub.volume}/${pub.publicId} 可找回`);
      t.equal(found.publicId, pub.publicId);
      t.equal(found.row, pub.row);
      t.equal(found.column, pub.column);
    }
    const keys = new Set(
      store.allPublic().map((p) =>
        buildLocationKey({ volume: p.volume, publicId: p.publicId, row: p.row, column: p.column }),
      ),
    );
    t.equal(keys.size, SAMPLE_ENTRIES.length, "四元组键唯一");
  });

  t.test("防御：外发 JSON 只有四个白名单字段，无任何多余键", () => {
    const store = new LocationStore();
    SAMPLE_ENTRIES.forEach((e) => store.add(e));
    const allowed = new Set(["volume", "publicId", "row", "column"]);
    for (const rec of store.allPublic()) {
      t.deepEqual(Object.keys(rec).sort(), [...allowed].sort());
    }
  });

  t.test("性能：1 万条合成条目构建与 1000 次精确找回在阈值内", () => {
    const store = new LocationStore();
    const startBuild = performance.now();
    for (let i = 0; i < 10000; i++) {
      const vol = i % 2 === 0 ? "卷A" : "卷B";
      const row = (i % 200) + 1;
      const col = (i % 50) + 1;
      const id = `稿件${i + 1}.pdf`;
      const encoded = encodeURIComponent(id);
      store.add({
        volume: vol,
        sourceUrl: `http://localhost:8090/typeset/internal/q${i % 40}/${encoded}?station=3&trace=${i}`,
        row,
        column: col,
      });
    }
    const buildMs = performance.now() - startBuild;
    t.equal(store.size, 10000);
    t.ok(buildMs < 1000, `构建耗时 ${buildMs.toFixed(1)}ms 应 < 1000ms`);

    const startFind = performance.now();
    for (let k = 0; k < 1000; k++) {
      const i = (k * 977) % 10000;
      const vol = i % 2 === 0 ? "卷A" : "卷B";
      const row = (i % 200) + 1;
      const col = (i % 50) + 1;
      const id = `稿件${i + 1}.pdf`;
      const found = store.find(vol, id, row, col);
      t.ok(found, `第 ${i} 条应可找回`);
    }
    const findMs = performance.now() - startFind;
    t.ok(findMs < 200, `1000 次找回 ${findMs.toFixed(1)}ms 应 < 200ms`);

    // 性能数据同样过最小化审计
    const audit = auditMinimization(store.toPublicJSON(), [
      "typeset/internal",
      "station=3",
      "trace=",
      "localhost:8090",
    ]);
    t.ok(audit.pass, JSON.stringify(audit.findings));
  });

  t.test("性能/最小化：外发索引体积明显小于含完整 URL 的内部缓存", () => {
    const store = new LocationStore();
    SAMPLE_ENTRIES.forEach((e) => store.add(e));
    const pubSize = store.toPublicJSON().length;
    const intSize = store.toInternalJSON().length;
    t.ok(pubSize < intSize * 0.7, `外发 ${pubSize}B vs 内部 ${intSize}B`);
  });
}
