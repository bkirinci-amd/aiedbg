"""Write a fill-in environment template for aiedbg.

The settings aiedbg needs live in a producer repo's `envlocal.sh`, which is fine
once you have one and awkward on a fresh install: you have to know it exists,
find the one for your flow, and remember to source it. This writes the same few
lines for you, defaulting to `~/.aiedbg_env` because the debug UI sources that
path on its own — no `source` step, and it survives a restart.

Because the tools source it, this file is authoritative: editing it is how you
switch boards, and it overrides a VEK385IP inherited from elsewhere. The Vitis
line is the exception, skipped when $XILINX_VITIS is already set.

Usage::

    aiedbg-config                     # write ~/.aiedbg_env, then fill it in
    aiedbg-config --print             # inspect it first, write nothing
    aiedbg-config --path envlocal.sh  # a repo-local sourceable copy instead

Spec: docs/tutorial.md
"""

from __future__ import annotations


# Runnable both as `python3 -m aiedbg.<pkg>.<mod>` (or the console script)
# and as a plain script path; see _bootstrap.py. No-op when imported.
if not __package__:
    import _bootstrap  # noqa: F401

import argparse
import os
import sys

DEFAULT_PATH = "~/.aiedbg_env"

#: Placeholder for a value the user must supply. Deliberately not a
#: plausible-looking default: a wrong hostname fails as a timeout much later,
#: whereas this is visibly unfilled.
FILL_IN = "CHANGEME"

#: Vitis for xsdb. `HEAD_daily_latest` is a symlink repointed every night, so
#: this path keeps working; $XILINX_VITIS is whatever pinned dated build the
#: current shell happens to hold, which is stale by tomorrow.
VITIS_DEFAULT = "/proj/xbuilds/HEAD_daily_latest/installs/lin64/HEAD/Vitis"

#: The board lines assign outright rather than deferring with `${VAR:-default}`:
#: this file is what the debug tools source, so editing it has to be how you
#: switch boards. Deferring meant a VEK385IP left over from a producer repo's
#: envlocal.sh silently beat the host you had just typed in here.
#:
#: The Vitis line stays conditional, because that one is not a value to set but
#: an expensive setup step, and $XILINX_VITIS is what it would overwrite — so
#: keying on it is what keeps a deliberately pinned build.
_TEMPLATE = """\
# aiedbg env, fill in board host

export USERNAME={user}
export VEK385IP={host}
export AIEDBG_TARGET=xsdb://$VEK385IP:3121

# xsdb, for live reads
[ -n "$XILINX_VITIS" ] || source {vitis}/settings64.sh
"""


def render(host=None, user=None, vitis=None):
    """The template text. Every line is live, placeholder and all: a file where
    half the lines are commented is harder to read than one with an obvious
    CHANGEME in it, and an unfilled placeholder is inert anyway — the tools
    resolve a target still containing it to no target at all."""
    user = user or os.environ.get("USER") or FILL_IN
    return _TEMPLATE.format(
        user=user,
        host=host or FILL_IN,
        vitis=vitis or VITIS_DEFAULT,
    )


def detect(env=None):
    """Values safe to prefill, which is the username and nothing else.

    The board host is deliberately NOT detected. It is the one field the reader
    is meant to fill in, and a template that arrives holding whatever board the
    generating shell happened to point at is both confusing to read and wrong to
    copy — the more so now that the file overrides the environment, where a
    quietly prefilled host would beat the one the user thinks is in effect.

    Vitis is not detected either: $XILINX_VITIS names a pinned dated build, and
    baking that into a config file leaves you on an old one.
    """
    env = env if env is not None else os.environ
    return {"user": (env.get("USER") or "").strip() or None}


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="aiedbg-config",
        description="Write a fill-in environment template for aiedbg.")
    ap.add_argument("--path", default=DEFAULT_PATH,
                    help=f"where to write it (default: {DEFAULT_PATH}, which "
                         f"the debug UI reads on its own)")
    ap.add_argument("--print", dest="to_stdout", action="store_true",
                    help="write the template to stdout and exit")
    ap.add_argument("--force", action="store_true",
                    help="overwrite an existing file")
    ap.add_argument("--host", default=None,
                    help="prefill the board host instead of leaving a "
                         f"{FILL_IN} placeholder")
    ap.add_argument("--no-detect", action="store_true",
                    help="leave the username as a placeholder too")
    args = ap.parse_args(argv)

    found = {} if args.no_detect else detect()
    text = render(host=args.host, **found)

    if args.to_stdout:
        sys.stdout.write(text)
        return 0

    path = os.path.expanduser(args.path)
    if os.path.exists(path) and not args.force:
        print(f"error: {path} already exists; pass --force to overwrite, or "
              f"--print to see the template.", file=sys.stderr)
        return 1
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    try:
        with open(path, "w") as f:
            f.write(text)
    except OSError as e:
        print(f"error: cannot write {path}: {e}", file=sys.stderr)
        return 1

    print(f"wrote {path}")
    if FILL_IN in text:
        print(f"  edit it: replace {FILL_IN} with your board host")
    else:
        print(f"  board: {args.host}")
    if path != os.path.expanduser(DEFAULT_PATH):
        print(f"  not read automatically — `source {args.path}`")
    return 0


if __name__ == "__main__":
    sys.exit(main())
