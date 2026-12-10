"""The built-in user guide: ``guide.md`` next to this file, shown by topic with ``/guide``.

One text, two places: the same file is linked from the README and shipped inside the package,
so what the terminal shows cannot drift from what the repository documents. A topic is a
``## Heading`` section; its name is the heading in lowercase.
"""

from __future__ import annotations

from importlib import resources


def full_text() -> str:
    return resources.files("abel_core").joinpath("guide.md").read_text(encoding="utf-8")


def topics() -> dict[str, str]:
    """Topic name -> that section's Markdown (heading included), in the guide's order."""
    found: dict[str, str] = {}
    name, lines, in_code = None, [], False
    for line in full_text().splitlines():
        if line.lstrip().startswith("```"):
            in_code = not in_code
        if line.startswith("## ") and not in_code:
            if name is not None:
                found[name] = "\n".join(lines).rstrip() + "\n"
            name, lines = line[3:].strip().lower(), []
        if name is not None:
            lines.append(line)
    if name is not None:
        found[name] = "\n".join(lines).rstrip() + "\n"
    return found


def summary(section: str) -> str:
    """The first sentence under a topic's heading: what the topic is about."""
    for line in section.splitlines()[1:]:
        if line.strip():
            return line.strip()
    return ""
