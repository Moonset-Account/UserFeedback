"""输入数据模型、规格校验与 dict/JSON 装载。

输入规格（dict / JSON）示例见 :func:`problem_from_dict` 与
``examples/acceptance_spec.json``。所有转移表都是**全函数**：对组内每个状态、
每条指令/每个公开键都给出确定后继。
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

#: 题面中“白”色读数的默认记号。组规格可用 ``white_color`` 覆盖。
WHITE = "白"


class SpecError(ValueError):
    """面板规格不完整或互相矛盾时抛出。"""


@dataclass(frozen=True)
class EraseCommand:
    """一条广播给所有电极组的擦屏指令。

    Attributes
    ----------
    name:
        指令名（同一规格内唯一），例如 ``"快擦"``。
    cost:
        执行该指令的正整数耗时；整串序列的总耗时为各指令耗时之和
        （指令广播，三组同时执行，不按组重复计费）。
    """

    name: str
    cost: int

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name:
            raise SpecError("擦屏指令名必须是非空字符串")
        if isinstance(self.cost, bool) or not isinstance(self.cost, int):
            raise SpecError(
                f"擦屏指令 {self.name!r} 的耗时必须是正整数，得到 {self.cost!r}"
            )
        if self.cost <= 0:
            raise SpecError(
                f"擦屏指令 {self.name!r} 的耗时必须是正整数，得到 {self.cost}"
            )


@dataclass(frozen=True)
class GroupSpec:
    """一个电极组的完整规格。

    Attributes
    ----------
    name:
        组名（仅用于报告）。
    states:
        该组全部余电状态 ID，题面上不超过 6 个，且互不相同。
    colors:
        ``状态 -> 颜色读数``，必须覆盖 ``states`` 中每个状态；外观相同的
        不同状态可以映射到同一颜色（如 ``甲白`` 与 ``乙白`` 都读 ``"白"``）。
    erase:
        ``擦屏指令名 -> (状态 -> 后继状态)`` 的确定转移表。
    page:
        ``公开翻页键名 -> (状态 -> 后继状态)`` 的确定转移表。
    white_color:
        交接时要求呈现的白色读数记号，必须出现在 ``colors`` 的值中。
    """

    name: str
    states: tuple[str, ...]
    colors: Mapping[str, str]
    erase: Mapping[str, Mapping[str, str]]
    page: Mapping[str, Mapping[str, str]]
    white_color: str = WHITE


@dataclass(frozen=True)
class PanelProblem:
    """一次清屏策略求解的完整输入。

    Attributes
    ----------
    groups:
        至多三个电极组的规格。
    initial_states:
        列出的若干种可能**整屏初态**；每个元素是一个元组，第 ``g`` 项是
        第 ``g`` 组的初始状态 ID。
    commands:
        共享擦屏指令字母表（含各自正整数耗时），序列只能使用这些指令。
    page_keys:
        交接后使用者可连续按压的公开键字母表（顺序仅影响同长答案的确定性
        平局打破，不影响最优值）。
    """

    groups: tuple[GroupSpec, ...]
    initial_states: tuple[tuple[str, ...], ...]
    commands: tuple[EraseCommand, ...]
    page_keys: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        # 归一化为不可变元组，方便后续作为节点组成部分与调试。
        object.__setattr__(self, "groups", tuple(self.groups))
        object.__setattr__(
            self,
            "initial_states",
            tuple(tuple(state) for state in self.initial_states),
        )
        object.__setattr__(self, "commands", tuple(self.commands))
        object.__setattr__(self, "page_keys", tuple(self.page_keys))
        validate_problem(self)

    @property
    def command_names(self) -> tuple[str, ...]:
        return tuple(command.name for command in self.commands)

    @property
    def command_costs(self) -> dict[str, int]:
        return {command.name: command.cost for command in self.commands}


def _check_transition_table(
    group_name: str,
    action_name: str,
    table: Mapping[str, str],
    states: tuple[str, ...],
    kind: str,
) -> None:
    state_set = set(states)
    if set(table) != state_set:
        missing = sorted(state_set - set(table))
        extra = sorted(set(table) - state_set)
        raise SpecError(
            f"电极组 {group_name!r} 的{kind}表 {action_name!r} 必须是覆盖全部 "
            f"{len(states)} 个状态的全函数；缺少状态 {missing}，多余状态 {extra}"
        )
    for source, target in table.items():
        if target not in state_set:
            raise SpecError(
                f"电极组 {group_name!r} 的{kind}表 {action_name!r} 中 "
                f"{source!r} -> {target!r} 的后继状态不在状态集合内"
            )


def validate_problem(problem: PanelProblem) -> None:
    """校验规格的结构完整性；不合法时抛 :class:`SpecError`。"""
    if not problem.groups:
        raise SpecError("至少需要一个电极组")
    if len(problem.groups) > 3:
        raise SpecError(
            f"题面规定屏幕至多分为 3 组电极，当前规格给出 {len(problem.groups)} 组"
        )

    command_names = [command.name for command in problem.commands]
    if not command_names:
        raise SpecError("至少需要一种擦屏指令")
    if len(set(command_names)) != len(command_names):
        raise SpecError(f"擦屏指令名重复: {command_names!r}")

    key_names = list(problem.page_keys)
    if any(not isinstance(key, str) or not key for key in key_names):
        raise SpecError("公开按键名必须是非空字符串")
    if len(set(key_names)) != len(key_names):
        raise SpecError(f"公开按键名重复: {key_names!r}")

    for group_index, group in enumerate(problem.groups):
        if not isinstance(group.name, str) or not group.name:
            raise SpecError(f"第 {group_index} 个电极组缺少名称")
        states = tuple(group.states)
        if not states:
            raise SpecError(f"电极组 {group.name!r} 没有任何余电状态")
        if len(set(states)) != len(states):
            raise SpecError(f"电极组 {group.name!r} 的状态 ID 重复: {states!r}")

        color_values = set(group.colors.values())
        if set(group.colors) != set(states):
            raise SpecError(
                f"电极组 {group.name!r} 的颜色读数表必须恰好覆盖全部状态 "
                f"{states!r}，实际键为 {tuple(group.colors)!r}"
            )
        if group.white_color not in color_values:
            raise SpecError(
                f"电极组 {group.name!r} 的 white_color={group.white_color!r} "
                f"不是该组出现过的颜色读数 {sorted(color_values)!r}"
            )

        if set(group.erase) != set(command_names):
            raise SpecError(
                f"电极组 {group.name!r} 的擦屏转移表键 {tuple(group.erase)!r} "
                f"与共享指令字母表 {command_names!r} 不一致"
            )
        for command_name in command_names:
            _check_transition_table(
                group.name,
                command_name,
                group.erase[command_name],
                states,
                "擦屏",
            )

        if set(group.page) != set(key_names):
            raise SpecError(
                f"电极组 {group.name!r} 的翻页转移表键 {tuple(group.page)!r} "
                f"与公开按键字母表 {key_names!r} 不一致"
            )
        for key_name in key_names:
            _check_transition_table(
                group.name, key_name, group.page[key_name], states, "翻页"
            )

    if not problem.initial_states:
        raise SpecError("至少需要列出一种可能的整屏初态")
    group_count = len(problem.groups)
    for index, initial in enumerate(problem.initial_states):
        if len(initial) != group_count:
            raise SpecError(
                f"第 {index} 种整屏初态 {tuple(initial)!r} 包含 "
                f"{len(initial)} 个组分量，但规格有 {group_count} 个电极组"
            )
        for group_index, state in enumerate(initial):
            valid_states = set(problem.groups[group_index].states)
            if state not in valid_states:
                raise SpecError(
                    f"第 {index} 种整屏初态在组 "
                    f"{problem.groups[group_index].name!r} 上的状态 {state!r} "
                    f"不在该组状态集合内"
                )


def problem_from_dict(data: Mapping[str, Any]) -> PanelProblem:
    """从普通 dict（或 JSON 反序列化结果）构造 :class:`PanelProblem`。

    期望 schema::

        {
          "white_color": "白",            // 可选，全局默认白色记号
          "page_keys": ["翻页"],          // 可选，默认空
          "commands": [{"name": "快擦", "cost": 1}, ...],
          "groups": [
            {
              "name": "面板",
              "states": ["甲白", "乙白", "黑"],
              "colors": {"甲白": "白", "乙白": "白", "黑": "黑"},
              "white_color": "白",        // 可选，覆盖全局默认
              "erase": {"快擦": {"甲白": "甲白", ...}, ...},
              "page":  {"翻页": {"甲白": "甲白", ...}}
            }
          ],
          "initial_states": [["甲白"], ["乙白"]]
        }
    """
    if not isinstance(data, Mapping):
        raise SpecError("输入规格必须是一个映射（dict/JSON object）")

    raw_commands = data.get("commands")
    if not isinstance(raw_commands, Sequence) or isinstance(raw_commands, (str, bytes)):
        raise SpecError("规格字段 'commands' 必须是指令列表")
    commands = tuple(
        EraseCommand(name=str(item["name"]), cost=item["cost"])
        for item in raw_commands
    )

    page_keys = tuple(str(key) for key in data.get("page_keys", ()))
    default_white = str(data.get("white_color", WHITE))

    raw_groups = data.get("groups")
    if not isinstance(raw_groups, Sequence) or isinstance(raw_groups, (str, bytes)):
        raise SpecError("规格字段 'groups' 必须是电极组列表")

    groups: list[GroupSpec] = []
    for index, group_data in enumerate(raw_groups):
        if not isinstance(group_data, Mapping):
            raise SpecError(f"第 {index} 个电极组规格必须是映射")
        states = tuple(str(state) for state in group_data["states"])
        colors = {str(state): str(color) for state, color in group_data["colors"].items()}
        erase = {
            str(command): {
                str(source): str(target) for source, target in table.items()
            }
            for command, table in group_data["erase"].items()
        }
        page = {
            str(key): {
                str(source): str(target) for source, target in table.items()
            }
            for key, table in group_data.get("page", {}).items()
        }
        groups.append(
            GroupSpec(
                name=str(group_data.get("name", f"group-{index + 1}")),
                states=states,
                colors=colors,
                erase=erase,
                page=page,
                white_color=str(group_data.get("white_color", default_white)),
            )
        )

    raw_initial = data.get("initial_states")
    if not isinstance(raw_initial, Sequence) or isinstance(raw_initial, (str, bytes)):
        raise SpecError("规格字段 'initial_states' 必须是整屏初态列表")
    initial_states = tuple(
        tuple(str(state) for state in full_state) for full_state in raw_initial
    )

    return PanelProblem(
        groups=tuple(groups),
        initial_states=initial_states,
        commands=commands,
        page_keys=page_keys,
    )


_SPLIT_RE = re.compile(r"->|→|[,，、;；\s]+")


def parse_action_sequence(text: str | Sequence[str], problem: PanelProblem) -> tuple[str, ...]:
    """把用户输入的动作串解析为指令名元组。

    接受：

    * 已是序列的输入（直接字符串化）；
    * 用空白/逗号/顿号/分号/箭头分隔的文本，如 ``"快擦, 深刷"``；
    * 无分隔符、由指令名直接拼接的文本，如 ``"快擦快擦"``（按最长名匹配）。

    无法解析或含未声明指令时抛 :class:`SpecError`。
    """
    if isinstance(text, Sequence) and not isinstance(text, (str, bytes)):
        return tuple(str(action) for action in text)
    if not isinstance(text, str):
        raise SpecError("动作序列必须是字符串或指令名序列")

    known = set(problem.command_names)
    parts = [part for part in _SPLIT_RE.split(text) if part]
    if parts and all(part in known for part in parts):
        return tuple(parts)

    # 退化为无分隔符的最长前缀匹配（指令名可能互为前缀）。
    result: list[str] = []
    position = 0
    while position < len(text):
        candidates = [
            name
            for name in problem.command_names
            if text.startswith(name, position)
        ]
        if not candidates:
            raise SpecError(
                f"无法在位置 {position} 解析擦屏动作: {text!r}；"
                f"可用指令 {problem.command_names!r}"
            )
        name = max(candidates, key=len)
        result.append(name)
        position += len(name)
    return tuple(result)
