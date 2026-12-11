// 全部为本地合成数据：样例内部审阅稿、37 次草改场景、乱序回执场景。

import { block, del, ins, strong, textNode } from './model.js';

export const SECRET = {
  deleted: '【退稿正文-不得出现】',
  nestedInDeletion: '【删除区嵌套插入-同样不得出现】',
  draftPrefix: '【未确认草改-REV-',
};

/** 末版（获准）内部审阅稿：含插入、删除、删除区嵌套插入、合法强调与同名字面词。 */
export function buildSampleInternalDoc() {
  return {
    type: 'block',
    id: 'doc',
    children: [
      block(
        [
          textNode('公开报道保留作者正文，'),
          strong([textNode('合法强调')]),
          textNode('，以及字面词 '),
          strong([textNode('ins')]),
          textNode(' / '),
          strong([textNode('del')]),
          textNode(' 必须原样保留。'),
        ],
        'b1',
      ),
      block(
        [
          textNode('获准插入：'),
          ins([textNode('【公开正文-获准插入】')], 'ins-ok'),
        ],
        'b2',
      ),
      block(
        [
          textNode('删除区开头'),
          del(
            [
              textNode(SECRET.deleted),
              ins([textNode(SECRET.nestedInDeletion)], 'ins-inside-del'),
            ],
            'del-1',
          ),
          textNode('删除区结尾'),
        ],
        'b3',
      ),
    ],
  };
}

/** 第 n 次草改（n=1..36）：都带一条只属于该草稿的秘密短语，便于泄露断言。 */
export function buildDraftRevision(n) {
  const secret = `${SECRET.draftPrefix}${n}】`;
  return {
    id: `rev-${String(n).padStart(2, '0')}`,
    root: block(
      [
        textNode(`草改 ${n}：`),
        ins([textNode(secret)], `draft-ins-${n}`),
        del([textNode(`【草改 ${n} 的删除内容】`)], `draft-del-${n}`),
      ],
      `draft-block-${n}`,
    ),
  };
}

export function buildFinalRevision() {
  return { id: 'rev-37', root: buildSampleInternalDoc() };
}

/**
 * 一轮 37 次草改：前 36 次都经历“待接受 -> 撤回”，第 37 次才接受。
 * 返回第 37 次接受产生的排版任务 id，由调用方决定何时让回执到达。
 */
export function runRound37(publisher) {
  for (let n = 1; n <= 36; n += 1) {
    publisher.submitDraft(buildDraftRevision(n));
    publisher.withdrawCurrent();
  }
  publisher.submitDraft(buildFinalRevision());
  const { jobId } = publisher.acceptCurrent();
  return { jobId, totalRevisions: 37 };
}

/**
 * “待接受—撤回—重新接受”循环，并故意让较早的排版回执最后到达。
 * 返回两个排版任务 id 与修订 id，供测试按逆序投递回执。
 */
export function runWithdrawReacceptCycle(publisher) {
  const revisionA = {
    id: 'rev-A',
    root: block([textNode('版本A正文 '), ins([textNode('【版本A-若退稿不得出现】')])], 'a-block'),
  };
  const revisionB = {
    id: 'rev-B',
    root: block([textNode('版本B正文 '), ins([textNode('【版本B-获准公开】')])], 'b-block'),
  };

  publisher.submitDraft(revisionA);
  const jobA = publisher.acceptCurrent().jobId;
  publisher.withdrawCurrent(); // 退稿（已接受 -> 撤回）

  publisher.submitDraft(revisionB);
  const jobB = publisher.acceptCurrent().jobId;

  return { jobA, jobB, revisionAId: 'rev-A', revisionBId: 'rev-B' };
}
