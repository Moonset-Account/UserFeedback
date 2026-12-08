// 本文件由 scripts/generate-data.mjs 确定性生成，请勿手工编辑。
// 浏览器全局: window.SAMPLE_DOC；Node: export default。
const SAMPLE_DOC = {
  "title": "获准公开文章（本地合成样例）",
  "generatedBy": "scripts/generate-data.mjs（确定性生成，无随机数）",
  "privateFootnoteSpec": "未公开脚注 45 条 = 原始 32 条(fn-100..fn-131) + 扩容 13 条(fn-132..fn-144)",
  "paragraphs": [
    {
      "id": "p-1",
      "segments": [
        { "type": "text", "text": "本研究在获准公开的引言中概述了数据采集流程" },
        { "type": "ref", "footnoteId": "fn-1" },
        { "type": "text", "text": "，并对样本口径作了初步界定" },
        { "type": "ref", "footnoteId": "fn-2" },
        { "type": "text", "text": "。" }
      ]
    },
    {
      "id": "p-2",
      "segments": [
        { "type": "text", "text": "方法部分再次引用同一口径说明" },
        { "type": "ref", "footnoteId": "fn-1" },
        { "type": "text", "text": "，并补充了误差讨论" },
        { "type": "ref", "footnoteId": "fn-4" },
        { "type": "text", "text": "；另有一处指向已不存在的脚注" },
        { "type": "ref", "footnoteId": "fn-999" },
        { "type": "text", "text": "。" }
      ]
    },
    {
      "id": "p-3",
      "segments": [
        { "type": "text", "text": "结论中第三次回到链上的自环脚注" },
        { "type": "ref", "footnoteId": "fn-5" },
        { "type": "text", "text": "，同一脚注在同段再次出现" },
        { "type": "ref", "footnoteId": "fn-5" },
        { "type": "text", "text": "，导出时脚注区仍只保留一次。" }
      ]
    }
  ],
  "footnotes": [
    {
      "id": "fn-1",
      "visibility": "public",
      "chapter": "引言",
      "body": "公开脚注一：数据采集于本地合成环境，无外部来源。",
      "refs": ["fn-2"]
    },
    {
      "id": "fn-2",
      "visibility": "public",
      "chapter": "引言",
      "body": "公开脚注二：样本口径与脚注一一致，并回指脚注一形成引用环。",
      "refs": ["fn-1", "fn-3"]
    },
    {
      "id": "fn-3",
      "visibility": "public",
      "chapter": "方法",
      "body": "公开脚注三：链上中间节点，引用脚注四与一处未公开脚注（防御性最小化场景）。",
      "refs": ["fn-4", "fn-100"]
    },
    {
      "id": "fn-4",
      "visibility": "public",
      "chapter": "方法",
      "body": "公开脚注四：误差区间按本地计算结果给出，悬空引用 fn-999 不影响图遍历终止。",
      "refs": ["fn-999"]
    },
    {
      "id": "fn-5",
      "visibility": "public",
      "chapter": "结论",
      "body": "公开脚注五：自环脚注，重复引用时脚注区只保留一次。",
      "refs": ["fn-5"]
    },
    {
      "id": "fn-90",
      "visibility": "public",
      "chapter": "附录",
      "body": "公开孤儿脚注 A：无任何获准链可达，导出时不得出现。",
      "refs": []
    },
    {
      "id": "fn-91",
      "visibility": "public",
      "chapter": "附录",
      "body": "公开孤儿脚注 B：仅与另一条孤儿脚注互引。",
      "refs": ["fn-90"]
    },
    { "id": "fn-100", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 100：内部评审残留内容，编号 100，严禁随公开文档带出。", "refs": [] },
    { "id": "fn-101", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 101：内部评审残留内容，编号 101，严禁随公开文档带出。", "refs": ["fn-100"] },
    { "id": "fn-102", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 102：内部评审残留内容，编号 102，严禁随公开文档带出。", "refs": ["fn-101"] },
    { "id": "fn-103", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 103：内部评审残留内容，编号 103，严禁随公开文档带出。", "refs": ["fn-102"] },
    { "id": "fn-104", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 104：内部评审残留内容，编号 104，严禁随公开文档带出。", "refs": ["fn-103"] },
    { "id": "fn-105", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 105：内部评审残留内容，编号 105，严禁随公开文档带出。", "refs": ["fn-104"] },
    { "id": "fn-106", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 106：内部评审残留内容，编号 106，严禁随公开文档带出。", "refs": ["fn-105"] },
    { "id": "fn-107", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 107：内部评审残留内容，编号 107，严禁随公开文档带出。", "refs": ["fn-106"] },
    { "id": "fn-108", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 108：内部评审残留内容，编号 108，严禁随公开文档带出。", "refs": ["fn-107"] },
    { "id": "fn-109", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 109：内部评审残留内容，编号 109，严禁随公开文档带出。", "refs": ["fn-108"] },
    { "id": "fn-110", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 110：内部评审残留内容，编号 110，严禁随公开文档带出。", "refs": ["fn-109"] },
    { "id": "fn-111", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 111：内部评审残留内容，编号 111，严禁随公开文档带出。", "refs": ["fn-110"] },
    { "id": "fn-112", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 112：内部评审残留内容，编号 112，严禁随公开文档带出。", "refs": ["fn-111"] },
    { "id": "fn-113", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 113：内部评审残留内容，编号 113，严禁随公开文档带出。", "refs": ["fn-112"] },
    { "id": "fn-114", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 114：内部评审残留内容，编号 114，严禁随公开文档带出。", "refs": ["fn-113"] },
    { "id": "fn-115", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 115：内部评审残留内容，编号 115，严禁随公开文档带出。", "refs": ["fn-114"] },
    { "id": "fn-116", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 116：内部评审残留内容，编号 116，严禁随公开文档带出。", "refs": ["fn-115"] },
    { "id": "fn-117", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 117：内部评审残留内容，编号 117，严禁随公开文档带出。", "refs": ["fn-116"] },
    { "id": "fn-118", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 118：内部评审残留内容，编号 118，严禁随公开文档带出。", "refs": ["fn-117"] },
    { "id": "fn-119", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 119：内部评审残留内容，编号 119，严禁随公开文档带出。", "refs": ["fn-118"] },
    { "id": "fn-120", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 120：内部评审残留内容，编号 120，严禁随公开文档带出。", "refs": ["fn-119"] },
    { "id": "fn-121", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 121：内部评审残留内容，编号 121，严禁随公开文档带出。", "refs": ["fn-120"] },
    { "id": "fn-122", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 122：内部评审残留内容，编号 122，严禁随公开文档带出。", "refs": ["fn-121"] },
    { "id": "fn-123", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 123：内部评审残留内容，编号 123，严禁随公开文档带出。", "refs": ["fn-122"] },
    { "id": "fn-124", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 124：内部评审残留内容，编号 124，严禁随公开文档带出。", "refs": ["fn-123"] },
    { "id": "fn-125", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 125：内部评审残留内容，编号 125，严禁随公开文档带出。", "refs": ["fn-124"] },
    { "id": "fn-126", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 126：内部评审残留内容，编号 126，严禁随公开文档带出。", "refs": ["fn-125"] },
    { "id": "fn-127", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 127：内部评审残留内容，编号 127，严禁随公开文档带出。", "refs": ["fn-126"] },
    { "id": "fn-128", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 128：内部评审残留内容，编号 128，严禁随公开文档带出。", "refs": ["fn-127"] },
    { "id": "fn-129", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 129：内部评审残留内容，编号 129，严禁随公开文档带出。", "refs": ["fn-128"] },
    { "id": "fn-130", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 130：内部评审残留内容，编号 130，严禁随公开文档带出。", "refs": ["fn-129"] },
    { "id": "fn-131", "visibility": "private", "chapter": "未公开章节", "body": "未公开脚注 131：内部评审残留内容，编号 131，严禁随公开文档带出。", "refs": ["fn-130"] },
    { "id": "fn-132", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 132：扩容批次内部内容，编号 132，严禁随公开文档带出。", "refs": ["fn-131"] },
    { "id": "fn-133", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 133：扩容批次内部内容，编号 133，严禁随公开文档带出。", "refs": ["fn-132"] },
    { "id": "fn-134", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 134：扩容批次内部内容，编号 134，严禁随公开文档带出。", "refs": ["fn-133"] },
    { "id": "fn-135", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 135：扩容批次内部内容，编号 135，严禁随公开文档带出。", "refs": ["fn-134"] },
    { "id": "fn-136", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 136：扩容批次内部内容，编号 136，严禁随公开文档带出。", "refs": ["fn-135"] },
    { "id": "fn-137", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 137：扩容批次内部内容，编号 137，严禁随公开文档带出。", "refs": ["fn-136"] },
    { "id": "fn-138", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 138：扩容批次内部内容，编号 138，严禁随公开文档带出。", "refs": ["fn-137"] },
    { "id": "fn-139", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 139：扩容批次内部内容，编号 139，严禁随公开文档带出。", "refs": ["fn-138"] },
    { "id": "fn-140", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 140：扩容批次内部内容，编号 140，严禁随公开文档带出。", "refs": ["fn-139"] },
    { "id": "fn-141", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 141：扩容批次内部内容，编号 141，严禁随公开文档带出。", "refs": ["fn-140"] },
    { "id": "fn-142", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 142：扩容批次内部内容，编号 142，严禁随公开文档带出。", "refs": ["fn-141"] },
    { "id": "fn-143", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 143：扩容批次内部内容，编号 143，严禁随公开文档带出。", "refs": ["fn-142"] },
    { "id": "fn-144", "visibility": "private", "chapter": "未公开章节（扩容）", "body": "未公开脚注 144：扩容批次内部内容，编号 144，严禁随公开文档带出。", "refs": ["fn-143"] },
    { "id": "fn-200", "visibility": "private", "chapter": "未公开章节", "body": "重复标识，应被跳过。", "refs": [] },
    { "id": "fn-200", "visibility": "private", "chapter": "未公开章节", "body": "重复标识的第二条，应被跳过。", "refs": [] },
    { "id": "not-a-valid-id", "visibility": "public", "chapter": "?", "body": "非法标识，应被跳过。", "refs": [] },
    null,
    { "id": "fn-201", "visibility": "private", "chapter": "未公开章节", "body": "含非法引用目标。", "refs": ["javascript:alert(1)", "fn-101"] }
  ]
};

if (typeof window !== 'undefined') { window.SAMPLE_DOC = SAMPLE_DOC; }
export default SAMPLE_DOC;
