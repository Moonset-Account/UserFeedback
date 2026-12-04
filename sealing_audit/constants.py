"""核对结论常量（仅不透明标识，无敏感内容）。"""

# 三种结论 + 冲突，单列出冲突记录
ALL_CORRECT = "all_correct"          # 所有相容装封都正确
ALL_MISINSERTED = "all_misinserted"  # 所有相容装封都串封
INSUFFICIENT_EVIDENCE = "insufficient_evidence"  # 证据不足
CONFLICT = "conflict"                # 不存在任何相容装封

VERDICTS = (ALL_CORRECT, ALL_MISINSERTED, INSUFFICIENT_EVIDENCE, CONFLICT)
