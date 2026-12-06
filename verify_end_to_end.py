"""综合复核：有理数小图，覆盖广播-归约、重复索引、共享节点、惰性分支。"""
from fractions import Fraction as F
from miniad import Graph

g = Graph()
# 输入：x (2,2) 有理数，w (3,) 有理数
x = g.input("x", (2, 2))
w = g.input("w", (3,))
flag = g.input("flag", ())

# 1) 广播后又归约：b (2,) 广播到 (2,2)，与 x 相乘后整体归约
b = g.input("b", (2,))
broadcast_term = g.sum(g.multiply(x, g.broadcast(b, (2, 2))))

# 2) 重复索引 gather + 共享节点 w 被两路引用
idx = g.constant([0, 0, 1])
gathered = g.gather(w, idx, axis=0)          # [w0,w0,w1]
shared = g.multiply(w, g.constant([F(2), F(2), F(2)]))
gather_term = g.sum(gathered)
shared_term = g.sum(shared)

# 3) 条件分支：真分支用上面的有效计算；假分支挂一个永远越界的非法索引
bad = g.gather(w, g.constant([99]), axis=0)
branch = g.where(
    flag,
    g.add(gather_term, shared_term),
    g.sum(bad),
)
z = g.add(broadcast_term, branch)

feeds = {
    "x": [[F(1, 2), F(1, 3)], [F(1, 4), F(1, 5)]],
    "w": [F(1, 6), F(1, 7), F(1, 8)],
    "b": [F(1, 9), F(1, 10)],
    "flag": 1,
}

value = g.forward(z, feeds)
grads = g.gradients(z, feeds)
print("forward =", value)
print("grad x  =", grads["x"])
print("grad w  =", grads["w"])
print("grad b  =", grads["b"])
assert isinstance(value, F), "前向必须保持 Fraction 精确类型"
for row in grads["x"]:
    for cell in row:
        assert isinstance(cell, F)
for cell in grads["w"] + grads["b"]:
    assert isinstance(cell, F)

# 手算广播项：sum(x * broadcast(b))
# b 形状 (2,) 广播到 (2,2) 是按行复制：[[1/9,1/10],[1/9,1/10]]
bc = (
    F(1, 2) * F(1, 9) + F(1, 3) * F(1, 10)
    + F(1, 4) * F(1, 9) + F(1, 5) * F(1, 10)
)
# gather: w0+w0+w1 ; shared: 2*(w0+w1+w2)
gt = F(1, 6) + F(1, 6) + F(1, 7)
st = 2 * (F(1, 6) + F(1, 7) + F(1, 8))
expected = bc + gt + st
assert value == expected, (value, expected)

# w 梯度：gather 路 [2,1,0] + shared 路 [2,2,2] = [4,3,2]
assert grads["w"] == [F(4), F(3), F(2)], grads["w"]
# b 梯度：广播沿第 0 维归约，即行向求和 x
assert grads["b"] == [
    F(1, 2) + F(1, 4),
    F(1, 3) + F(1, 5),
], grads["b"]
# x 梯度：广播后的 b（按行复制）
assert grads["x"] == [
    [F(1, 9), F(1, 10)],
    [F(1, 9), F(1, 10)],
], grads["x"]

# 切到假分支：非法索引被选中时才抛 IndexError，证明真分支时它从未求值
feeds_false = dict(feeds, flag=0)
try:
    g.forward(z, feeds_false)
except IndexError:
    print("false branch correctly evaluates invalid index and raises")
else:
    raise AssertionError("假分支的非法索引应当被求值并抛错")

print("ALL COMPREHENSIVE CHECKS PASSED")
