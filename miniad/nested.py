"""嵌套 list 张量的形状/广播/归约/散加工具。

约定：

* 标量叶子为 int / float / fractions.Fraction，本身不是 list。
* 张量为等长的嵌套 list，不支持参差不齐（ragged）数组。
* 形状 shape 是一个 int 元组；标量形状为 ``()``。
"""

from .errors import MiniADError


def shape_of(value):
    """返回嵌套 list 张量的形状，标量返回空元组。"""
    shape = []
    current = value
    while isinstance(current, list):
        shape.append(len(current))
        if len(current) == 0:
            raise MiniADError("不支持空嵌套 list 作为张量")
        current = current[0]
    return tuple(shape)


def zeros(shape):
    """按给定形状构造全 0 嵌套 list。"""
    if len(shape) == 0:
        return 0
    return [zeros(shape[1:]) for _ in range(shape[0])]


def clone_tree(value):
    """结构复制一份嵌套 list（叶子不可变，叶子直接保留）。"""
    if isinstance(value, list):
        return [clone_tree(item) for item in value]
    return value


def broadcast_shape(shape_a, shape_b):
    """NumPy 风格的广播结果形状，不兼容时抛 MiniADError。"""
    result = []
    i, j = len(shape_a) - 1, len(shape_b) - 1
    while i >= 0 or j >= 0:
        dim_a = shape_a[i] if i >= 0 else 1
        dim_b = shape_b[j] if j >= 0 else 1
        if dim_a == dim_b:
            result.append(dim_a)
        elif dim_a == 1:
            result.append(dim_b)
        elif dim_b == 1:
            result.append(dim_a)
        else:
            raise MiniADError(
                f"形状无法广播: {shape_a} 与 {shape_b}"
            )
        i -= 1
        j -= 1
    return tuple(reversed(result))


def broadcast_to(value, target_shape):
    """把嵌套 list 张量广播到 target_shape，返回全新结构。"""
    current_shape = shape_of(value)
    result_shape = broadcast_shape(current_shape, target_shape)
    if tuple(target_shape) != result_shape:
        raise MiniADError(
            f"无法把形状 {current_shape} 广播到 {target_shape}"
        )

    def _expand(node, in_shape, out_shape):
        if len(out_shape) == 0:
            # 叶子不可变，直接返回引用是安全的。
            return node
        if len(in_shape) < len(out_shape):
            # 左侧补维：先在最外层复制，再继续处理其余维度。
            return [
                _expand(node, in_shape, out_shape[1:])
                for _ in range(out_shape[0])
            ]
        if in_shape[0] == out_shape[0]:
            return [
                _expand(child, in_shape[1:], out_shape[1:])
                for child in node
            ]
        # in_shape[0] == 1：沿当前维复制同一个子树。
        expanded_child = _expand(node[0], in_shape[1:], out_shape[1:])
        return [clone_tree(expanded_child) for _ in range(out_shape[0])]

    return _expand(value, current_shape, result_shape)


def insert_reduced_axes(value, reduced_axes, full_ndim):
    """把已归约张量按 reduced_axes 插回长度-1维，恢复到 full_ndim 维。

    value 的维度按顺序对应 full_ndim 中“不在 reduced_axes 里”的轴。
    例如 value 形状 (2,)、reduced_axes=(1,)、full_ndim=2 -> 形状 (2,1)。
    """
    reduced_set = set(reduced_axes)
    kept_axes = [a for a in range(full_ndim) if a not in reduced_set]
    if len(kept_axes) != len(shape_of(value)):
        raise MiniADError(
            f"插维失败: 保留轴数 {len(kept_axes)} 与值维数 "
            f"{len(shape_of(value))} 不一致"
        )

    def recurse(node, full_axis, kept_cursor):
        if full_axis >= full_ndim:
            return node
        if full_axis in reduced_set:
            # 归约轴：包一层长度-1维，不消耗源维度。
            return [recurse(node, full_axis + 1, kept_cursor)]
        # 保留轴：沿源当前列表下行。
        return [
            recurse(child, full_axis + 1, kept_cursor + 1)
            for child in node
        ]

    return recurse(value, 0, 0)


