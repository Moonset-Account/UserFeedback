"""独立参考实现：从获准样本明细直接重训，用于逐项对照存储层结果。

与存储层的充分统计量路径刻意完全独立：直接构造填补后的设计矩阵、
中心化后用 Fraction 高斯消元解正规方程。
"""

from fractions import Fraction

from revocable.core import EmptyWindowError


def _f(x):
    return None if x is None else Fraction(x)


def reference_means(rows, n_features):
    means = []
    for j in range(n_features):
        vals = [Fraction(r[0][j]) for r in rows if r[0][j] is not None]
        means.append(sum(vals, Fraction(0)) / len(vals) if vals else Fraction(0))
    return means


def _gauss(matrix, vector):
    n = len(vector)
    aug = [matrix[i][:] + [vector[i]] for i in range(n)]
    for col in range(n):
        pivot = next(r for r in range(col, n) if aug[r][col] != 0)
        aug[col], aug[pivot] = aug[pivot], aug[col]
        pv = aug[col][col]
        aug[col] = [v / pv for v in aug[col]]
        for r in range(n):
            if r != col and aug[r][col] != 0:
                f = aug[r][col]
                aug[r] = [a - f * b for a, b in zip(aug[r], aug[col])]
    return [aug[r][n] for r in range(n)]


def reference_fit(rows, n_features, penalty):
    """rows: [(features 含 None, response), ...]，仅含仍获准的观测。"""
    penalty = Fraction(penalty)
    if not rows:
        raise EmptyWindowError("无获准观测")
    means = reference_means(rows, n_features)
    n = len(rows)
    x_imp = [
        [means[j] if r[0][j] is None else Fraction(r[0][j])
         for j in range(n_features)]
        for r in rows
    ]
    y = [Fraction(r[1]) for r in rows]
    y_bar = sum(y, Fraction(0)) / n
    xc = [[x_imp[i][j] - means[j] for j in range(n_features)]
          for i in range(n)]
    yc = [y[i] - y_bar for i in range(n)]

    gram = [
        [
            sum(xc[i][j] * xc[i][k] for i in range(n))
            + (penalty if j == k else 0)
            for k in range(n_features)
        ]
        for j in range(n_features)
    ]
    xty = [sum(xc[i][j] * yc[i] for i in range(n))
           for j in range(n_features)]
    coef = _gauss(gram, xty)
    intercept = y_bar - sum(means[j] * coef[j]
                            for j in range(n_features))
    return intercept, tuple(coef), tuple(means)


def reference_predict(rows, n_features, penalty, features):
    intercept, coef, means = reference_fit(rows, n_features, penalty)
    return intercept + sum(
        coef[j] * (means[j] if features[j] is None else Fraction(features[j]))
        for j in range(n_features)
    )
