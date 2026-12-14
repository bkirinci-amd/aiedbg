#!/usr/bin/env python3
"""Dump a running (usually hung) board's AIE array to a local directory.

Typical use: a board run script (run_vek280.py, appvek385.py, apppaltest.py)
hangs; while it is still attached, point this at the same board::

    aiedbg-boarddump --board muscaria17 --out hang_dump
    aiedbg-boarddump --board gomphus8 --app aout/worklocal --out hang_dump

It reaches the board's hw_server through an ssh tunnel (hw_server only
listens on the lab host's localhost), halts the application core so the hung
host cannot time out and tear the partition down mid-dump, finds the live
columns from each shim's Column_Clock_Control (a gated column reads back junk,
not an error), and writes::

    <out>/manifest.json   board, device, columns, timings, how to replay
    <out>/host_stop.json  the halted host's state, PC and backtrace
    <out>/regdump.json    every named register of every dumped tile
    <out>/snapshot.json   startcol (+ the contract-check blocks with --app on AIE2PS)
    <out>/mem/            data/program memory per core, memtile memory
    <out>/ddr/            host DDR ranges asked for with --ddr

The directory is a replay target: ``aiedbg -t replay://<abs out>?device=vek280``.
"""

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

if not __package__:
    import _bootstrap  # noqa: F401

from aiedbg.debugui import aiediag, memdump, regdump

# device -> (generation debug string, Column_Clock_Control offset in the shim)
DEVICES = {
    'vek280': ('5', 0xFFF20),
    'vek385': ('2ps', 0x7FF20),
    'pal': ('2ps', 0x7FF20),
}
HOST_CORES = {'Cortex-A72': 'vek280', 'Cortex-A78': 'vek385'}


def log(*a):
    print(time.strftime('%H:%M:%S'), *a, flush=True)


def _free_port():
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


def hw_server_listening(board, port):
    probe = 'echo > /dev/tcp/127.0.0.1/%d' % port
    return subprocess.call(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=15', board,
                            'bash -c %s' % json.dumps(probe)],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) == 0


