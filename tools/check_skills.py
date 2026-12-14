#!/usr/bin/env python3
"""Validate the two skill tiers and the symlinks that expose the shared one.

Checks, per tier: the plugin manifest exists and parses, and every
``<name>/SKILL.md`` has ``name`` + ``description`` frontmatter with ``name``
matching its directory (a mismatch loads but is confusing to invoke). Then
checks that ``.cursor/skills`` and ``.claude/skills`` still point at the shared
tier, since that is what keeps one copy from becoming three.

Run from a checkout: ``PYTHONPATH=src python3 tools/check_skills.py``
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
LINKS = (".cursor/skills", ".claude/skills")


def _check_tier(tier, plugin_dir, skills_dir, problems):
    manifest = plugin_dir / ".claude-plugin" / "plugin.json"
    if not manifest.is_file():
        problems.append(f"{tier}: missing {manifest.relative_to(REPO)}")
    else:
        try:
            meta = json.loads(manifest.read_text())
        except ValueError as e:
            problems.append(f"{tier}: {manifest.relative_to(REPO)} is not valid JSON: {e}")
        else:
            if not meta.get("name"):
                problems.append(f"{tier}: plugin.json has no 'name'")

    from aiedbg.skills import read_frontmatter

    found = 0
    for entry in sorted(os.listdir(skills_dir)):
        d = skills_dir / entry
        if not d.is_dir():
            continue
        path = d / "SKILL.md"
        if not path.is_file():
            problems.append(f"{tier}/{entry}: no SKILL.md")
            continue
        name, desc = read_frontmatter(path)
        if not name:
            problems.append(f"{tier}/{entry}: SKILL.md frontmatter has no 'name'")
        elif name != entry:
            problems.append(
                f"{tier}/{entry}: frontmatter name is {name!r}, expected {entry!r}")
        if not desc:
            problems.append(f"{tier}/{entry}: SKILL.md frontmatter has no 'description'")
        if name and desc:
            found += 1
    return found


def main():
    try:
        from aiedbg import skills
    except ImportError:
        print("cannot import aiedbg.skills; run with PYTHONPATH=src", file=sys.stderr)
        return 2

    problems = []
    tiers = skills.tier_dirs()
    if not tiers:
        problems.append("no skill tiers found at all")

    total = 0
    for tier, plugin_dir, skills_dir in tiers:
        n = _check_tier(tier, plugin_dir, skills_dir, problems)
        total += n
        print(f"{tier:10s} {n:2d} skills  {plugin_dir}")

    shared = skills.skills_dir("shared").resolve()
    for rel in LINKS:
        link = REPO / rel
        if not link.is_symlink():
            problems.append(f"{rel} is not a symlink (should point at the shared tier)")
        elif link.resolve() != shared:
            problems.append(f"{rel} -> {link.resolve()}, expected {shared}")
        else:
            print(f"{rel:18s} -> shared tier  OK")

    if problems:
        print(f"\n{len(problems)} problem(s):", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        return 1
    print(f"\nOK: {total} skills across {len(tiers)} tiers, symlinks intact")
    return 0


if __name__ == "__main__":
    sys.exit(main())
