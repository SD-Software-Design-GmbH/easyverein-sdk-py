from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any, TypeAlias

Reference: TypeAlias = "int | str | Mapping[str, Any]"

_REFERENCE = re.compile(r"^(?:https://easyverein\.com/api/[^/]+/(?:wastebasket/)?([a-z0-9-]+)/)?(\d+)/?$")


def to_id(reference: Reference, resource: str | None = None) -> int:
    value = reference.get("id") if isinstance(reference, Mapping) else reference
    match = None if isinstance(value, bool) else _REFERENCE.match(str(value).strip())
    if not match or int(match.group(2)) <= 0:
        shown = json.dumps(reference, default=str)
        raise ValueError(f"{shown} is neither an id nor the URL of an entry")
    url_resource, digits = match.groups()
    if resource and url_resource and url_resource != resource:
        raise ValueError(f"{value} is the URL of an entry of {url_resource}, not of {resource}")
    return int(digits)
