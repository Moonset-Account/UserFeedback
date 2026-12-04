"""本地合成数据：3 个膜层、2 个波段的偏振标记封存样片。

膜层（波段 R，整数有理矩阵）::

    L0 = [[1,1],[0,1]]   剪切
    L1 = [[1,0],[1,1]]   剪切（另一方向）
    L2 = [[0,1],[-1,0]]  90 度旋转

波段 G 的矩阵为 R 的 2 倍缩放；L2 在 G 波段额外提供一个零矩阵“错误朝向”，
用于检验跨波段统一的朝向枚举能否把它排除。

真实封存次序为 (0, 2, 1)，曝光倍率 2。精确读数表由脚本离线生成并人工复核，
测试中的期望值均取自该表（见 README“验证范围”）。
"""

from fractions import Fraction

from polarization_audit import Layer, Photo, Point

# ---- 波段 R：基础整数矩阵 -------------------------------------------------
M0 = ((1, 1), (0, 1))
M1 = ((1, 0), (1, 1))
M2 = ((0, 1), (-1, 0))

# ---- 波段 G：2 倍缩放；L2 另附零矩阵错误朝向 -----------------------------
G0 = ((2, 2), (0, 2))
G1 = ((2, 0), (2, 2))
G2 = ((0, 2), (-2, 0))
G2_WRONG = ((0, 0), (0, 0))

INCIDENT_R = (1, 0)
ANALYZER_R = (1, 1)
INCIDENT_G = (1, 1)
ANALYZER_G = (1, 1)


def build_layers():
    """三个膜层；L2 带两个候选朝向（仅 G 波段需要区分，R 波段单候选）。"""
    return [
        Layer(
            layer_id=0,
            matrices={
                "R": [M0],
                "G": [G0],
            },
        ),
        Layer(
            layer_id=1,
            matrices={
                "R": [M1],
                "G": [G1],
            },
        ),
        Layer(
            layer_id=2,
            matrices={
                # R 波段只给一个候选；G 波段给两个，朝向序号跨波段统一。
                "R": [M2],
                "G": [G2, G2_WRONG],
            },
        ),
    ]


def build_main_photos():
    """主鉴定场景的三张照片。

    R1（clip [0,100]，曝光 [1,5]）：两个精确点，共同把曝光锁死为 2，
        并把次序压缩到 (0,2,1) 与 (2,0,1) 两个候选。
    R2（clip [0,2]，曝光 [1,5]）：全穿层点上饱和（报告值 2 = C_hi），
        只作单侧下界约束；真实亮度 18 的候选也必须保留，不得被还原成 2。
    G1（clip [0,1000]，曝光 [1,3]）：含 L2 的精确点用于排除零矩阵错误朝向。
    """
    photo_r1 = Photo(
        photo_id="R1",
        band="R",
        points=[
            # I=4（两个候选次序相同），e=2 -> 读数 8
            Point("p01", (0, 1), 8),
            # I=1，e=2 -> 读数 2；该点把 012（I=0）等次序排除
            Point("p12", (1, 2), 2),
        ],
        exposure_low=1,
        exposure_high=5,
        clip_low=0,
        clip_high=100,
        default_incident=INCIDENT_R,
        default_analyzer=ANALYZER_R,
    )
    photo_r2 = Photo(
        photo_id="R2",
        band="R",
        points=[
            # 报告值等于 C_hi=2 -> 上饱和单侧约束 e*I >= 2
            Point("p_full_sat", (0, 1, 2), 2),
        ],
        exposure_low=1,
        exposure_high=5,
        clip_low=0,
        clip_high=2,
        default_incident=INCIDENT_R,
        default_analyzer=ANALYZER_R,
    )
    photo_g1 = Photo(
        photo_id="G1",
        band="G",
        points=[
            # 正确朝向 I=16，e=1 -> 读数 16；错误朝向 I=0 无法解释
            Point("p12_g", (1, 2), 16),
        ],
        exposure_low=1,
        exposure_high=3,
        clip_low=0,
        clip_high=1000,
        default_incident=INCIDENT_G,
        default_analyzer=ANALYZER_G,
    )
    return [photo_r1, photo_r2, photo_g1]


def half_scale_layer():
    """有理非整数矩阵膜层，用于 Fraction 精确运算测试。"""
    return Layer(
        layer_id="H",
        matrices={
            "R": [[(Fraction(1, 2), 0), (0, 2)]],
        },
    )