def _ewise(op, a, b):
    if isinstance(a, list) or isinstance(b, list):
        if not (isinstance(a, list) and isinstance(b, list)):
            raise MiniADError("逐元素运算两侧嵌套层级不一致")
        if len(a) != len(b):
            raise MiniADError("逐元素运算当前维长度不一致")
        return [_ewise(op, x, y) for x, y in zip(a, b)]
    return op(a, b)


def add_trees(a, b):
    """对两个同形状嵌套 list 逐元素相加。"""
    return _ewise(lambda x, y: x + y, a, b)


def mul_trees(a, b):
    """对两个同形状嵌套 list 逐元素相乘。"""
    return _ewise(lambda x, y: x * y, a, b)


def sum_trees(trees):
    """把若干同形状嵌套 list 逐元素累加；空序列视为 0。"""
    iterator = iter(trees)
    try:
        total = next(iterator)
    except StopIteration:
        return 0
    for tree in iterator:
        total = add_trees(total, tree)
    return total


def tree_add(a, b):
    """两个同形状张量相加，总是返回新结构（叶子不可变）。"""
    return add_trees(a, b)


def normalize_axes(axes, ndim):
    """把轴（int 或 int 序列）归一化为去重后的非负轴元组。"""
    if axes is None:
        return tuple(range(ndim))
    if isinstance(axes, int):
        raw = (axes,)
    else:
        raw = tuple(axes)
    normalized = []
    for axis in raw:
        if not isinstance(axis, int) or isinstance(axis, bool):
            raise MiniADError(f"轴必须是整数，收到: {axis!r}")
        if axis < 0:
            axis += ndim
        if not 0 <= axis < ndim:
            raise MiniADError(f"轴越界: axis={axis}, ndim={ndim}")
        if axis not in normalized:
            normalized.append(axis)
    return tuple(normalized)


def reduce_axis_keepdim(value, axis, keepdim):
    """沿单个轴求和；keepdim 为真时保留长度 1 的维度。"""
    if axis == 0:
        total = value[0]
        for child in value[1:]:
            total = add_trees(total, child)
        if keepdim:
            return [total]
        return total

    return [
        reduce_axis_keepdim(child, axis - 1, keepdim)
        for child in value
    ]


def reduce_sum(value, axes):
    """沿若干轴求和；axes 为 None/空元组时表示全部归约为标量。"""
    current = value
    ndim = len(shape_of(value))
    if ndim == 0:
        return value
    normalized = normalize_axes(axes, ndim)
    # 从高轴到低轴依次归约，避免轴号位移。
    for axis in sorted(normalized, reverse=True):
        current = reduce_axis_keepdim(current, axis, keepdim=False)
    return current


def _reducible_to_shape(source_shape, target_shape):
    """target 是否可作为 source 归约后的形状（target 维数更少或相等）。"""
    if len(target_shape) > len(source_shape):
        return False
    offset = len(source_shape) - len(target_shape)
    for axis, target_dim in enumerate(target_shape):
        source_dim = source_shape[axis + offset]
        if source_dim != target_dim and target_dim != 1:
            return False
    return True


