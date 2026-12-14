# AIEHLC import provenance

Imported on 2026-12-14 from the committed `tool/aiegdb/` subtree of
`../aiehlc_aiesim`, branch `aiedbg-aiehlc`:

- Source commit: `c09b2c51a3ba3f38da6605574f0c256a58bb462e`
- Source subtree: `aaa4ddc670fca5af2fce20959c49a2dac125bd84`
- Previous standalone commit: `f318ea6ff4a5d02953b4179e425b9340e98d904c`

The source was read using `git archive`; its checkout, branch, index, and
uncommitted work were not modified. Active uncommitted debugger edits there
are not part of this import.

The import adopts the source's src layout, firmware, tools, documentation,
and tests. Existing local Claude and MCP configuration is retained.
Standalone adjustments update the README installation paths and package URLs,
and ignore local coding-agent state. Two validation fixes round the timeline's
upper percentile index outward (preserving the last interval in small traces)
and require an explicit `AIEDBG_TESTKERNEL_WORK` for the external fixture test
instead of implicitly using an unrelated machine-local build.

Validation: `python3 -m pytest -q` (607 passed, 26 skipped),
`PYTHONPATH=src python3 tools/check_skills.py` (13 skills), and
`python3 -m pip wheel --no-deps --wheel-dir /tmp/aiedbg-wheels .`.
Hardware-dependent and unavailable-fixture tests were not exercised.
