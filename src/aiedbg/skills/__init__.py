"""Agent skills shipped with aiedbg, in two tiers.

``shared`` is loaded by everything: Cursor, Claude Code in this repo, and the
embedded debug UI assistant. ``embedded`` is loaded only by the embedded
assistant, because its procedures assume a live UI session.

Both tiers are Claude Code plugin directories, so a consumer either points
``--plugin-dir`` at them or reads ``SKILL.md`` files directly. Resolution goes
through :mod:`importlib.resources` so it works from an installed wheel and not
just a checkout. See ``README.md`` in this directory.
"""

from __future__ import annotations

import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterator, Tuple

#: Tier names, in the order a consumer should present them: shared knowledge
#: first, session-specific procedures second.
TIERS = ("shared", "embedded")

_RE_FM_KEY = re.compile(r"^(name|description):\s*(.*)$")


@lru_cache(maxsize=1)
def _root() -> Path:
    try:
        from importlib.resources import files
    except ImportError:  # Python 3.8
        return Path(__file__).resolve().parent
    return Path(str(files("aiedbg.skills")))


def plugin_dir(tier: str) -> Path:
    """Directory to hand to ``claude --plugin-dir`` for *tier*."""
    if tier not in TIERS:
        raise ValueError(f"unknown skill tier {tier!r}; expected one of {TIERS}")
    return _root() / tier


def skills_dir(tier: str) -> Path:
    """Directory holding ``<name>/SKILL.md`` for *tier*."""
    return plugin_dir(tier) / "skills"


def tier_dirs() -> list[tuple[str, Path, Path]]:
    """``(tier, plugin_dir, skills_dir)`` for every tier present on disk.

    Tiers that are missing are skipped rather than raising, so a partial
    install degrades to fewer skills instead of failing to start.
    """
    out = []
    for tier in TIERS:
        sd = skills_dir(tier)
        if sd.is_dir():
            out.append((tier, plugin_dir(tier), sd))
    return out


def read_frontmatter(path: os.PathLike | str) -> Tuple[str, str]:
    """Pull ``(name, description)`` out of a SKILL.md YAML header.

    Deliberately a hand-rolled scan rather than a YAML dependency: the header is
    a fixed two-key shape and this has to work in a stdlib-only process. Handles
    a leading copyright comment before the ``---`` fence and folded continuation
    lines on ``description``.

    Returns ``("", "")`` when the file does not match the expected shape, so a
    malformed skill is skipped rather than half-loaded.
    """
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read(8192)
    except OSError:
        return "", ""
    start = text.find("---")
    if start < 0:
        return "", ""
    end = text.find("\n---", start + 3)
    if end < 0:
        return "", ""

    name = desc = ""
    key = None
    for line in text[start + 3:end].splitlines():
        m = _RE_FM_KEY.match(line)
        if m:
            key = m.group(1)
            if key == "name":
                name = m.group(2).strip()
            else:
                desc = m.group(2).strip()
        elif key == "description" and line.startswith((" ", "\t")):
            desc = (desc + " " + line.strip()).strip()
        elif line.strip():
            key = None
    return name, desc


def iter_skills(tier: str | None = None) -> Iterator[Tuple[str, str, str, Path]]:
    """Yield ``(tier, name, description, path)`` for every well-formed skill.

    Pass *tier* to restrict to one tier; the default walks all of them in
    :data:`TIERS` order.
    """
    wanted = TIERS if tier is None else (tier,)
    for t, _plugin, sd in tier_dirs():
        if t not in wanted:
            continue
        for entry in sorted(os.listdir(sd)):
            path = sd / entry / "SKILL.md"
            if not path.is_file():
                continue
            name, desc = read_frontmatter(path)
            if name and desc:
                yield t, name, desc, path


__all__ = [
    "TIERS", "plugin_dir", "skills_dir", "tier_dirs", "read_frontmatter",
    "iter_skills",
]
