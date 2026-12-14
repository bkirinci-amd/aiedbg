<!--
Copyright (C) 2026 Advanced Micro Devices, Inc. All Rights Reserved.
SPDX-License-Identifier: Apache-2.0
-->

# Agent skills

Two tiers, one canonical home. Both are laid out as Claude Code **plugins**
(`.claude-plugin/plugin.json` beside a `skills/` directory), which is also the
shape Cursor workspace skills and the SSW AIE marketplace use — a directory per
skill containing `SKILL.md`. So a skill here can be published with the
marketplace's `publish` tool as-is, with no repackaging.

```
skills/
├── shared/     plugin aiedbg-skills   — everyone
└── embedded/   plugin dbg-llm-skills  — the embedded debug UI assistant only
```

## Which tier does a skill belong in?

**`shared/`** holds knowledge that is true of the tooling regardless of who is
asking: board register maps, the `aiedbg` CLI, how the debug UI is put together.
A human in Cursor, a Claude Code session in this repo, and the agent inside the
browser debug UI all benefit equally.

**`embedded/`** holds procedures that only make sense *inside a live UI session*
— they refer to the Connect button, the run-state machine, the `/grid` scan
payloads, the aiegdb console pane. Handing them to a normal coding agent with no
board and no daemon would be noise at best and misleading at worst.

When in doubt: if the skill's first instruction mentions a UI control or a live
session state, it is `embedded/`; otherwise it is `shared/`.

## Who loads what

| Consumer | Mechanism |
|----------|-----------|
| Embedded debug UI assistant | `schedule_debug_server` passes `--plugin-dir` once per tier (the flag is repeatable), so it sees **both** tiers. See `_SKILL_TIERS` in `schedule_debug_server.py`. |
| Cursor / Claude Code opened on `tool/aiegdb` | `.cursor/skills` and `.claude/skills` → symlinks to `shared/skills` |
| Cursor / Claude Code opened on the AIEHLC repo | `.cursor/skills/{debug-ui-framework,aiedbg-vek280,aiedbg-vek385}` → per-skill symlinks into `shared/skills`, beside AIEHLC's own skills |
| Anything installed from a wheel | `aiedbg.skills.tier_dirs()` / `aiedbg.skills.iter_skills()`, which resolve through `importlib.resources` |

The symlinks are why the shared tier is one copy with several readers and cannot
drift. `tools/check_skills.py` verifies the `tool/aiegdb` links still point at the
canonical tier. When adding a shared skill that AIEHLC agents should see, add a
matching link under AIEHLC's `.cursor/skills/`.

## Why the canonical copy lives inside the package

It has to ship in the wheel: a repo-root `skills/` directory would be absent from
an installed aiedbg, and the embedded assistant would have no procedures to load.

## Adding a skill

1. Create `<tier>/skills/<name>/SKILL.md` with YAML frontmatter carrying `name`
   and `description` — both are required, and a file missing either is skipped
   with a warning rather than loaded half-built.
2. Keep `name` equal to the directory name.
3. Put long reference material in a sibling file (see
   `shared/skills/debug-ui-framework/reference.md`) and link to it, so the
   always-loaded `SKILL.md` stays short.
4. Run `python3 tools/check_skills.py` to confirm it parses and the symlinks are
   intact.
