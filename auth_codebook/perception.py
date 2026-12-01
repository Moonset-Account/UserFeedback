"""合成音节与合法听感模型。

小词表中的每个音节都属于一个*混淆类*：同一类内的音节在当面朗读时
可能互相听混。一条由音节 ``s_1 ... s_n`` 组成的短语，其合法听感是
在混淆类序列的基础上，允许**至多一次**「漏读一个音节」或「重复一个
音节」得到的所有结果（题面：允许一次漏读或重复）。

听感使用混淆类 id 的元组表示：两条听感的类元组相同，即听者无法区分。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import FrozenSet, List, Sequence, Tuple


# ---------------------------------------------------------------------------
# 编辑动作
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Edit:
    """作用在原音节序列上的单次编辑（或无编辑）。

    kind:
        ``"exact"``  —— 无编辑；
        ``"skip"``   —— 漏读（删除）位置 ``index`` 上的音节；
        ``"repeat"`` —— 重复位置 ``index`` 上的音节（在其后再读一次）。
    """

    kind: str
    index: int

    def render(self) -> str:
        if self.kind == "exact":
            return "exact"
        if self.kind == "skip":
            return f"skip@{self.index}"
        return f"repeat@{self.index}"


@dataclass(frozen=True)
class Perception:
    """一条可重放的合法听感。

    classes     听到的混淆类 id 元组；
    edit        产生该听感所用的（至多一次）编辑；
    produced    逐位听到的原始音节名（合成音节，可用于逐项重放）；
    """

    classes: Tuple[int, ...]
    edit: Edit
    produced: Tuple[str, ...]


# ---------------------------------------------------------------------------
# 混淆表
# ---------------------------------------------------------------------------

class ConfusionMap:
    """小词表与「可能听混的音节」混淆类。

    构造方式
    --------
    ``ConfusionMap(vocabulary, confusable_groups)``

    * ``vocabulary``：小词表，音节名的有序序列（合成音节，如 ``["a", "b"]``）；
    * ``confusable_groups``：可听混音节组的序列，每组是一个音节名集合；
      同组内任意两个音节可能听混。未出现在任何组中的音节各自成类
      （只与自身混淆）。
    """

    def __init__(
        self,
        vocabulary: Sequence[str],
        confusable_groups: Sequence[Sequence[str]] = (),
    ) -> None:
        if not vocabulary:
            raise ValueError("vocabulary 不能为空")
        if len(set(vocabulary)) != len(vocabulary):
            raise ValueError("vocabulary 中存在重复音节")
        self._vocab: Tuple[str, ...] = tuple(str(s) for s in vocabulary)
        self._index = {s: i for i, s in enumerate(self._vocab)}

        # 稳定的类 id 分配：先按声明的混淆组（组的首音节在词表中的位置）
        # 排序，再处理独立音节，保证同样的输入永远得到同样的类 id。
        declared: List[FrozenSet[str]] = []
        for group in confusable_groups:
            g = frozenset(str(s) for s in group)
            if len(g) < 2:
                raise ValueError("混淆组至少需要两个音节")
            for s in g:
                if s not in self._index:
                    raise ValueError(f"混淆组包含词表外音节: {s!r}")
            declared.append(g)
        declared.sort(key=lambda g: min(self._index[s] for s in g))

        owner: dict = {}
        classes: List[FrozenSet[str]] = []
        for g in declared:
            overlap = g & owner.keys()
            if overlap:
                raise ValueError(
                    f"音节 {sorted(overlap)!r} 出现在多个混淆组中"
                )
            cid = len(classes)
            classes.append(g)
            for s in g:
                owner[s] = cid

        for s in self._vocab:
            if s not in owner:
                cid = len(classes)
                classes.append(frozenset((s,)))
                owner[s] = cid

        self._classes: Tuple[FrozenSet[str], ...] = tuple(classes)
        self._owner = owner
        # 每个类的代表音节（词表中最先出现的成员），用于重放展示。
        self._canonical: Tuple[str, ...] = tuple(
            min(g, key=lambda s: self._index[s]) for g in self._classes
        )

    # -- 查询 ---------------------------------------------------------------

    @property
    def vocabulary(self) -> Tuple[str, ...]:
        return self._vocab

    @property
    def declared_classes(self) -> Tuple[FrozenSet[str], ...]:
        """显式声明（大小 >= 2）的混淆类。"""
        return tuple(g for g in self._classes if len(g) >= 2)

    def class_of(self, syllable: str) -> int:
        """返回音节所属的混淆类 id。"""
        try:
            return self._owner[syllable]
        except KeyError as exc:
            raise ValueError(f"词表外音节: {syllable!r}") from exc

    def members_of(self, class_id: int) -> FrozenSet[str]:
        """返回混淆类的全部成员音节。"""
        return self._classes[class_id]

    def canonical_of_class(self, class_id: int) -> str:
        """混淆类的代表音节（词表中最先出现者）。"""
        return self._canonical[class_id]

    def class_ids_of(self, syllables: Sequence[str]) -> Tuple[int, ...]:
        return tuple(self.class_of(s) for s in syllables)


# ---------------------------------------------------------------------------
# 合法听感枚举
# ---------------------------------------------------------------------------

def legal_perceptions(
    syllables: Sequence[str],
    confusion: ConfusionMap,
) -> List[Perception]:
    """枚举一条音节序列的全部合法听感（至多一次漏读或重复）。

    返回列表按确定性顺序排列：精确听感在前，随后是按位置递增的漏读，
    再是按位置递增的重复；类元组相同的听感去重，保留先生成的编辑。
    每个听感同时携带逐位的合成音节，便于逐项重放。
    """

    seq = tuple(str(s) for s in syllables)
    for s in seq:
        confusion.class_of(s)  # 词表外音节直接抛 ValueError

    seen: dict = {}
    result: List[Perception] = []

    def add(produced: Sequence[str], edit: Edit) -> None:
        classes = tuple(confusion.class_of(s) for s in produced)
        if classes not in seen:
            seen[classes] = True
            result.append(
                Perception(
                    classes=classes,
                    edit=edit,
                    produced=tuple(produced),
                )
            )

    # 1) 无编辑
    add(seq, Edit("exact", -1))

    # 2) 至多一次漏读
    for i in range(len(seq)):
        add(seq[:i] + seq[i + 1 :], Edit("skip", i))

    # 3) 至多一次重复
    for i in range(len(seq)):
        add(seq[: i + 1] + seq[i : i + 1] + seq[i + 1 :], Edit("repeat", i))

    return result


def transform_boundaries(
    bounds: Sequence[int],
    n: int,
    edit: Edit,
) -> Tuple[int, ...]:
    """把原切词边界（前缀累计音节数，不含 ``n``）按一次编辑调整。

    * 漏读位置 ``i``：位置在 ``i`` 之后的边界整体前移 1；
    * 重复位置 ``i``：位置在 ``i`` 之后的边界整体后移 1；
      恰好落在 ``i+1`` 上的边界（被重复音节是词尾）保持原位，
      因为重复音节并入同一个词。
    """

    out: List[int] = []
    for b in bounds:
        if edit.kind == "exact":
            out.append(b)
        elif edit.kind == "skip":
            if b <= edit.index:
                out.append(b)
            else:
                out.append(b - 1)
        else:  # repeat
            if b <= edit.index + 1:
                out.append(b)
            else:
                out.append(b + 1)
    produced_len = n + {"exact": 0, "skip": -1, "repeat": 1}[edit.kind]
    # 去重保序（skip 可能让相邻边界重合），并剔除空词产生的非法边界。
    deduped: List[int] = []
    for b in out:
        if 0 < b < produced_len and (not deduped or deduped[-1] != b):
            deduped.append(b)
    return tuple(deduped)
