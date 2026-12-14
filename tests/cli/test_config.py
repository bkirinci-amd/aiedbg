import os
import subprocess

import pytest

from aiedbg.cli import config
from aiedbg.debugui import aiegdb
from aiedbg.debugui import schedule_debug_server as server


_SCRUB = ["-u", "AIEDBG_TARGET", "-u", "VEK385IP", "-u", "XILINX_VITIS"]


def _source(tmp_path, text, echo="$AIEDBG_TARGET", preset=(), times=1):
    """Source `text` in a bash with a known-empty environment. The stub
    settings64.sh marks itself, so a test can tell whether it ran."""
    f = tmp_path / "env.sh"
    f.write_text(text)
    (tmp_path / "settings64.sh").write_text("export SOURCED_VITIS=yes\n")
    script = " && ".join([f'source "{f}"'] * times + [f'echo "{echo}"'])
    r = subprocess.run(["env", *_SCRUB, *preset, "bash", "-c", script],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


def test_the_template_is_short():
    """It replaces a four-line envlocal.sh; a wall of prose defeats the point."""
    body = [ln for ln in config.render().splitlines() if ln.strip()]
    assert len(body) <= 10, "\n".join(body)


def test_the_template_is_valid_shell(tmp_path):
    """It has to source cleanly: the board keys are only read that way."""
    text = config.render(host="boardhost", vitis=str(tmp_path))
    assert _source(tmp_path, text) == "xsdb://boardhost:3121"


def test_sourcing_it_overrides_a_board_inherited_from_elsewhere(tmp_path):
    """The tools source this file, so editing it has to be how you switch boards.
    Deferring with `${VAR:-...}` meant a VEK385IP left over from a producer
    repo's envlocal.sh silently beat the host just typed in here."""
    text = config.render(host="boardhost", vitis=str(tmp_path))
    assert _source(tmp_path, text, preset=["VEK385IP=otherboard"]) \
        == "xsdb://boardhost:3121"
    assert _source(tmp_path, text, preset=["AIEDBG_TARGET=xsdb://mine:9999"]) \
        == "xsdb://boardhost:3121"


def test_sourcing_it_twice_is_a_no_op(tmp_path):
    """Every line is idempotent, so it is safe from a shell rc file."""
    text = config.render(host="boardhost", vitis=str(tmp_path))
    assert _source(tmp_path, text, times=2) == "xsdb://boardhost:3121"


def test_the_board_is_named_once():
    """The target interpolates it, as envlocal.sh does."""
    text = config.render(host="boardhost")
    assert text.count("boardhost") == 1
    assert "xsdb://$VEK385IP:3121" in text


def test_nothing_is_commented_out():
    """A file where half the lines are commented is harder to read than one with
    an obvious CHANGEME; the placeholder is made harmless in the tools instead."""
    body = [ln for ln in config.render().splitlines() if ln.strip()]
    assert [ln for ln in body if ln.startswith("#")] == \
        ["# aiedbg env, fill in board host", "# xsdb, for live reads"]


def test_vitis_is_sourced_when_nothing_is_set_up_yet(tmp_path):
    """The whole reason the line is there."""
    text = config.render(host="boardhost", vitis=str(tmp_path))
    assert _source(tmp_path, text, echo="$SOURCED_VITIS") == "yes"


def test_vitis_is_left_alone_when_one_is_already_set_up(tmp_path):
    """Sourcing settings64.sh would repoint $XILINX_VITIS and prepend to PATH,
    silently moving a user off the pinned build they chose."""
    text = config.render(host="boardhost", vitis=str(tmp_path))
    out = _source(tmp_path, text, echo="[$SOURCED_VITIS] $XILINX_VITIS",
                  preset=["XILINX_VITIS=/proj/pinned/Vitis"])
    assert out == "[] /proj/pinned/Vitis"


def test_a_known_board_goes_live():
    text = config.render(host="boardhost")
    assert "\nexport VEK385IP=" in text
    assert "\nexport AIEDBG_TARGET=" in text
    assert "boardhost" in text


def test_the_board_is_a_placeholder_not_whatever_shell_ran_this(tmp_path,
                                                               monkeypatch):
    """A template arriving with someone's real board in it reads as configured
    when it is not, and is wrong to copy. `${VAR:-...}` makes prefilling
    pointless anyway: an exported VEK385IP wins over the placeholder."""
    monkeypatch.setenv("VEK385IP", "portobello13")
    monkeypatch.setenv("AIEDBG_TARGET", "xsdb://portobello13:3121")
    dest = tmp_path / ".aiedbg_env"
    assert config.main(["--path", str(dest)]) == 0
    text = dest.read_text()
    assert "portobello13" not in text, text
    assert config.FILL_IN in text


def test_an_unfilled_placeholder_overrides_too_and_is_therefore_inert(tmp_path):
    """Now that the file wins, an unedited template hides a real exported board.
    That is only tolerable because the placeholder resolves to no target at all,
    which the reader enforces — so the UI says so instead of chasing CHANGEME."""
    assert _source(tmp_path, config.render(), preset=["VEK385IP=realboard"]) \
        == f"xsdb://{config.FILL_IN}:3121"
    assert aiegdb.usable_target(f"xsdb://{config.FILL_IN}:3121") is None


def test_host_can_be_prefilled_explicitly(tmp_path, capsys):
    dest = tmp_path / ".aiedbg_env"
    assert config.main(["--path", str(dest), "--host", "boardhost"]) == 0
    text = dest.read_text()
    assert "\nexport VEK385IP=" in text and "boardhost" in text
    assert config.FILL_IN not in text
    assert "boardhost" in capsys.readouterr().out


def test_detect_never_reports_a_board(monkeypatch):
    monkeypatch.setenv("VEK385IP", "portobello13")
    monkeypatch.setenv("AIEDBG_TARGET", "xsdb://portobello13:3121")
    assert "host" not in config.detect()


def _at_home(tmp_path, monkeypatch, text):
    (tmp_path / ".aiedbg_env").write_text(text)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("AIEDBG_TARGET", raising=False)
    monkeypatch.delenv("VEK385IP", raising=False)


def test_the_daemon_resolves_the_interpolated_target(tmp_path, monkeypatch):
    """The whole point: name the board once, no sourcing, UI finds the target."""
    _at_home(tmp_path, monkeypatch, config.render(host="boardhost"))
    assert server._target_from_aiedbg_env() == "xsdb://boardhost:3121"


@pytest.mark.parametrize("preset", [
    [],
    ["VEK385IP=otherboard"],
    ["AIEDBG_TARGET=xsdb://mine:9999"],
])
def test_the_reader_and_the_shell_agree(tmp_path, monkeypatch, preset):
    """Parsing the file must mean exactly what sourcing it means, so compare the
    two directly rather than restating the precedence rules in an assertion."""
    text = config.render(host="boardhost", vitis=str(tmp_path))
    sourced = _source(tmp_path, text, preset=preset)

    _at_home(tmp_path, monkeypatch, text)
    for assignment in preset:
        monkeypatch.setenv(*assignment.split("=", 1))
    assert server._target_from_aiedbg_env() == sourced


def test_every_entry_point_reads_the_file_the_same_way(tmp_path, monkeypatch):
    """aiegdb and aiemcp run standalone; a second copy of this parser drifted
    once already and left them unable to resolve an interpolated target."""
    _at_home(tmp_path, monkeypatch, config.render(host="boardhost"))
    assert (server._target_from_aiedbg_env()
            == aiegdb._target_from_aiedbg_env()
            == "xsdb://boardhost:3121")


def test_an_unfilled_template_yields_no_target(tmp_path, monkeypatch):
    """The lines are live, so the file does resolve `xsdb://CHANGEME:3121`. It
    must not be reported as a configured board: that fails later as a connect
    timeout, where 'no target set' names the actual problem."""
    _at_home(tmp_path, monkeypatch, config.render())
    assert server._target_from_aiedbg_env() is None


def test_a_sourced_unfilled_template_yields_no_target(tmp_path, monkeypatch):
    """Sourcing it exports the placeholder, and $AIEDBG_TARGET is consulted
    before the file — so the check cannot live in the file reader alone."""
    _at_home(tmp_path, monkeypatch, config.render())
    monkeypatch.setenv("AIEDBG_TARGET", f"xsdb://{config.FILL_IN}:3121")
    assert aiegdb.resolve_env_target() is None


def test_a_real_target_survives_the_placeholder_check(tmp_path, monkeypatch):
    _at_home(tmp_path, monkeypatch, config.render())
    monkeypatch.setenv("AIEDBG_TARGET", "xsdb://realboard:3121")
    assert aiegdb.resolve_env_target() == "xsdb://realboard:3121"
    assert aiegdb.resolve_env_target("xsdb://flag:3121") == "xsdb://flag:3121"


def test_a_plain_target_still_reads(tmp_path, monkeypatch):
    """Hand-written files without interpolation must keep working."""
    _at_home(tmp_path, monkeypatch, "export AIEDBG_TARGET=xsdb://h:3121\n")
    assert server._target_from_aiedbg_env() == "xsdb://h:3121"


def test_a_braced_reference_still_reads(tmp_path, monkeypatch):
    """The older `${VEK385IP}` spelling, which existing files use."""
    _at_home(tmp_path, monkeypatch,
             "export VEK385IP=h\nexport AIEDBG_TARGET=xsdb://${VEK385IP}:3121\n")
    assert server._target_from_aiedbg_env() == "xsdb://h:3121"


def test_a_non_assignment_line_is_skipped(tmp_path, monkeypatch):
    """The file is parsed, not executed; `source ...` is not a variable."""
    _at_home(tmp_path, monkeypatch,
             "source /nowhere/settings64.sh\n"
             "command -v xsdb >/dev/null || source /nowhere/settings64.sh\n"
             "export AIEDBG_TARGET=xsdb://h:3121\n")
    assert server._target_from_aiedbg_env() == "xsdb://h:3121"


def test_detect_takes_the_username(monkeypatch):
    monkeypatch.setenv("USER", "someone")
    assert config.detect()["user"] == "someone"


def test_vitis_is_the_rolling_daily_path():
    """A symlink repointed nightly, so the file does not go stale."""
    assert "HEAD_daily_latest" in config.VITIS_DEFAULT
    assert f"source {config.VITIS_DEFAULT}/settings64.sh" in config.render()


def test_vitis_is_not_taken_from_the_environment(monkeypatch):
    """$XILINX_VITIS is a pinned dated build; baking it in strands you on it."""
    monkeypatch.setenv("XILINX_VITIS", "/proj/pinned/9999.0_0826_1851/Vitis")
    assert "vitis" not in config.detect()
    assert "9999.0_0826_1851" not in config.render(**config.detect())


def test_writes_the_file_and_reports_the_path(tmp_path, capsys):
    dest = tmp_path / "sub" / ".aiedbg_env"
    assert config.main(["--path", str(dest), "--no-detect"]) == 0
    assert dest.is_file()
    assert str(dest) in capsys.readouterr().out


def test_refuses_to_clobber_without_force(tmp_path, capsys):
    dest = tmp_path / ".aiedbg_env"
    dest.write_text("export AIEDBG_TARGET=xsdb://mine:3121\n")
    assert config.main(["--path", str(dest), "--no-detect"]) == 1
    assert "already exists" in capsys.readouterr().err
    assert "mine" in dest.read_text(), "the existing file must survive"


def test_force_overwrites(tmp_path):
    dest = tmp_path / ".aiedbg_env"
    dest.write_text("stale\n")
    assert config.main(["--path", str(dest), "--force", "--no-detect"]) == 0
    assert "stale" not in dest.read_text()


def test_print_writes_nothing(tmp_path, capsys):
    dest = tmp_path / ".aiedbg_env"
    assert config.main(["--print", "--path", str(dest)]) == 0
    assert not dest.exists()
    assert "AIEDBG_TARGET" in capsys.readouterr().out


def test_a_non_default_path_says_it_needs_sourcing(tmp_path, capsys):
    config.main(["--path", str(tmp_path / "envlocal.sh"), "--no-detect"])
    assert "source" in capsys.readouterr().out


def test_the_default_path_is_the_one_the_daemon_reads():
    assert config.DEFAULT_PATH == "~/.aiedbg_env"



@pytest.fixture
def home(tmp_path):
    """A HOME with no board settings around it. Restores os.environ afterwards,
    which monkeypatch cannot do here: the loader writes to it directly."""
    saved = dict(os.environ)
    for key in ("AIEDBG_TARGET", "VEK385IP", "XILINX_VITIS", aiegdb.NO_ENV_FILE):
        os.environ.pop(key, None)
    os.environ["HOME"] = str(tmp_path)
    yield tmp_path
    os.environ.clear()
    os.environ.update(saved)


def _env_file(home, host="boardhost"):
    """A filled ~/.aiedbg_env whose Vitis stands in for the real one by putting a
    marker directory on PATH — the thing that has to survive into this process."""
    vitis = home / "vitis"
    vitis.mkdir()
    (vitis / "settings64.sh").write_text(
        f'export XILINX_VITIS="{vitis}"\nexport PATH="{vitis}:$PATH"\n')
    (home / ".aiedbg_env").write_text(config.render(host=host, vitis=str(vitis)))
    return str(vitis)


def test_the_ui_gets_xsdb_on_path_without_being_told_to_source_it(home):
    """The gap this closes: the target could always be parsed out of the file,
    but xsdb reaches PATH only through the Vitis line, which parsing skips."""
    vitis = _env_file(home)
    assert vitis not in os.environ["PATH"]
    aiegdb.load_aiedbg_env()
    assert vitis in os.environ["PATH"].split(os.pathsep)
    assert os.environ["XILINX_VITIS"] == vitis


def test_it_adopts_the_board_too(home):
    _env_file(home)
    aiegdb.load_aiedbg_env()
    assert os.environ["VEK385IP"] == "boardhost"
    assert aiegdb.resolve_env_target() == "xsdb://boardhost:3121"


def test_the_file_overrides_a_board_inherited_from_the_shell(home):
    """Editing the file is how you switch boards, so it has to win — otherwise a
    stale VEK385IP from a producer repo's envlocal.sh beats the edit."""
    _env_file(home, host="boardhost")
    os.environ["VEK385IP"] = "otherboard"
    os.environ["AIEDBG_TARGET"] = "xsdb://otherboard:3121"
    aiegdb.load_aiedbg_env()
    assert os.environ["VEK385IP"] == "boardhost"
    assert aiegdb.resolve_env_target() == "xsdb://boardhost:3121"


def test_a_pinned_vitis_is_still_left_alone(home):
    """The one exception: not a value to set but an expensive setup step, and
    overwriting it moves the user off a build they chose on purpose."""
    vitis = _env_file(home)
    os.environ["XILINX_VITIS"] = "/already/set"
    aiegdb.load_aiedbg_env()
    assert os.environ["XILINX_VITIS"] == "/already/set"
    assert vitis not in os.environ["PATH"]


def test_sourcing_an_unfilled_template_still_yields_no_board(home):
    """It does export `xsdb://CHANGEME:3121`, which is exactly why the
    placeholder check sits on the resolved value rather than in the parser."""
    (home / ".aiedbg_env").write_text(config.render())
    aiegdb.load_aiedbg_env()
    assert config.FILL_IN in os.environ["AIEDBG_TARGET"]
    assert aiegdb.resolve_env_target() is None


def test_the_shells_own_variables_are_not_adopted(home):
    _env_file(home)
    before = os.environ.get("PWD")
    adopted = aiegdb.load_aiedbg_env()
    assert not {"PWD", "OLDPWD", "SHLVL", "_", "COLUMNS", "LINES"} & set(adopted)
    assert os.environ.get("PWD") == before


def test_it_can_be_turned_off(home):
    vitis = _env_file(home)
    os.environ[aiegdb.NO_ENV_FILE] = "1"
    assert aiegdb.load_aiedbg_env() == []
    assert vitis not in os.environ["PATH"]
    assert aiegdb.resolve_env_target() == "xsdb://boardhost:3121"


def test_no_file_is_not_an_error(home):
    assert aiegdb.load_aiedbg_env() == []


def test_a_broken_file_is_not_an_error(home):
    """Adopt whatever it managed to set, like an interactive `source` would."""
    (home / ".aiedbg_env").write_text(
        "export VEK385IP=boardhost\nthis is not shell (\nexport LATER=nope\n")
    aiegdb.load_aiedbg_env()
    assert os.environ["VEK385IP"] == "boardhost"
