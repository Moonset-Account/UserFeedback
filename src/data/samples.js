// 全部为合成输入：主机仅使用 localhost / 保留后缀 .internal，
// 不访问任何真实站点，不包含真实凭据。
// 样例覆盖题面场景：卷A、卷B 同名稿件，百分号编码非 ASCII 文件名照常显示，
// 内部 URL 带用户名、目录前缀、查询参数 station=3。

export const SAMPLE_ENTRIES = [
  {
    volume: "卷A",
    sourceUrl:
      "http://operator.alice@localhost:8081/typeset/internal/queue37/2026/drafts/%E6%A0%A1%E7%A8%BF.pdf?station=3#frag-7",
    row: 12,
    column: 4,
  },
  {
    volume: "卷B",
    sourceUrl:
      "http://operator.bob@localhost:8082/typeset/internal/queue19/archive/%E6%A0%A1%E7%A8%BF.pdf?station=3#anchor",
    row: 12,
    column: 4,
  },
  {
    volume: "卷A",
    sourceUrl:
      "http://localhost:8081/typeset/internal/queue37/2026/drafts/%E5%8D%B0%E5%88%B7%E5%8D%95%E5%85%83%20%E7%AC%AC%E4%B8%80%E7%A8%BF.docx?station=3&rev=9",
    row: 25,
    column: 8,
  },
  {
    volume: "卷B",
    sourceUrl:
      "http://localhost:8082/typeset/internal/queue19/archive/press/100%25proof.indd?token=secret-xyz",
    row: 3,
    column: 1,
  },
  {
    volume: "卷B",
    // 含反斜杠与坏百分号（%ZZ、截断 %E6），验证降级解码不崩溃
    sourceUrl:
      "http://localhost:8082/typeset\\internal\\bad-encode\\bad%ZZfile%E6.txt?station=3",
    row: 9,
    column: 2,
  },
  {
    volume: "卷A",
    // 无 scheme 的内部缓存地址（file 风格），同样剥离查询
    sourceUrl:
      "typeset/internal/queue37/scratch/%E6%9B%B4%E6%AD%A3%E8%A1%A8.tsv?cache=1",
    row: 40,
    column: 15,
  },
  {
    volume: "卷A",
    // 百分号编码的斜杠在文件名中应被中和，不会被当成目录分隔
    sourceUrl:
      "http://localhost:8081/typeset/internal/queue37/weird%2Fname%5Cwith%7Cbars.pdf?station=3",
    row: 7,
    column: 6,
  },
  {
    volume: "卷C",
    // file 风格路径 + 编码非 ASCII
    sourceUrl:
      "file://server/typeset/internal/queue02/%E5%B0%81%E9%9D%A2%E7%A8%BF.pdf?station=3",
    row: 1,
    column: 1,
  },
];

// 敏感 token 清单：用户名、目录前缀、查询参数/值、主机等。
// 其中 %E6%A0%A1%E7%A8%BF 是公开文件名的编码形式，按最小化要求它属于
// “公开数据保留校稿.pdf” 的范畴，故不列入敏感 token。
export const SENSITIVE_TOKENS = [
  "operator.alice",
  "operator.bob",
  "queue37",
  "queue19",
  "queue02",
  "/typeset/internal",
  "typeset/internal",
  "internal/queue37",
  "internal/queue19",
  "station=3",
  "station",
  "rev=9",
  "token=secret-xyz",
  "secret-xyz",
  "cache=1",
  "frag-7",
  "anchor",
  "localhost:8081",
  "localhost:8082",
  "2026/drafts",
  "archive/press",
  "?station",
  "@",
];
