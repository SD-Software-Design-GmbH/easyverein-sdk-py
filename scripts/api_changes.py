from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

SPEC_URL = "https://easyverein.com/api/v3.0/openapi.json"
CHANGELOG = Path(os.environ.get("CHANGELOG_PATH", Path(__file__).parent.parent / "CHANGELOG.md"))
FIRST_DATE = os.environ.get("CHANGELOG_FIRST_DATE", "2026-12-15")
SECTION = "## API changes"
INTRO = (
    "Changes of the easyVerein API, taken from the "
    "[API changelog](https://docs.easyverein.com/api/changelog). The types follow each of them."
)
TOKEN = re.compile(r"<(/?)([a-zA-Z0-9]+)([^>]*)>|([^<]+)")
DATE = re.compile(r"Changes (\d{2})\.(\d{2})\.(\d{4})")
MARK = re.compile(r"^\[(new|breaking)\]\s*", re.IGNORECASE)
BREAKING = re.compile(r"\[breaking\]\s*", re.IGNORECASE)
ENTITIES = {
    "amp": "&",
    "lt": "<",
    "gt": ">",
    "quot": '"',
    "apos": "'",
    "nbsp": " ",
    "ndash": "–",
    "mdash": "—",
    "lcub": "{",
    "rcub": "}",
    "auml": "ä",
    "ouml": "ö",
    "uuml": "ü",
    "Auml": "Ä",
    "Ouml": "Ö",
    "Uuml": "Ü",
    "szlig": "ß",
}


def load_spec(source: str | None) -> dict[str, Any]:
    if source:
        return json.loads(Path(source).read_text(encoding="utf-8"))
    with urllib.request.urlopen(SPEC_URL, timeout=120) as response:
        return json.load(response)


def unescape(text: str) -> str:
    def replace(match: re.Match[str]) -> str:
        name = match.group(1)
        if name.startswith("#x") or name.startswith("#X"):
            return chr(int(name[2:], 16))
        if name.startswith("#"):
            return chr(int(name[1:]))
        return ENTITIES.get(name, match.group(0))

    return re.sub(r"&(#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z]+);", replace, text)


def clean(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def protect(text: str) -> str:
    parts = text.split("`")
    for index in range(0, len(parts), 2):
        parts[index] = parts[index].replace("<", "&lt;").replace(">", "&gt;")
    return "`".join(parts)


def entries(description: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    day = ""
    endpoint = ""
    new_endpoint = False
    capture: str | None = None
    buffer = ""
    depth = 0
    endpoint_depth = -1
    item: list[str] | None = None
    for closing, tag, _attributes, text in TOKEN.findall(description):
        tag = tag.lower()
        if text:
            if capture is not None:
                buffer += unescape(text)
            elif item is not None:
                item.append(unescape(text))
            continue
        if tag in ("h2", "h4") and not closing:
            capture, buffer = tag, ""
        elif tag in ("h2", "h4") and closing and capture == tag:
            heading = clean(buffer)
            capture = None
            if tag == "h2":
                match = DATE.search(heading)
                day = f"{match.group(3)}-{match.group(2)}-{match.group(1)}" if match else ""
                endpoint = ""
            else:
                marked = MARK.match(heading)
                new_endpoint = bool(marked and marked.group(1).lower() == "new")
                endpoint = MARK.sub("", heading).rstrip(":").strip()
                endpoint_depth = depth
        elif tag == "ul":
            depth += -1 if closing else 1
        elif (
            tag == "li" and not closing and item is None and endpoint and day and depth == endpoint_depth + 1
        ):
            item = []
        elif tag == "li" and closing and item is not None and depth == endpoint_depth + 1:
            text_value = clean("".join(item))
            item = None
            if not text_value:
                continue
            mark = ""
            if BREAKING.search(text_value):
                mark = "**Breaking:** "
            elif MARK.match(text_value):
                mark = "**New:** "
            content = clean(BREAKING.sub("", MARK.sub("", text_value)))
            label = f"`{endpoint}` (new endpoint)" if new_endpoint else f"`{endpoint}`"
            found.append((day, f"- {label}: {mark}{protect(content)}"))
        elif tag == "code" and item is not None:
            item.append("`")
        elif tag in ("br", "li", "p") and item is not None:
            item.append(" ")
    return found


def read_section(text: str) -> tuple[str, dict[str, list[str]]]:
    head, _, section = text.partition(SECTION)
    days: dict[str, list[str]] = {}
    current = None
    for line in section.splitlines():
        match = re.fullmatch(r"### (\d{4}-\d{2}-\d{2})", line.strip())
        if match:
            current = days.setdefault(match.group(1), [])
        elif current is not None and line.startswith("- "):
            current.append(line)
    return (head.rstrip() or "# Changelog"), days


def update(text: str, description: str) -> tuple[str, int]:
    head, days = read_section(text)
    added = 0
    for day, line in entries(description):
        if day < FIRST_DATE:
            continue
        lines = days.setdefault(day, [])
        if line not in lines:
            lines.append(line)
            added += 1
    body = "\n".join(f"### {day}\n\n" + "\n".join(days[day]) + "\n" for day in sorted(days, reverse=True))
    return f"{head}\n\n{SECTION}\n\n{INTRO}\n\n{body}".rstrip() + "\n", added


def main() -> None:
    spec = load_spec(sys.argv[1] if len(sys.argv) > 1 else None)
    existing = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.exists() else ""
    text, added = update(existing, spec.get("info", {}).get("description", ""))
    if text != existing:
        CHANGELOG.write_text(text, encoding="utf-8")
    print(f"{added} new API changes")


if __name__ == "__main__":
    main()
