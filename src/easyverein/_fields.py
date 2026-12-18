from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import TypeAlias

FieldSelection: TypeAlias = Sequence[str | Mapping[str, "FieldSelection"]]

_FIELD_NAME = re.compile(r"[a-z][a-z0-9_]*", re.IGNORECASE)


def to_query(selection: FieldSelection) -> str:
    if isinstance(selection, str) or len(selection) == 0:
        raise ValueError("The field selection is empty or not a list")
    parts: list[str] = []
    for entry in selection:
        if isinstance(entry, str):
            parts.append(_check_name(entry))
        else:
            parts.extend(f"{_check_name(relation)}{to_query(nested)}" for relation, nested in entry.items())
    return "{" + ",".join(parts) + "}"


def _check_name(name: str) -> str:
    if not _FIELD_NAME.fullmatch(name):
        raise ValueError(f'"{name}" is not a field name')
    return name
