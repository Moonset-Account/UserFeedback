"""模块异常类型。

所有面向调用方的错误都继承 :class:`ConfigCenterError`，同时是
``ValueError`` 的子类，便于按本模块语义或一般参数错误捕获。

提交阶段的任何校验失败都保证**无副作用**：不新增历史、不推进序号、
不改动组 / 覆盖 / 屏蔽标记。
"""


class ConfigCenterError(ValueError):
    """配置中心错误基类。"""


# ---------------------------------------------------------------- 输入校验 --

class InvalidNamespaceName(ConfigCenterError):
    """命名空间名字不合法。"""


class InvalidServiceName(ConfigCenterError):
    """服务名字不合法。"""


class InvalidGroupName(ConfigCenterError):
    """应用组名字或组身份不合法。"""


class InvalidRenameTarget(ConfigCenterError):
    """改名操作本身不合法，例如新旧名字相同或参数类型错误。"""


class InvalidOverrideTarget(ConfigCenterError):
    """覆盖目标不合法，例如全空的 Ident 或空 key。"""


class InvalidMaskTarget(ConfigCenterError):
    """屏蔽标记的目标不合法，例如只有服务却没有命名空间。"""


class InvalidValueType(ConfigCenterError):
    """值必须是 str / int / float / bool / None 之一（且不能是 NaN）。"""


class InvalidCommitId(ConfigCenterError):
    """提交 id 必须是非空字符串。"""


class InvalidSubscriptionId(ConfigCenterError):
    """订阅 id 必须是非空字符串。"""


class InvalidOperation(ConfigCenterError):
    """提交里出现了不认识的操作对象。"""


# ------------------------------------------------------------------ 引用 --

class UnknownGroup(ConfigCenterError):
    """引用了不存在的应用组 / 命名空间。"""


class RenameNameMismatch(ConfigCenterError):
    """``RenameGroup.old_name`` 与组当前名字不一致。"""


class UnresolvedGroupReference(ConfigCenterError):
    """路径引用无法解析到原组身份。

    典型情形：同一提交里引用的是搬迁的**目标**路径 —— 路径引用必须指向
    原组身份。
    """


class DuplicateLegacyIdentity(ConfigCenterError):
    """同一提交里同一个组被搬迁了多次。"""


class DuplicateGroupRename(ConfigCenterError):
    """同一提交里同一个新名字被作为搬迁目标出现了多次。"""


class DuplicateCreateName(ConfigCenterError):
    """同一提交里新建了同名的组。"""


class LegacyIdentityAlreadyExists(ConfigCenterError):
    """新建组使用了已存在的显式组身份。"""


class NewNameAlreadyExists(ConfigCenterError):
    """新路径在提交前已经有组，拒绝该提交。"""


class GroupNameOccupied(ConfigCenterError):
    """要新建的组名已被占用（提交前已有组，或与本次搬迁目标冲突）。"""


# ---------------------------------------------------------------- 订阅 --

class UnknownSubscription(ConfigCenterError):
    """订阅 id 从未在该配置中心登记过。"""


class DuplicateSubscriptionId(ConfigCenterError):
    """订阅 id 已被登记过。"""


class StaleCursor(ConfigCenterError):
    """游标不是 0..head 之间的整数，无法安全回放。"""
