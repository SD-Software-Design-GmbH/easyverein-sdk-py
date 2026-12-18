from __future__ import annotations

import html
import json
import re
import sys
import urllib.request
from pathlib import Path
from typing import Any

SPEC_URL = "https://easyverein.com/api/v3.0/openapi.json"
CHANGELOG = Path(__file__).parent.parent / "CHANGELOG.md"
FIRST_DATE = "2026-12-15"
INTRO = (
    "# Changelog\n\n## API changes\n\n"
    "Changes of the easyVerein API that concern this SDK, taken from the "
    "[API changelog](https://docs.easyverein.com/api/changelog). The types are updated with each of them.\n"
)


def load_spec(source: str | None) -> dict[str, Any]:
    if source:
        return json.loads(Path(source).read_text(encoding="utf-8"))
    with urllib.request.urlopen(SPEC_URL, timeout=120) as response:
        return json.load(response)


def plain(fragment: str) -> str:
    text = re.sub(r"\[<span id=\"(?:new|breaking)\">[^<]*</span>\]\s*", "", fragment)
    text = re.sub(r"</?code>", "`", text)
    text = re.sub(r"<[^>]+>", "", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


def resources(spec: dict[str, Any]) -> set[str]:
    names = set()
    for path in spec["paths"]:
        match = re.fullmatch(r"/api/v3\.0/([a-z0-9-]+)/?", path)
        if match:
            names.add(match.group(1))
    return names


def changes(spec: dict[str, Any]) -> dict[str, list[str]]:
    description = spec.get("info", {}).get("description", "")
    known = resources(spec)
    days: dict[str, list[str]] = {}
    for block in re.split(r"<h2>Changes ", description)[1:]:
        match = re.match(r"(\d{2})\.(\d{2})\.(\d{4}):</h2>", block)
        if not match:
            continue
        day = f"{match.group(3)}-{match.group(2)}-{match.group(1)}"
        lines = []
        for endpoint, items in re.findall(r"<h4>([^<:]+):?</h4>\s*<ul>(.*?)</ul>", block, re.S):
            endpoint = endpoint.strip()
            if endpoint not in known:
                continue
            for item in re.findall(r"<li>(.*?)</li>", items, re.S):
                mark = ""
                if 'id="breaking"' in item:
                    mark = "**Breaking:** "
                elif 'id="new"' in item:
                    mark = "**New:** "
                lines.append(f"- `{endpoint}`: {mark}{plain(item)}")
        if lines:
            days[day] = lines
    return days


def main() -> None:
    spec = load_spec(sys.argv[1] if len(sys.argv) > 1 else None)
    existing = CHANGELOG.read_text(encoding="utf-8") if CHANGELOG.exists() else INTRO
    known_days = set(re.findall(r"^### (\d{4}-\d{2}-\d{2})$", existing, re.M))
    newest = max(known_days, default=None)
    new_days = {
        day: lines
        for day, lines in changes(spec).items()
        if day not in known_days and day >= FIRST_DATE and (newest is None or day > newest)
    }
    if not new_days:
        print("No new API changes")
        return
    section = "\n".join(
        f"### {day}\n\n" + "\n".join(lines) + "\n" for day, lines in sorted(new_days.items(), reverse=True)
    )
    head, _, rest = existing.partition("\n### ")
    tail = f"\n### {rest}" if rest else ""
    CHANGELOG.write_text(f"{head.rstrip()}\n\n{section}{tail}", encoding="utf-8")
    print(section)


if __name__ == "__main__":
    main()
