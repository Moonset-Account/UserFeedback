"""Loading helpers for JSON specifications."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping

from .model import ConfigSpec


def load_spec_dict(path: str | Path) -> Mapping[str, Any]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def load_config_spec(path: str | Path) -> ConfigSpec:
    return ConfigSpec.from_dict(load_spec_dict(path))
