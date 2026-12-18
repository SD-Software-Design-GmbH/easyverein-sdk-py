from __future__ import annotations

import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

SPEC_URL = "https://easyverein.com/api/v3.0/openapi.json"
PATH_PREFIX = "/api/v3.0/"
OUTPUT = Path(__file__).parent.parent / "src" / "easyverein" / "types.py"
OWN_PARAMETERS = {"limit", "page", "query", "show_count", "endpoint"}
ADDED_FIELDS: dict[str, dict[str, dict[str, Any]]] = {
    "contact-details-custom-field-assignment": {
        "address_object": {"type": "integer"},
        "value": {"type": "string"},
    },
    "event-custom-field-assignment": {"event_object": {"type": "integer"}, "value": {"type": "string"}},
    "inventory-object-custom-field-assignment": {
        "inventory_object": {"type": "integer"},
        "value": {"type": "string"},
    },
    "member-custom-field-assignment": {"user_object": {"type": "integer"}, "value": {"type": "string"}},
    "member-group-assignment": {"user_object": {"type": "integer"}},
    "participation": {"participation_event": {"type": "integer"}},
}
REQUIRED_FIELDS = {
    "contact-details-custom-field-assignment": ["address_object", "custom_field"],
    "member": ["contact_details", "email_or_user_name"],
    "member-custom-field-assignment": ["user_object", "custom_field"],
    "member-group": ["name", "color"],
    "member-group-assignment": ["user_object", "member_group"],
    "participation": ["participation_event", "participation_address"],
    "task": ["name"],
}
TIMESTAMP_FILTER = re.compile(r"^(created_at|updated_at)(__\w+)?$")

components: dict[str, Any] = {}


def load_spec(source: str | None) -> dict[str, Any]:
    if source:
        return json.loads(Path(source).read_text(encoding="utf-8"))
    with urllib.request.urlopen(SPEC_URL, timeout=120) as response:
        return json.load(response)


def resolve(schema: dict[str, Any] | None, seen: frozenset[str] = frozenset()) -> dict[str, Any]:
    schema = schema or {}
    if "$ref" not in schema:
        return schema
    name = schema["$ref"].rsplit("/", 1)[-1]
    if name in seen:
        return {}
    rest = {key: value for key, value in schema.items() if key != "$ref"}
    return {**resolve(components.get(name), seen | {name}), **rest}


def enum_values(schema: dict[str, Any]) -> list[Any] | None:
    values = schema.get("enum")
    if isinstance(values, dict):
        values = list(values.values())
    if values and all(isinstance(value, (str, int)) and not isinstance(value, bool) for value in values):
        return list(dict.fromkeys(values))
    return None


def union(types: list[str]) -> str:
    unique = list(dict.fromkeys(part for type_ in types for part in split_union(type_)))
    if "Any" in unique:
        return "Any"
    literals = [part[8:-1] for part in unique if part.startswith("Literal[")]
    others = [part for part in unique if not part.startswith("Literal[")]
    merged = ([f"Literal[{', '.join(dict.fromkeys(literals))}]"] if literals else []) + others
    if "None" in merged:
        merged = [part for part in merged if part != "None"] + ["None"]
    return " | ".join(merged)


def split_union(type_: str) -> list[str]:
    parts, depth, current = [], 0, ""
    for index, character in enumerate(type_):
        depth += {"[": 1, "]": -1}.get(character, 0)
        if depth == 0 and type_.startswith(" | ", index):
            parts.append(current)
            current = ""
            continue
        if depth == 0 and current == "" and character in " |":
            continue
        current += character
    return [*parts, current] if current else parts


def type_of(raw: dict[str, Any] | None, output: bool, depth: int = 0) -> str:
    schema = resolve(raw)
    if depth > 4:
        return "Any"
    nullable = ["None"] if schema.get("nullable") else []
    variants = schema.get("oneOf") or schema.get("anyOf")
    if variants:
        return union([type_of(variant, output, depth + 1) for variant in variants] + nullable)
    if len(schema.get("allOf") or []) == 1:
        return union([type_of(schema["allOf"][0], output, depth + 1)] + nullable)
    if schema.get("enum") == [None]:
        return "None"
    values = enum_values(schema)
    if values:
        return union([f"Literal[{', '.join(repr(value) for value in values)}]"] + nullable)
    if schema.get("type") == "array":
        return union([f"list[{type_of(schema.get('items'), output, depth + 1)}]"] + nullable)
    if schema.get("type") == "object" or "properties" in schema:
        return union(["dict[str, Any]"] + nullable)
    number = "int" if output else "int | str"
    decimal = "float" if output else "float | str"
    base = {"string": "str", "boolean": "bool", "integer": number, "number": decimal, "double": decimal}
    return union([base.get(schema.get("type", ""), "Any")] + nullable)


def class_name(resource: str, suffix: str) -> str:
    return "".join(part.capitalize() for part in re.split(r"[^a-zA-Z0-9]+", resource) if part) + suffix


