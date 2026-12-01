"""测试共享的合成标签夹具。"""

from evidence_label import LabelSpec, ModularChecksum

# 一套小型码字表：起止标 A/B，数据码字 0/1/2/9，均为奇数长度、黑条开头。
CODEWORDS = {
    "A": (2, 1, 2),
    "B": (2, 1, 3),
    "0": (1, 1, 1),
    "1": (2, 2, 2),
    "2": (3, 1, 2),
    "9": (3, 3, 3),
}

# 含长度 1 码字的码字表，专门用于连续缺口合并验证。
CODEWORDS_LEN1 = {
    "A": (2, 1, 2),
    "B": (2, 1, 3),
    "x": (1,),
    "y": (3,),
    "1": (2, 2, 2),
}


def make_spec(tolerance=0.05, max_lost=2, checksum=None, sep_width=1,
              codewords=None):
    return LabelSpec(
        codewords=codewords or CODEWORDS,
        start_mark="A",
        stop_mark="B",
        tolerance=tolerance,
        max_lost_separators=max_lost,
        separator_width=sep_width,
        checksum=checksum,
    )


# 校验式：sum(w_i * v_i) % 11 == residue，权重 (1,2) 循环。
def checksum(residue):
    return ModularChecksum(modulus=11, residue=residue, weights=(1, 2))


def residue_of(message):
    total = 0
    for i, ch in enumerate(message):
        total += (1 if i % 2 == 0 else 2) * int(ch)
    return total % 11
