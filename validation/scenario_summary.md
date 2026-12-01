# 合成场景实测验证摘要

- Python: 3.11.6（纯标准库）
- 场景数: 8；全部符合预期: **True**

| 场景 | 预期结论 | 实测结论 | 一致 | 耗时(s) | 可行校准 |
| --- | --- | --- | --- | --- | --- |
| `same_recipe` | necessarily_same | necessarily_same (是) | ✅ | 0.224 | g=1,d=0 |
| `different_recipe` | necessarily_different | necessarily_different (是) | ✅ | 0.220 | g=1,d=0 |
| `metamer_possible_same` | possibly_same | possibly_same (是) | ✅ | 0.053 | g=1,d=0 |
| `saturation_censored` | necessarily_same | necessarily_same (是) | ✅ | 0.001 | g=1,d=0 |
| `contradiction_cards` | measurement_contradiction | measurement_contradiction (是) | ✅ | 0.221 | 无 |
| `twist_switch_contradiction` | measurement_contradiction | measurement_contradiction (是) | ✅ | 0.132 | g=1,d=0 |
| `twist_alias_flip` | necessarily_different | necessarily_different (是) | ✅ | 0.129 | g=1,d=0 |
| `noise_robust_extra` | necessarily_same | necessarily_same (是) | ✅ | 0.210 | g=1,d=0 |

## 关键见证

- `same_recipe`: 校准 {'gain': 1.0, 'dark': 0.0}；配方 {'ink_A': 'C_red×2+C_yel×1', 'ink_B': 'C_red×2+C_yel×1'}；代回相容=True；最大精确残差=0.00e+00
- `different_recipe`: 校准 {'gain': 1.0, 'dark': 0.0}；配方 {'ink_A': 'C_red×2', 'ink_B': 'C_blu×3'}；代回相容=True；最大精确残差=0.00e+00
- `metamer_possible_same`: 校准 {'gain': 1.0, 'dark': 0.0}；配方 {'ink_A': 'M2×1', 'ink_B': 'M2×1'}；代回相容=True；最大精确残差=0.00e+00
- `saturation_censored`: 校准 {'gain': 1.0, 'dark': 0.0}；配方 {'ink_A': 'S×1', 'ink_B': 'S×1'}；代回相容=True；最大精确残差=0.00e+00
- `twist_alias_flip`: 校准 {'gain': 1.0, 'dark': 0.0}；配方 {'ink_A': 'TA×1', 'ink_B': 'TB×1'}；代回相容=True；最大精确残差=2.78e-17
- `noise_robust_extra`: 校准 {'gain': 1.0, 'dark': 0.0}；配方 {'ink_A': 'C_red×2+C_yel×1', 'ink_B': 'C_red×2+C_yel×1'}；代回相容=True；最大精确残差=9.83e-06
