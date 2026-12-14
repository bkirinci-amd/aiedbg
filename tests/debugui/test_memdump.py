"""Memory dump: region table, bulk capture into .bin + index, replay through Replay."""

import json
import os

from aiedbg.debugui import memdump, regdump


def _fake_device():
    """A device whose every byte is a function of (col, row, address)."""
    def byte(col, row, a):
        return (col * 31 + row * 7 + a * 13) & 0xFF

    calls = []

    def read_bin(col, row, addr, nbytes, path):
        calls.append((col, row, addr, nbytes))
        with open(path, 'wb') as f:
            f.write(bytes(byte(col, row, addr + i) for i in range(nbytes)))
        return nbytes

    return byte, read_bin, calls


def test_region_table_matches_aie_rt_sizes():
    for aie in ('2ps', '5'):
        core = {n: (b, s) for n, b, s in memdump.regions_for(aie, 'core')}
        assert core == {'dm': (0x0, 0x10000), 'pm': (0x20000, 0x4000)}
        assert memdump.regions_for(aie, 'memtile') == [('mt', 0x0, 0x80000)]
    # the shim uC exists only on AIE2PS, and only when asked for
    assert memdump.regions_for('2ps', 'shim') == []
    assert [r[0] for r in memdump.regions_for('2ps', 'shim', ('ucdm',))] == ['ucdm']
    assert memdump.regions_for('5', 'shim', ('ucdm',)) == []


def test_capture_writes_bins_and_index_with_physical_columns(tmp_path):
    byte, read_bin, calls = _fake_device()
    tiles = [(0, 3, 'core'), (1, 1, 'memtile'), (2, 0, 'shim')]
    idx = memdump.dump_memories(tiles, read_bin, str(tmp_path), '5', startcol=2)
    # reads are physical (startcol added); the index stays partition-relative
    assert {c[0] for c in calls} == {2, 3}
    assert set(idx['tiles']) == {'0,3', '1,1', '2,0'}
    assert idx['tiles']['2,0']['regions'] == {}
    assert idx['bytes'] == 0x10000 + 0x4000 + 0x80000
    dm = idx['tiles']['0,3']['regions']['dm']
    assert dm['file'] == '0_3_dm.bin' and dm['bytes'] == 0x10000 and 'error' not in dm
    assert os.path.getsize(tmp_path / '0_3_dm.bin') == 0x10000
    assert json.load(open(tmp_path / memdump.INDEX))['bytes'] == idx['bytes']


def test_short_or_failed_reads_are_recorded_not_hidden(tmp_path):
    def short(col, row, addr, nbytes, path):
        with open(path, 'wb') as f:
            f.write(b'\0' * (nbytes // 2))
        return nbytes // 2

    def boom(*_):
        raise IOError('jtag gone')

    idx = memdump.dump_memories([(0, 3, 'core')], short, str(tmp_path / 's'), '5')
    assert 'short read' in idx['tiles']['0,3']['regions']['dm']['error']
    idx = memdump.dump_memories([(0, 3, 'core')], boom, str(tmp_path / 'b'), '5')
    assert 'jtag gone' in idx['tiles']['0,3']['regions']['pm']['error']


def test_replay_serves_memory_behind_registers(tmp_path):
    byte, read_bin, _ = _fake_device()
    memdump.dump_memories([(0, 3, 'core'), (0, 1, 'memtile')], read_bin, str(tmp_path), '5',
                          startcol=2)
    reg = {'0,3': {'type': 'core', 'regs': {'0x32004': 0x2, '0x00010': 0xDEAD}}}
    dump_path = tmp_path / 'regdump.json'
    dump_path.write_text(json.dumps(reg))
    dev = regdump.load_replay(str(dump_path), mem_dir=str(tmp_path))

    def word(col, row, a):  # memory content as captured from physical col+2
        return int.from_bytes(bytes(byte(col + 2, row, a + i) for i in range(4)), 'little')

    assert dev.read_reg(0, 3, 0x32004) == 0x2              # register
    assert dev.read_reg(0, 3, 0x00010) == 0xDEAD           # a register beats memory
    assert dev.read_reg(0, 3, 0x00100) == word(0, 3, 0x100)          # data memory
    assert dev.read_reg(0, 3, 0x20004) == word(0, 3, 0x20004)        # program memory
    assert dev.read_reg(0, 1, 0x7FFFC) == word(0, 1, 0x7FFFC)        # memtile, last word
    assert dev.read_reg(0, 3, 0x10000) is None             # between DM and PM: not captured
    assert dev.read_mem(0, 3, 0x200, 2) == [word(0, 3, 0x200), word(0, 3, 0x204)]


def test_replay_without_memory_is_unchanged(tmp_path):
    dump_path = tmp_path / 'regdump.json'
    dump_path.write_text(json.dumps({'0,3': {'type': 'core', 'regs': {}}}))
    assert regdump.load_replay(str(dump_path)).read_reg(0, 3, 0x100) is None


def test_replay_target_serves_mem_dir_when_present(tmp_path):
    from aiedbg.transport.replay import ReplayBackend, ReplayUncapturedError
    byte, read_bin, _ = _fake_device()
    (tmp_path / 'regdump.json').write_text(json.dumps(
        {'0,3': {'type': 'core', 'regs': {'0x32004': 0x2}}}))
    (tmp_path / 'snapshot.json').write_text(json.dumps({'startcol': 2, 'tiles': {}}))
    plain = ReplayBackend(str(tmp_path))
    assert not plain.has_memory
    try:
        plain.read_reg(2, 3, 0x100)
        assert False, 'uncaptured memory must not read'
    except ReplayUncapturedError:
        pass
    memdump.dump_memories([(0, 3, 'core')], read_bin, str(tmp_path / 'mem'), '2ps', startcol=2)
    full = ReplayBackend(str(tmp_path))
    assert full.has_memory
    want = int.from_bytes(bytes(byte(2, 3, 0x100 + i) for i in range(4)), 'little')
    assert full.read_reg(2, 3, 0x100) == want          # absolute col 2 = partition col 0
    assert full.read_reg(2, 3, 0x32004) == 0x2