def sum_to_shape(value, target_shape):
    """把 value 归约到 target_shape（要求 target_shape 可由其广播得到）。

    维数按右侧对齐：source 左侧多出的轴整体归约；两侧共有的轴里，
    目标长度为 1 而源长度不为 1 的轴做 keepdim 归约。
    """
    source_shape = shape_of(value)
    target = tuple(target_shape)

    if not _reducible_to_shape(source_shape, target):
        raise MiniADError(
            f"无法把形状 {source_shape} 归约到 {target}"
        )

    current = value
    # 1) 先归约左侧多出的轴（不保留维数），从高轴到低轴避免轴号位移。
    extra = len(source_shape) - len(target)
    for axis in range(extra - 1, -1, -1):
        current = reduce_axis_keepdim(current, axis, keepdim=False)

    # 2) 维数已与 target 相同，对目标长度为 1 的轴做 keepdim 归约。
    current_shape = shape_of(current)
    for axis in sorted(
        (
            axis
            for axis in range(len(target))
            if target[axis] == 1 and current_shape[axis] != 1
        ),
        reverse=True,
    ):
        current = reduce_axis_keepdim(current, axis, keepdim=True)
        current_shape = shape_of(current)

    if shape_of(current) != target:
        raise MiniADError(
            f"无法把形状 {source_shape} 归约到 {target}"
        )
    return current


def gather_forward(params, indices, axis):
    """Gather 前向：沿 axis 用整数嵌套索引取值。

    params  形状 P
    indices 整数嵌套 list，形状 I
    输出形状 = P[:axis] + I + P[axis+1:]
    """
    index_shape = shape_of(indices)
    param_shape = shape_of(params)
    if not 0 <= axis < len(param_shape):
        raise MiniADError(
            f"Gather 轴越界: axis={axis}, ndim={len(param_shape)}"
        )

    def walk(node, depth):
        if depth == axis:
            def take(index_tree):
                if isinstance(index_tree, list):
                    return [take(child) for child in index_tree]
                if not isinstance(index_tree, int) or isinstance(index_tree, bool):
                    raise MiniADError("Gather 索引必须是整数")
                if not 0 <= index_tree < len(node):
                    raise IndexError(
                        f"Gather 索引越界: index={index_tree}, size={len(node)}"
                    )
                return clone_tree(node[index_tree])
            return take(indices)
        return [walk(child, depth + 1) for child in node]

    return walk(params, 0)


def gather_backward(params, indices, grad_output, axis):
    """Gather 反向：把上游梯度按索引散加回参数原形状，重复索引累加。"""
    param_shape = shape_of(params)
    index_shape = shape_of(indices)
    expected = param_shape[:axis] + index_shape + param_shape[axis + 1:]
    if shape_of(grad_output) != expected:
        raise MiniADError(
            f"Gather 梯度形状 {shape_of(grad_output)} 与期望 {expected} 不一致"
        )

    grad = zeros(param_shape)
    index_ndim = len(index_shape)
    trailing_ndim = len(param_shape) - axis - 1

    def enumerate_scalars(node, path):
        """产出 (完整输出路径, 标量梯度)。"""
        if not isinstance(node, list):
            yield path, node
            return
        for i, child in enumerate(node):
            yield from enumerate_scalars(child, path + [i])

    def lookup_index(index_internal_path):
        """按索引树内部路径取整数索引值。

        索引树只覆盖索引轴（形状 = index_shape），与参数前缀轴无关；
        参数前缀轴上各输出位置共享同一索引树结构。
        """
        cursor = indices
        for pos in index_internal_path:
            cursor = cursor[pos]
        return cursor

    for output_path, scalar_grad in enumerate_scalars(grad_output, []):
        prefix = output_path[:axis]
        index_internal = output_path[axis:axis + index_ndim]
        trailing = output_path[axis + index_ndim:]
        if len(trailing) != trailing_ndim:
            raise MiniADError(
                f"Gather 梯度路径 {output_path} 的尾部维度数不一致"
            )
        index_value = lookup_index(index_internal)
        if not isinstance(index_value, int) or isinstance(index_value, bool):
            raise MiniADError("Gather 索引必须是整数")
        if not 0 <= index_value < param_shape[axis]:
            raise IndexError(
                f"Gather 索引越界: index={index_value}, "
                f"size={param_shape[axis]}"
            )
        target_path = prefix + [index_value] + trailing
        cursor = grad
        for axis_index in target_path[:-1]:
            cursor = cursor[axis_index]
        cursor[target_path[-1]] = cursor[target_path[-1]] + scalar_grad

    return grad