def open_tunnel(board, port):
    """ssh -L to the board's hw_server; returns (process, local port)."""
    local = _free_port()
    tun = subprocess.Popen(['ssh', '-o', 'BatchMode=yes', '-o', 'ExitOnForwardFailure=yes', '-N',
                            '-L', '%d:127.0.0.1:%d' % (local, port), board],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(50):
        try:
            socket.create_connection(('127.0.0.1', local), timeout=1).close()
            return tun, local
        except OSError:
            if tun.poll() is not None:
                break
            time.sleep(0.2)
    tun.terminate()
    raise SystemExit('could not open an ssh tunnel to %s:%d' % (board, port))


def detect_device(targets_text):
    for core, dev in HOST_CORES.items():
        if core in targets_text:
            return dev
    return None


def live_columns(read_reg, ncols, clock_off):
    """Columns whose clock buffer is enabled (bit 0 of Column_Clock_Control)."""
    live = []
    for col in range(ncols):
        try:
            if read_reg(col, 0, clock_off) & 1:
                live.append(col)
        except Exception:
            pass
    return live


def parse_cols(spec):
    out = []
    for part in spec.split(','):
        a, _, b = part.partition('-')
        out.extend(range(int(a), int(b or a) + 1))
    return out


def parse_ddr(spec):
    addr, _, size = spec.partition(':')
    return int(addr, 0), int(size, 0)


def select_tiles(a, cl, device, aie, clock_off):
    """[(col, row, type)] partition-relative, plus startcol and how they were chosen."""
    from aiedbg.device.config import DEVICE_CONFIGS
    geo = DEVICE_CONFIGS[device]
    if a.app:
        from aiedbg.debugui import contracts
        bundle = contracts.load_bundle(a.app)
        return contracts.app_tiles(bundle), bundle['startcol'], 'app bundle %s' % a.app
    if a.cols:
        cols, how = parse_cols(a.cols), 'columns from --cols'
    else:
        cols = live_columns(cl.read_reg, geo['cols'], clock_off)
        how = 'columns with Column_Clock_Control enabled'
        if not cols:
            raise SystemExit('no column has its clock enabled: the partition is already torn '
                             'down (the hung host timed out?), so there is nothing live to dump. '
                             'Pass --cols to read anyway.')
    rows = range(geo['rows'])
    return [(c, r, aiediag.tile_type_for_row(r, aie)) for c in cols for r in rows], 0, how


def halt_host(cl, a, out):
    info = cl.stop_app()
    elf = a.host_elf or (os.path.join(a.app, 'build', 'host') if a.app else None)
    if elf:
        memdump.symbolize_host(info, elf)
    with open(os.path.join(out, 'host_stop.json'), 'w') as f:
        json.dump(info, f, indent=1)
    where = info.get('frames') or []
    log('host halted: %s; %s' % (info.get('state'), ' <- '.join(
        f['function'] for f in where[:4]) if where else info.get('pc', 'pc unknown')))
    return info


def dump_registers(cl, tiles, startcol, aie, out):
    t = time.time()
    rd = cl.mem_read_fn()
    dump = regdump.dump_tiles(tiles, rd, startcol, aie)
    with open(os.path.join(out, 'regdump.json'), 'w') as f:
        json.dump(dump, f)
    n = sum(len(v['regs']) for v in dump.values())
    log('registers: %d from %d tiles in %.1f s' % (n, len(dump), time.time() - t))
    return n, round(time.time() - t, 1)


def write_snapshot(cl, a, aie, startcol, out):
    snap = {'startcol': startcol, 'tiles': {}}
    if a.app and aie == '2ps':
        from aiedbg.debugui import contracts
        snap = contracts.capture_snapshot(contracts.load_bundle(a.app), cl.mem_read_fn(),
                                          label=a.board or a.target)
    with open(os.path.join(out, 'snapshot.json'), 'w') as f:
        json.dump(snap, f)


def dump_ddr(cl, ranges, out):
    os.makedirs(os.path.join(out, 'ddr'), exist_ok=True)
    rec = []
    for addr, size in ranges:
        fn = 'ddr/0x%x_0x%x.bin' % (addr, size)
        try:
            n = cl.read_phys_bin(addr, size, os.path.join(out, fn))
            rec.append({'addr': hex(addr), 'bytes': n, 'file': fn})
        except Exception as exc:
            rec.append({'addr': hex(addr), 'bytes': size, 'error': repr(exc)})
    log('host DDR: %d range(s)' % len(rec))
    return rec


def build_parser():
    ap = argparse.ArgumentParser(prog='aiedbg-boarddump', description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument('--board', help='lab host the board hangs off (hw_server via ssh tunnel)')
    where.add_argument('-t', '--target', help='xsdb://host:port when hw_server is reachable directly')
    ap.add_argument('--port', type=int, default=3121, help="hw_server port on the board host")
    ap.add_argument('--device', choices=sorted(DEVICES), help='default: from the host core')
    ap.add_argument('--out', help='output directory (default: boarddump_<board>_<time>)')
    ap.add_argument('--app', help='app bundle (aout/worklocal): dump only its tiles')
    ap.add_argument('--cols', help='absolute columns, e.g. 0-8 (default: the live ones)')
    ap.add_argument('--regions', default=','.join(memdump.DEFAULT_REGIONS),
                    help='memory regions: dm,pm,mt (+ ucpm,ucpdm,ucdm on AIE2PS)')
    ap.add_argument('--no-halt', action='store_true',
                    help='leave the host running (it may tear the array down mid-dump)')
    ap.add_argument('--no-mem', action='store_true', help='registers only')
    ap.add_argument('--host-elf', help='unstripped host ELF to name the halted frames')
    ap.add_argument('--ddr', action='append', type=parse_ddr, default=[], metavar='ADDR:SIZE',
                    help='also dump a host DDR range (repeatable), e.g. 0x10000000:0x40000')
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    from aiedbg.transport.xsdb_py import XsdbPyClient
    if not shutil.which('vitis'):
        raise SystemExit('vitis not in PATH: source Vitis settings64.sh first')
    out = a.out or 'boarddump_%s_%s' % (re.sub(r'\W', '_', a.board or a.target),
                                         time.strftime('%Y%m%d_%H%M%S'))
    os.makedirs(out, exist_ok=True)
    tun = None
    t0 = time.time()
    if a.board:
        if not hw_server_listening(a.board, a.port):
            raise SystemExit('no hw_server on %s:%d. The board run script\'s xsdb session must '
                             'still be attached (a finished or killed run takes hw_server with it).'
                             % (a.board, a.port))
        tun, local = open_tunnel(a.board, a.port)
        target = 'xsdb://127.0.0.1:%d' % local
    else:
        target = a.target
    cl = XsdbPyClient.from_target(target)
    try:
        man = run_dump(a, cl, out)
    finally:
        cl.close()
        if tun is not None:
            tun.terminate()
    man['seconds_total'] = round(time.time() - t0, 1)
    with open(os.path.join(out, 'manifest.json'), 'w') as f:
        json.dump(man, f, indent=1)
    log('done in %.0f s -> %s' % (man['seconds_total'], out))
    log('replay: aiedbg -t "%s" scan cores' % man['replay'])
    return 1 if man.get('errors') else 0


def run_dump(a, cl, out):
    device = a.device or detect_device(cl.targets_text())
    if device not in DEVICES:
        raise SystemExit('cannot tell the device from the host core; pass --device')
    aie, clock_off = DEVICES[device]
    log('connected: %s (%s)' % (a.board or a.target, device))
    man = {'board': a.board or a.target, 'device': device, 'aie': aie,
           'time': time.strftime('%Y-%m-%d %H:%M:%S'), 'halted': not a.no_halt}
    if not a.no_halt:
        man['host'] = halt_host(cl, a, out).get('state')
    tiles, startcol, how = select_tiles(a, cl, device, aie, clock_off)
    cols = sorted({c + startcol for c, _, _ in tiles})
    log('%d tiles in columns %s (%s)' % (len(tiles), cols, how))
    man.update({'tiles': len(tiles), 'columns': cols, 'startcol': startcol, 'selected_by': how})
    write_snapshot(cl, a, aie, startcol, out)
    man['registers'], man['register_seconds'] = dump_registers(cl, tiles, startcol, aie, out)
    if not a.no_mem:
        idx = memdump.dump_memories(tiles, cl.read_mem_bin, os.path.join(out, 'mem'), aie,
                                    startcol, tuple(a.regions.split(',')))
        errs = [k for k, t in idx['tiles'].items() for r in t['regions'].values() if 'error' in r]
        man.update({'mem_bytes': idx['bytes'], 'mem_seconds': idx['seconds'], 'errors': errs})
        log('memory: %d bytes in %.1f s, %d errors' % (idx['bytes'], idx['seconds'], len(errs)))
    if a.ddr:
        man['ddr'] = dump_ddr(cl, a.ddr, out)
    man['replay'] = 'replay://%s?device=%s%s' % (
        os.path.abspath(out), device, '&app=%s' % os.path.abspath(a.app) if a.app else '')
    return man


if __name__ == '__main__':
    sys.exit(main())
