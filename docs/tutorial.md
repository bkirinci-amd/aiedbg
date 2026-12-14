# aiedbg tutorial

Install aiedbg, then open the debug UI on a built AIEHLC or aiebaremetal app.
Needs Python 3.10+ for the MCP servers.

## 1. Install

From the AIEHLC repo root:

```bash
script/install_aiegdb.sh             # editable: edits apply with no reinstall
export PATH="$HOME/.local/bin:$PATH" # if the script warns it is not on PATH (add to your profile)
```

Check it:

```bash
script/install_aiegdb.sh --check     # must name this checkout's tool/aiegdb
aiedbg-ui --help
```

In a venv the script installs into the venv; set `PYTHON=/path/to/venv/bin/python`
to pick one explicitly. Without installing, `export PATH="$PWD/tool/aiegdb/bin:$PATH"`
gives the same commands.

## 2. Configure

Only needed for live hardware.

```bash
aiedbg-config                     # writes template ~/.aiedbg_env
vim ~/.aiedbg_env                 # edit the template
```

Replace `CHANGEME` with your board host:

```bash
export USERNAME="${USERNAME:-you}"
export VEK385IP="${VEK385IP:-CHANGEME}"
export AIEDBG_TARGET="${AIEDBG_TARGET:-xsdb://$VEK385IP:3121}"
[ -n "$XILINX_VITIS" ] || source /proj/xbuilds/HEAD_daily_latest/installs/lin64/HEAD/Vitis/settings64.sh
```

## 3. Open an app

```bash
# from the AIEHLC repo root, after a build
aiedbg-ui aout/worklocal --open --no-password

# from inside the app: the current directory is the app
cd aout/worklocal                          # or an aiebaremetal example dir
aiedbg-ui --open --no-password
```

## 4. aiebaremetal

```bash
aiedbg-ui --app /path/to/aiebaremetal/example/testkernel \
  --device vek385 --open --no-password

# every app under a tree, switchable in the UI
aiedbg-ui --app-root /path/to/aiebaremetal/example \
  --device vek385 --open --no-password
```

## Flags

| Flag | Effect |
|------|--------|
| `--open` | Open a browser at the URL |
| `--no-password` | No access token |
| `--device pal\|vek385\|vek280\|vck190` | Register offsets and decoding |
| `--target xsdb://HOST:3121` | JTAG target; else `$AIEDBG_TARGET`, then `~/.aiedbg_env` |
| `--sim-only` | No board: hide the board controls |
| `--app-root DIR` | Repeatable, to scan several trees |
| `--port N` | Require exactly port N, instead of 8091-and-upward |

Every `aiedbg-ui` option, and every other installed command:
[commands.md](commands.md).

## Run without installing

```bash
export PATH="$PWD/tool/aiegdb/bin:$PATH"   # wrappers for every command
aiedbg-ui aout/worklocal --open --no-password

# or a plain script path
python3 tool/aiegdb/src/aiedbg/debugui/schedule_debug_server.py \
  aout/worklocal --open --no-password
```

## Tests

```bash
cd tool/aiegdb
python3 -m pytest                       # no install needed
python3 -m pytest tests/debugui -v      # debug UI only
PYTHONPATH=src python3 tools/check_skills.py
```

## Troubleshooting

| Symptom | Fix |
|---------|-----|
| `install_aiegdb.sh --check` names another checkout, or `No module named 'aiedbg.debugui'` | Rerun `script/install_aiegdb.sh`; if a non-editable copy persists, `python3 -m pip uninstall aiedbg` until none remain, then rerun |
| `install_aiegdb.sh` refuses: externally managed | `python3 -m venv ~/.venvs/aiegdb && PYTHON=~/.venvs/aiegdb/bin/python script/install_aiegdb.sh` |
| No apps in the UI | Pass a path inside the producer repo, or set `AIEDBG_PRODUCER_ROOT=/path/to/producer` |
| No browser opens | Pass `--open`; check `$BROWSER` is set if you are on a remote machine |
| The printed URL is unreachable from your laptop | It is the remote's LAN address: add `--host 127.0.0.1` and tunnel to it |
| It came up on a port you did not expect | Something already holds 8091, often your own daemon: `ss -tlnp \| grep aiedbg-ui` |
| `no aiedbg target set`, or reads time out | Run `aiedbg-config` and fill in `AIEDBG_TARGET` (step 2), or `--sim-only` if you have no board |
| `~/.aiedbg_env already exists` | Intentional, so it never eats your edits: `aiedbg-config --print`, or `--force` to replace it |
| `aiedbg-mcp` will not start | Needs Python 3.10+; see [mcp.md](mcp.md) |
