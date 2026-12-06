"""无环节点图、惰性前向取值与反向梯度累积。"""

from .errors import MiniADError
from . import nested as N


class Graph:
    """自动微分计算图。

    构图方法返回整数节点 id；``input`` 声明的节点默认可训练，
    反传结果按输入名返回其原形状梯度。
    """

    def __init__(self):
        self._nodes = {}
        self._input_names = {}      # node_id -> name
        self._input_shapes = {}     # node_id -> shape tuple
        self._trainable = {}        # node_id -> bool
        self._cache = {}
        self._taken = {}

    # ------------------------------------------------------------------
    # 构图 API
    # ------------------------------------------------------------------
    def _add(self, **spec):
        node_id = len(self._nodes)
        spec["id"] = node_id
        self._nodes[node_id] = spec
        return node_id

    def _require_node(self, node_id):
        if not isinstance(node_id, int) or node_id not in self._nodes:
            raise MiniADError(f"未知节点 id: {node_id!r}")
        return node_id

    def input(self, name, shape, trainable=True):
        """声明一个输入；shape 为整数元组，标量用空元组。"""
        if not isinstance(name, str) or not name:
            raise MiniADError("输入名必须是非空字符串")
        if name in self._input_names.values():
            raise MiniADError(f"输入名重复: {name}")
        shape = tuple(shape)
        for dim in shape:
            if not isinstance(dim, int) or isinstance(dim, bool) or dim <= 0:
                raise MiniADError(f"形状维度必须是正整数，收到: {shape}")
        node_id = self._add(op="input")
        self._input_names[node_id] = name
        self._input_shapes[node_id] = shape
        self._trainable[node_id] = bool(trainable)
        return node_id

    def constant(self, value):
        """声明常量；值为嵌套 list 或标量，构图时即复制保存。"""
        N.shape_of(value)  # 校验结构合法
        return self._add(op="constant", value=N.clone_tree(value))

    def add(self, a, b):
        """逐元素加，按 NumPy 规则广播。"""
        self._require_node(a)
        self._require_node(b)
        return self._add(op="add", a=a, b=b)

    def multiply(self, a, b):
        """逐元素乘，按 NumPy 规则广播。"""
        self._require_node(a)
        self._require_node(b)
        return self._add(op="mul", a=a, b=b)

    def sum(self, x, axis=None):
        """沿轴求和。axis 可为 int、int 序列或 None（全部归约）。"""
        self._require_node(x)
        if axis is not None and not isinstance(axis, int):
            tuple(axis)  # 提前暴露不可迭代错误
        return self._add(op="sum", x=x, axis=axis)

    def broadcast(self, x, shape):
        """显式广播到目标形状。"""
        self._require_node(x)
        shape = tuple(shape)
        for dim in shape:
            if not isinstance(dim, int) or isinstance(dim, bool) or dim <= 0:
                raise MiniADError(f"广播形状维度必须是正整数，收到: {shape}")
        return self._add(op="broadcast", x=x, shape=shape)

    def gather(self, params, indices, axis):
        """沿 axis 按整数索引取值。

        indices 为节点 id（输入或常量），其值是整数嵌套 list；
        输出形状 = params.shape[:axis] + indices.shape + params.shape[axis+1:]。
        """
        self._require_node(params)
        self._require_node(indices)
        if not isinstance(axis, int) or isinstance(axis, bool):
            raise MiniADError("gather 的 axis 必须是整数")
        return self._add(op="gather", params=params, indices=indices, axis=axis)

    def where(self, condition, then_branch, else_branch):
        """标量条件：前向只执行被选中的一个分支。"""
        self._require_node(condition)
        self._require_node(then_branch)
        self._require_node(else_branch)
        return self._add(
            op="where",
            condition=condition,
            then_branch=then_branch,
            else_branch=else_branch,
        )

    @property
    def trainable_names(self):
        """所有可训练输入名（声明顺序）。"""
        return [
            self._input_names[node_id]
            for node_id in sorted(self._input_names)
            if self._trainable[node_id]
        ]

    # ------------------------------------------------------------------
    # 前向（惰性取值，带 memo；未选中的分支不求值）
    # ------------------------------------------------------------------
    def forward(self, target, feeds):
        """计算目标节点，要求目标是标量；返回标量值。"""
        self._require_node(target)
        cache = {}
        taken = {}
        visiting = set()
        value = self._eval(target, feeds, cache, taken, visiting)
        if isinstance(value, list):
            raise MiniADError(
                f"目标节点 {target} 不是标量，其形状为 {N.shape_of(value)}"
            )
        self._cache = cache
        self._taken = taken
        return value

    def _eval(self, node_id, feeds, cache, taken, visiting):
        if node_id in cache:
            return cache[node_id]
        if node_id in visiting:
            raise MiniADError(f"检测到环，节点 {node_id} 正在求值中")
        visiting.add(node_id)
        spec = self._nodes[node_id]
        op = spec["op"]

        if op == "input":
            name = self._input_names[node_id]
            if name not in feeds:
                raise MiniADError(f"缺少输入数据: {name}")
            value = feeds[name]
            actual = N.shape_of(value)
            expected = self._input_shapes[node_id]
            if actual != expected:
                raise MiniADError(
                    f"输入 {name} 形状不匹配: 期望 {expected}，实际 {actual}"
                )
            result = N.clone_tree(value)

        elif op == "constant":
            result = N.clone_tree(spec["value"])

        elif op in ("add", "mul"):
            left = self._eval(spec["a"], feeds, cache, taken, visiting)
            right = self._eval(spec["b"], feeds, cache, taken, visiting)
            out_shape = N.broadcast_shape(N.shape_of(left), N.shape_of(right))
            left_b = N.broadcast_to(left, out_shape)
            right_b = N.broadcast_to(right, out_shape)
            result = (
                N.add_trees(left_b, right_b)
                if op == "add"
                else N.mul_trees(left_b, right_b)
            )

        elif op == "sum":
            x = self._eval(spec["x"], feeds, cache, taken, visiting)
            result = N.reduce_sum(x, spec["axis"])

        elif op == "broadcast":
            x = self._eval(spec["x"], feeds, cache, taken, visiting)
            result = N.broadcast_to(x, spec["shape"])

        elif op == "gather":
            params = self._eval(
                spec["params"], feeds, cache, taken, visiting
            )
            indices = self._eval(
                spec["indices"], feeds, cache, taken, visiting
            )
            axis = spec["axis"]
            ndim = len(N.shape_of(params))
            if axis < 0:
                axis += ndim
            if not 0 <= axis < ndim:
                raise MiniADError(
                    f"gather 轴越界: axis={spec['axis']}, ndim={ndim}"
                )
            result = N.gather_forward(params, indices, axis)

        elif op == "where":
            condition = self._eval(
                spec["condition"], feeds, cache, taken, visiting
            )
            if isinstance(condition, list):
                raise MiniADError("where 的条件必须是标量")
            if condition:
                chosen = spec["then_branch"]
            else:
                chosen = spec["else_branch"]
            taken[node_id] = chosen
            result = self._eval(chosen, feeds, cache, taken, visiting)

        else:  # pragma: no cover - 防御性分支
            raise MiniADError(f"未知算子: {op}")

        visiting.discard(node_id)
        cache[node_id] = result
        return result

    # ------------------------------------------------------------------
    # 反向（只沿前向实际求值过的节点传播）
    # ------------------------------------------------------------------
    def gradients(self, target, feeds):
        """计算目标对每个可训练输入的梯度，键为输入名，值为原形状张量。"""
        self.forward(target, feeds)  # 刷新 cache / taken，并做全部校验
        cache = self._cache
        taken = self._taken

        order = self._reverse_topo(target, cache, taken)
        grad = {target: 1}  # 标量种子；1 与 int/Fraction/float 相乘都保类型

        for node_id in order:
            if node_id not in grad:
                continue
            g = grad[node_id]
            spec = self._nodes[node_id]
            op = spec["op"]

            if op in ("input", "constant"):
                continue

            if op in ("add", "mul"):
                a_id, b_id = spec["a"], spec["b"]
                a_value = cache[a_id]
                b_value = cache[b_id]
                out_shape = N.shape_of(cache[node_id])
                if op == "add":
                    ga = N.sum_to_shape(g, N.shape_of(a_value))
                    gb = N.sum_to_shape(g, N.shape_of(b_value))
                else:
                    # d(a*b)/da = b，d(a*b)/db = a，两路都先广播再归约
                    g_a = N.mul_trees(
                        g, N.broadcast_to(b_value, out_shape)
                    )
                    g_b = N.mul_trees(
                        g, N.broadcast_to(a_value, out_shape)
                    )
                    ga = N.sum_to_shape(g_a, N.shape_of(a_value))
                    gb = N.sum_to_shape(g_b, N.shape_of(b_value))
                self._accumulate(grad, a_id, ga)
                self._accumulate(grad, b_id, gb)

            elif op == "sum":
                x_id = spec["x"]
                # 上游梯度是已归约形状。按被归约轴把长度-1维插回，
                # 得到与输入同维数的 keepdim 形状，再广播回原形状。
                x_shape = N.shape_of(cache[x_id])
                reduced_axes = N.normalize_axes(spec["axis"], len(x_shape))
                g_kept = N.insert_reduced_axes(
                    g, reduced_axes, len(x_shape)
                )
                gx = N.broadcast_to(g_kept, x_shape)
                self._accumulate(grad, x_id, gx)

            elif op == "broadcast":
                x_id = spec["x"]
                gx = N.sum_to_shape(g, N.shape_of(cache[x_id]))
                self._accumulate(grad, x_id, gx)

            elif op == "gather":
                params_id = spec["params"]
                indices_id = spec["indices"]
                axis = spec["axis"]
                ndim = len(N.shape_of(cache[params_id]))
                if axis < 0:
                    axis += ndim
                g_params = N.gather_backward(
                    cache[params_id],
                    cache[indices_id],
                    g,
                    axis,
                )
                self._accumulate(grad, params_id, g_params)
                # 整数索引不可导；若索引来自输入，其梯度保持为 0。
                if indices_id not in grad and indices_id in self._input_names:
                    grad.setdefault(indices_id, N.zeros(
                        N.shape_of(cache[indices_id])
                    ))

            elif op == "where":
                chosen = taken[node_id]
                self._accumulate(grad, chosen, N.clone_tree(g))

            else:  # pragma: no cover - 防御性分支
                raise MiniADError(f"未知算子: {op}")

        result = {}
        for node_id, name in self._input_names.items():
            if not self._trainable[node_id]:
                continue
            if node_id in grad:
                result[name] = grad[node_id]
            else:
                result[name] = N.zeros(self._input_shapes[node_id])
        return result

    @staticmethod
    def _accumulate(grad, node_id, contribution):
        if node_id in grad:
            grad[node_id] = N.tree_add(grad[node_id], contribution)
        else:
            grad[node_id] = contribution

    def _reverse_topo(self, target, cache, taken):
        """返回逆拓扑序：目标在前，依赖在后；只覆盖前向求值过的节点。"""
        order = []
        visited = set()

        def visit(node_id):
            if node_id in visited or node_id not in cache:
                return
            visited.add(node_id)
            spec = self._nodes[node_id]
            op = spec["op"]
            if op in ("add", "mul"):
                visit(spec["a"])
                visit(spec["b"])
            elif op == "sum" or op == "broadcast":
                visit(spec["x"])
            elif op == "gather":
                visit(spec["params"])
                visit(spec["indices"])
            elif op == "where":
                visit(taken[node_id])  # 未执行分支不进入反传
            # input / constant 无依赖
            order.append(node_id)

        visit(target)
        order.reverse()
        return order
