"""本包使用的异常类型。"""


class SpecError(ValueError):
    """层参数或卷积链参数不合法（如步长、膨胀率非正，核比填充后画布还大）。"""


class PlanningError(RuntimeError):
    """在给定临时格数预算下，不存在能覆盖整幅输出的水平条带切法。"""
