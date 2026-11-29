"""mountscope -- a pure, data-only inspection of mount scopes.

The same read-only sample directory is attached at two positions of an
application.  Operators compare the effective object and the actually writable
range at each position before and after a change.

Public API
----------

Input / validation::

    parse_scenario(mapping) -> Scenario
    load_scenario(path) -> Scenario
    scenario_from_json(payload) -> Scenario
    InputError

Resolution::

    resolve(scenario) -> Resolution           # mount roots, issues, masks
    covering_root(scenario, virtual_path) -> MountRoot | None

Inspection and write decisions::

    inspect_path(scenario, virtual_path) -> Inspection
    decide_write(scenario, virtual_path, mode="auto") -> Decision
    decide_modes(scenario, virtual_path) -> tuple[Decision, ...]
    alias_groups(scenario, virtual_paths) -> tuple[AliasGroup, ...]
    compare_paths(scenario, left, right) -> AliasComparison
    analyse(scenario) -> ScenarioReport

Before/after::

    compare_scenarios(before, after) -> ChangeReport

The module is pure: it performs no filesystem access other than the optional
read in :func:`load_scenario`, follows no symlinks and runs no code from the
data.  Every result is an immutable dataclass that can be turned into a plain
dict with ``to_dict()`` for JSON output.
"""

from .analysis import (
    DENY_ALREADY_EXISTS,
    DENY_DIRECTORY,
    DENY_HOST_READ_ONLY,
    DENY_MASKED,
    DENY_NO_MOUNT,
    DENY_NOTHING_TO_OVERWRITE,
    DENY_PARENT_MISSING,
    DENY_PARENT_NOT_DIRECTORY,
    DENY_READ_ONLY_MOUNT,
    OVERWRITE_HOST,
    OVERWRITE_UPPER,
    CREATE_IN_UPPER,
    DEFAULT_MODES,
    alias_groups,
    analyse,
    compare_paths,
    decide_modes,
    decide_write,
    inspect_path,
)
from .changes import compare_scenarios
from .loader import load_scenario, scenario_from_json, scenario_from_mapping
from .model import (
    KIND_DIR,
    KIND_FILE,
    KIND_MISSING,
    LAYER_HOST,
    LAYER_MASK,
    LAYER_NONE,
    LAYER_UPPER,
    MODE_AUTO,
    MODE_CREATE,
    MODE_OVERWRITE,
    MODES,
    WRITES_HOST,
    WRITES_NONE,
    WRITES_UPPER,
    AliasComparison,
    AliasGroup,
    ChangeReport,
    Decision,
    Entry,
    InputError,
    Inspection,
    Mask,
    Mount,
    MountRoot,
    Resolution,
    Scenario,
    ScenarioReport,
    TargetDelta,
    UpperFile,
    ancestors,
    depth,
    is_strictly_under,
    is_under,
    join_path,
    normalize_path,
    overlaps,
    parent_path,
    relative_path,
)
from .parser import parse_scenario
from .resolve import (
    covering_mask,
    covering_root,
    ineffective_propagations,
    resolve,
    root_exactly_at,
    roots_covering,
)

__all__ = [
    # Constants
    "KIND_DIR",
    "KIND_FILE",
    "KIND_MISSING",
    "LAYER_HOST",
    "LAYER_MASK",
    "LAYER_NONE",
    "LAYER_UPPER",
    "MODE_AUTO",
    "MODE_CREATE",
    "MODE_OVERWRITE",
    "MODES",
    "WRITES_HOST",
    "WRITES_NONE",
    "WRITES_UPPER",
    "CREATE_IN_UPPER",
    "OVERWRITE_HOST",
    "OVERWRITE_UPPER",
    "DENY_ALREADY_EXISTS",
    "DENY_DIRECTORY",
    "DENY_HOST_READ_ONLY",
    "DENY_MASKED",
    "DENY_NO_MOUNT",
    "DENY_NOTHING_TO_OVERWRITE",
    "DENY_PARENT_MISSING",
    "DENY_PARENT_NOT_DIRECTORY",
    "DENY_READ_ONLY_MOUNT",
    "DEFAULT_MODES",
    # Path helpers
    "normalize_path",
    "is_under",
    "is_strictly_under",
    "depth",
    "parent_path",
    "ancestors",
    "join_path",
    "relative_path",
    "overlaps",
    # Records
    "AliasComparison",
    "AliasGroup",
    "ChangeReport",
    "Decision",
    "Entry",
    "Inspection",
    "Mask",
    "Mount",
    "MountRoot",
    "Resolution",
    "Scenario",
    "ScenarioReport",
    "TargetDelta",
    "UpperFile",
    # Errors
    "InputError",
    # Functions
    "alias_groups",
    "analyse",
    "compare_paths",
    "compare_scenarios",
    "covering_root",
    "decide_modes",
    "decide_write",
    "inspect_path",
    "load_scenario",
    "covering_mask",
    "ineffective_propagations",
    "parse_scenario",
    "resolve",
    "root_exactly_at",
    "roots_covering",
    "scenario_from_json",
    "scenario_from_mapping",
]

__version__ = "1.0.0"
