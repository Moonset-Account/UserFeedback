"""miniad: 一个教学用的小型自动微分计算引擎。

仅依赖 Python 标准库。张量用嵌套 list 表示，叶子值可以是
int / float / fractions.Fraction。图为无环有向图（DAG），
支持的算子：

* 逐元素加 / 乘（NumPy 风格广播）
* 沿给定轴求和（支持单轴、多轴、全轴归约）
* 显式广播
* 沿单个轴的整数索引取值（Gather）
* 只执行一个分支的标量条件（Where）

典型用法::

    from miniad import Graph

    g = Graph()
    x = g.input("x", (2, 3))
    y = g.sum(x, axis=0)
    z = g.sum(y)                 # 目标必须是标量
    value = g.forward(z, {"x": [[1, 2, 3], [4, 5, 6]]})
    grads = g.gradients(z, {"x": [[1, 2, 3], [4, 5, 6]]})
"""

from .errors import MiniADError
from .graph import Graph

__all__ = ["Graph", "MiniADError"]
