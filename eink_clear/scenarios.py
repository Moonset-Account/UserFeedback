"""题面给出的验收单组面板，以及内置演示入口用到的规格字典。"""

from __future__ import annotations

from .model import EraseCommand, GroupSpec, PanelProblem

#: 验收面板的三种余电状态。
JIA_WHITE = "甲白"
YI_WHITE = "乙白"
BLACK = "黑"

#: 颜色读数记号。
COLOR_WHITE = "白"
COLOR_BLACK = "黑"

#: 擦屏指令与公开键名。
QUICK_ERASE = "快擦"
DEEP_BRUSH = "深刷"
PAGE_KEY = "翻页"


def acceptance_dict() -> dict:
    """返回与题面验收描述逐字对应的 dict 规格（也写入 examples/）。"""
    return {
        "white_color": COLOR_WHITE,
        "page_keys": [PAGE_KEY],
        "commands": [
            {"name": QUICK_ERASE, "cost": 1},
            {"name": DEEP_BRUSH, "cost": 3},
        ],
        "groups": [
            {
                "name": "验收单组面板",
                "states": [JIA_WHITE, YI_WHITE, BLACK],
                "colors": {
                    JIA_WHITE: COLOR_WHITE,
                    YI_WHITE: COLOR_WHITE,
                    BLACK: COLOR_BLACK,
                },
                "white_color": COLOR_WHITE,
                "erase": {
                    # 快擦耗时 1：两种白各自不变，黑 -> 乙白。
                    QUICK_ERASE: {
                        JIA_WHITE: JIA_WHITE,
                        YI_WHITE: YI_WHITE,
                        BLACK: YI_WHITE,
                    },
                    # 深刷耗时 3：一律转甲白。
                    DEEP_BRUSH: {
                        JIA_WHITE: JIA_WHITE,
                        YI_WHITE: JIA_WHITE,
                        BLACK: JIA_WHITE,
                    },
                },
                "page": {
                    # 唯一翻页键：甲白不变；乙白与黑都转黑。
                    PAGE_KEY: {
                        JIA_WHITE: JIA_WHITE,
                        YI_WHITE: BLACK,
                        BLACK: BLACK,
                    }
                },
            }
        ],
        # 题面：甲白与乙白外观相同，初态可能是其中任一。
        "initial_states": [[JIA_WHITE], [YI_WHITE]],
    }


def acceptance_problem() -> PanelProblem:
    """构造题面验收用的单组面板问题（初态为甲白、乙白两种可能）。"""
    group = GroupSpec(
        name="验收单组面板",
        states=(JIA_WHITE, YI_WHITE, BLACK),
        colors={
            JIA_WHITE: COLOR_WHITE,
            YI_WHITE: COLOR_WHITE,
            BLACK: COLOR_BLACK,
        },
        erase={
            QUICK_ERASE: {
                JIA_WHITE: JIA_WHITE,
                YI_WHITE: YI_WHITE,
                BLACK: YI_WHITE,
            },
            DEEP_BRUSH: {
                JIA_WHITE: JIA_WHITE,
                YI_WHITE: JIA_WHITE,
                BLACK: JIA_WHITE,
            },
        },
        page={
            PAGE_KEY: {
                JIA_WHITE: JIA_WHITE,
                YI_WHITE: BLACK,
                BLACK: BLACK,
            }
        },
        white_color=COLOR_WHITE,
    )
    return PanelProblem(
        groups=(group,),
        initial_states=((JIA_WHITE,), (YI_WHITE,)),
        commands=(
            EraseCommand(QUICK_ERASE, 1),
            EraseCommand(DEEP_BRUSH, 3),
        ),
        page_keys=(PAGE_KEY,),
    )
