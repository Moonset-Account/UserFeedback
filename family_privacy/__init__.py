"""family_privacy: 虚构家庭关系图的发布前隐私检查库。

库围绕一个纯防御性问题设计: 在一张最多九人的虚构亲属图上, 选择年龄粗化
层次和需要隐去的边, 使每个受保护的合成背景角色在公开图里都至少能落到
``required_candidates`` 个不同顶点, 同时所有已获同意公开的亲属事实保持可见。

公开 API 见各子模块的文档字符串, 并通过本包顶层重新导出。
"""

from .age import (
    AgeLevel,
    AgeScheme,
    default_age_scheme,
    bands_compatible,
    WILDCARD_AGE,
)
from .model import (
    FamilyGraph,
    KinEdge,
    Person,
    Role,
    Snippet,
)
from .publish import (
    PublishedEdge,
    PublishedGraph,
    PublishedVertex,
    PublishPlan,
    count_candidates,
    enumerate_embeddings,
    minimum_cost_publication,
)
from .examples import local_neighbor_demo, LocalNeighborDemo

__all__ = [
    # 输入模型
    "FamilyGraph",
    "KinEdge",
    "Person",
    "Role",
    "Snippet",
    # 年龄粗化
    "AgeLevel",
    "AgeScheme",
    "default_age_scheme",
    "bands_compatible",
    "WILDCARD_AGE",
    # 发布与检查
    "PublishedEdge",
    "PublishedGraph",
    "PublishedVertex",
    "PublishPlan",
    "count_candidates",
    "enumerate_embeddings",
    "minimum_cost_publication",
    # 局部邻居样例
    "local_neighbor_demo",
    "LocalNeighborDemo",
]
