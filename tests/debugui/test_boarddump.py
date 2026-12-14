"""boarddump: live-column detection, tile selection, a whole dump against a fake board,
the aie-rt register-database generator and the generated AIE-ML database."""

import importlib.util
import json
import os
import types

import pytest

from aiedbg.debugui import boarddump, regdump

TOOLS = os.path.join(os.path.dirname(__file__), '..', '..', 'tools')


class FakeBoard(object):
    """Columns 0-2 clocked; every register reads its own address; memory a byte pattern."""

    def __init__(self, live=(0, 1, 2), host='Cortex-A72 #0 (Running)'):
        self.live, self.host, self.stopped = set(live), host, False

    def targets_text(self):
        return '  1  Versal xcve2802\n     6  %s\n' % self.host

    def stop_app(self):
        self.stopped = True
        return {'state': 'Stopped: (External Debug Request)', 'pc': 'pc: 00048ca0'}

    def read_reg(self, col, row, addr):
        if row == 0 and addr in (0xFFF20, 0x7FF20):
            return 1 if col in self.live else 0
        return addr

    def mem_read_fn(self):
        return lambda c, r, a, n: [a + 4 * i for i in range(n)]

    def read_mem_bin(self, col, row, addr, nbytes, path):
        with open(path, 'wb') as f:
            f.write(bytes((col + row + i) & 0xFF for i in range(nbytes)))
        return nbytes

    def read_phys_bin(self, addr, nbytes, path):
        with open(path, 'wb') as f:
            f.write(b'\xab' * nbytes)
        return nbytes


def _args(**kw):
    base = dict(board='fakeboard', target=None, device=None, app=None, cols=None,
                regions='dm,pm,mt', no_halt=False, no_mem=False, host_elf=None, ddr=[])
    base.update(kw)
    return types.SimpleNamespace(**base)


def test_device_is_detected_from_the_host_core():
    assert boarddump.detect_device(FakeBoard().targets_text()) == 'vek280'
    assert boarddump.detect_device(FakeBoard(host='Cortex-A78 #0').targets_text()) == 'vek385'
    assert boarddump.detect_device('  1  PMC\n') is None


def test_live_columns_follow_column_clock_control():
    fb = FakeBoard(live=(0, 1, 2, 5))
    assert boarddump.live_columns(fb.read_reg, 38, 0xFFF20) == [0, 1, 2, 5]


def test_torn_down_partition_is_refused_not_dumped_as_junk():
    with pytest.raises(SystemExit, match='torn'):
        boarddump.select_tiles(_args(), FakeBoard(live=()), 'vek280', '5', 0xFFF20)
    tiles, _, how = boarddump.select_tiles(_args(cols='4-5'), FakeBoard(live=()), 'vek280', '5',
                                           0xFFF20)
    assert {c for c, _, _ in tiles} == {4, 5} and '--cols' in how


def test_whole_dump_against_a_fake_board(tmp_path):
    fb = FakeBoard()
    man = boarddump.run_dump(_args(ddr=[(0x1000, 64)]), fb, str(tmp_path))
    assert fb.stopped and man['halted'] and man['device'] == 'vek280'
    assert man['columns'] == [0, 1, 2] and man['tiles'] == 3 * 11
    assert man['errors'] == [] and man['replay'].endswith('?device=vek280')
    # VEK280: rows 1-2 memtiles, 3-10 cores
    assert man['mem_bytes'] == 3 * (2 * 0x80000 + 8 * (0x10000 + 0x4000))
    dump = json.load(open(tmp_path / 'regdump.json'))
    pc = '0x%05X' % {n: a for a, n in regdump.register_map('core', '5').items()}['core_pc']
    assert dump['1,3']['type'] == 'core' and dump['1,3']['regs'][pc] == int(pc, 16)
    assert json.load(open(tmp_path / 'snapshot.json'))['startcol'] == 0
    assert (tmp_path / 'ddr' / '0x1000_0x40.bin').read_bytes() == b'\xab' * 64
    assert json.load(open(tmp_path / 'host_stop.json'))['pc'] == 'pc: 00048ca0'


def test_no_halt_leaves_the_host_running(tmp_path):
    fb = FakeBoard()
    man = boarddump.run_dump(_args(no_halt=True, no_mem=True), fb, str(tmp_path))
    assert not fb.stopped and not man['halted'] and 'mem_bytes' not in man


def test_aieml_register_database_matches_aie_rt_addresses():
    core = {n: a for a, n in regdump.register_map('core', '5').items()}
    # verified on a VEK280: PC inside the kernel text, SP inside the stack
    assert core['core_pc'] == 0x31100 and core['core_sp'] == 0x31120
    assert core['core_status'] == 0x32004
    shim = {n: a for a, n in regdump.register_map('shim', '5').items()}
    assert shim['column_clock_control'] == 0xFFF20
    assert 'datamemory' not in regdump.register_map('memtile', '5').values()
    # AIE2PS default unchanged for existing callers
    assert regdump.register_map('core') == regdump.register_map('core', '2ps')


def test_generator_parses_registers_and_drops_bit_fields(tmp_path):
    spec = importlib.util.spec_from_file_location('gen', os.path.join(TOOLS, 'gen_regdb_aiert.py'))
    gen = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(gen)
    hdr = tmp_path / 'p.h'
    hdr.write_text('\n'.join([
        '#define XG_CORE_MODULE_CORE_PC                0x00031100U',
        '#define XG_CORE_MODULE_CORE_PC_WIDTH          32',
        '#define XG_CORE_MODULE_CORE_PC_MASK           0x000FFFFFU',
        '#define XG_CORE_MODULE_CORE_PC_VALUE_LSB      0',
        '#define XG_MEM_TILE_MODULE_LOCK0_VALUE        0x000C0000U',
        '#define XG_MEMORY_MODULE_DMA_BD0_0            0x0001D000U',
    ]) + '\n')
    files = gen.build(gen.parse(str(hdr), 'XG'), 'x')
    tile = {m['module_name']: m['registers'] for m in files['xtile.json']['modules']}
    assert tile['x_core_module'] == [{'register_name': 'core_pc', 'register_address': '0x00031100'}]
    assert tile['x_memory_module'][0]['register_name'] == 'dma_bd0_0'
    assert files['xmem.json']['modules'][0]['module_name'] == 'x_mem_tile_module'
