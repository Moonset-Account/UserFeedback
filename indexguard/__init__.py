"""indexguard -- offline review of date candidates behind a published index.

Public API (see README.md for usage):

    BusinessCalendar   -- caller-supplied calculation calendar of business days
    Source subclasses  -- Days, Between, Weekdays, Months (+ Months.quarter)
    Item, Link, Order  -- one index entry and the joins/orders between entries
    Schema             -- a set of entries reviewed together
    Evaluation         -- per-item day candidates for one schema
    review(...)        -- compare before/after a proposed schema
    ReviewReport       -- newly-unique items, critical sets, unsat notes
    find_critical_set  -- minimal supporting set for a single item
    evaluate           -- evaluate one schema on its own

Nothing here reads the clock, the network or the filesystem.
"""

from .core import (
    BadConstraintError,
    Between,
    BusinessCalendar,
    CalendarError,
    CriticalSet,
    Date,
    Days,
    Evaluation,
    Group,
    IndexGuardError,
    Item,
    ItemEvaluation,
    Link,
    Months,
    NewlyUnique,
    Order,
    RemovalCheck,
    ReviewReport,
    Schema,
    Source,
    Weekdays,
    WEEKDAY_NAMES,
    evaluate,
    find_critical_set,
    review,
)

__all__ = [
    "BadConstraintError",
    "Between",
    "BusinessCalendar",
    "CalendarError",
    "CriticalSet",
    "Date",
    "Days",
    "Evaluation",
    "Group",
    "IndexGuardError",
    "Item",
    "ItemEvaluation",
    "Link",
    "Months",
    "NewlyUnique",
    "Order",
    "RemovalCheck",
    "ReviewReport",
    "Schema",
    "Source",
    "Weekdays",
    "WEEKDAY_NAMES",
    "evaluate",
    "find_critical_set",
    "review",
]

__version__ = "1.0.0"