def typed_dict(
    name: str,
    fields: dict[str, str],
    total: bool,
    required: list[str] | None = None,
    input_type: bool = False,
) -> str:
    if not fields:
        return f'{name} = TypedDict("{name}", {{}})\n'
    lines = []
    for field in sorted(fields):
        type_ = fields[field]
        if not total and field in (required or []):
            type_ = f"Required[{type_}]"
        elif not total and input_type and not type_.endswith("None"):
            type_ = f"{type_} | None"
        lines.append(f"        {json.dumps(field)}: {type_},")
    flag = "" if total else ", total=False"
    return f'{name} = TypedDict(\n    "{name}",\n    {{\n' + "\n".join(lines) + f"\n    }}{flag},\n)\n"


def filter_type(name: str, raw: dict[str, Any] | None) -> str:
    schema = resolve(raw)
    if TIMESTAMP_FILTER.match(name):
        return "str | datetime"
    if name.endswith("__isnull"):
        return "bool"
    if name.endswith("__in") or schema.get("type") == "array":
        return "str | Sequence[str | int]"
    if name in ("search", "ordering"):
        return "str"
    if schema.get("type") == "boolean":
        return "bool"
    if enum_values(schema):
        return type_of(schema, False)
    return "str | int"


def filters(operation: dict[str, Any]) -> dict[str, str]:
    return {
        parameter["name"]: filter_type(parameter["name"], parameter.get("schema"))
        for parameter in operation.get("parameters", [])
        if parameter.get("in") == "query" and parameter["name"] not in OWN_PARAMETERS
    }


def body_fields(operation: dict[str, Any] | None, name: str) -> dict[str, str] | None:
    if not operation:
        return None
    content = operation.get("requestBody", {}).get("content", {})
    schema = resolve(content.get("application/json", {}).get("schema"))
    properties = {
        field: value
        for field, value in (schema.get("properties") or {}).items()
        if not resolve(value).get("readOnly")
    }
    properties.update(ADDED_FIELDS.get(name, {}))
    return {field: type_of(value, False) for field, value in properties.items()}


def answer_fields(operation: dict[str, Any] | None) -> dict[str, str] | None:
    content = (operation or {}).get("responses", {}).get("200", {}).get("content", {})
    properties = resolve(content.get("application/json", {}).get("schema")).get("properties")
    if not properties:
        return None
    return {field: type_of(value, True) for field, value in properties.items()}


def detail_path(paths: dict[str, Any], name: str, prefix: str = "") -> str | None:
    for placeholder in ("{id}/", "{id}", "{pk}/", "{pk}"):
        path = f"{PATH_PREFIX}{prefix}{name}/{placeholder}"
        if path in paths:
            return path
    return None


def resources(paths: dict[str, Any]) -> list[tuple[str, dict[str, Any], dict[str, Any]]]:
    found = []
    for path, item in paths.items():
        name = path[len(PATH_PREFIX) :].rstrip("/")
        detail = paths.get(detail_path(paths, name) or "")
        if re.fullmatch(r"[a-z0-9-]+", name) and "get" in item and detail and "get" in detail:
            found.append((name, item, detail))
    return sorted(found, key=lambda entry: entry[0])


def render(spec: dict[str, Any]) -> str:
    paths = spec["paths"]
    found = resources(paths)
    blocks = []
    for name, listing, detail in found:
        blocks.append(typed_dict(class_name(name, "Filter"), filters(listing["get"]), total=False))
        create = body_fields(listing.get("post"), name)
        if create is not None:
            blocks.append(
                typed_dict(class_name(name, "Create"), create, False, REQUIRED_FIELDS.get(name), True)
            )
        update = body_fields(detail.get("patch"), name)
        if update is not None:
            blocks.append(typed_dict(class_name(name, "Update"), update, total=False, input_type=True))
        answer = answer_fields(detail.get("get"))
        if answer is not None:
            blocks.append(typed_dict(class_name(name, ""), answer, total=False))

    filter_names = "\n".join(
        f"    {json.dumps(name)}: frozenset({sorted(filters(listing['get']))!r}),"
        for name, listing, _ in found
    )
    restorable = sorted(
        name
        for name, _, _ in found
        if "patch" in paths.get(detail_path(paths, name, "wastebasket/") or "", {})
    )
    resource_literal = "\n".join(f"    {json.dumps(name)}," for name, _, _ in found)
    restorable_literal = "\n".join(f"    {json.dumps(name)}," for name in restorable)
    header = f"""from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal, Required, TypedDict

GENERATED_FROM = "{SPEC_URL}"

ResourceName = Literal[
{resource_literal}
]

FILTER_NAMES: dict[str, frozenset[str]] = {{
{filter_names}
}}

RESTORABLE: frozenset[str] = frozenset({restorable!r})

RestorableResourceName = Literal[
{restorable_literal}
]


"""
    return header + "\n\n".join(blocks)


def main() -> None:
    global components
    spec = load_spec(sys.argv[1] if len(sys.argv) > 1 else None)
    components = spec.get("components", {}).get("schemas", {})
    OUTPUT.write_text(render(spec), encoding="utf-8")
    print(f"{len(resources(spec['paths']))} resources written")


if __name__ == "__main__":
    main()
