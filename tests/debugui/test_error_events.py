"""error_events: MLDebugger-style hang classes and control-subtracted error events."""

from aiedbg.debugui import error_events as ee

LOCK_STALL = 1 << 0 | 1 << 6          # enabled, lock stall south
DONE = 1 << 20
RESET = 1 << 1


def _reader(regs):
    return lambda c, r, a: regs.get((c, r, a))


def test_core_states():
    assert ee.core_state(LOCK_STALL) == 'lock_stall'
    assert ee.core_state(DONE) == 'done'
    assert ee.core_state(RESET) == 'reset'
    assert ee.core_state(1 << 19 | 1) == 'error_halt'
    assert ee.core_state(None) == 'unread'


def test_deadlock_when_every_running_core_lock_stalls():
    tiles = [(0, 3, 'core'), (1, 3, 'core')]
    regs = {(0, 3, ee.CORE_STATUS): LOCK_STALL, (1, 3, ee.CORE_STATUS): LOCK_STALL}
    r = ee.classify(_reader(regs), tiles, control={'error_events_all': [], 'dma_errors_all': []})
    assert r['hang_class'] == ['deadlock']
    assert not r['error_events']


def test_events_are_banked_by_register_index_and_control_subtracted():
    # core module event 57 (CONTROL_PKT_ERROR) is bit 25 of event_status1;
    # event 60 (DM_ADDRESS_OUT_OF_RANGE) is bit 28 and is also latched on the control
    tiles = [(0, 3, 'core')]
    regs = {(0, 3, ee.CORE_STATUS): RESET, (0, 3, 0x34204): (1 << 25) | (1 << 28)}
    read = _reader(regs)
    control = ee.classify(_reader({(0, 3, 0x34204): 1 << 28}), tiles)
    r = ee.classify(read, tiles, control=control)
    assert [e['event'] for e in r['error_events']] == ['CONTROL_PKT_ERROR']
    assert 'cores not running' in r['hang_class']
    assert any('DM_ADDRESS_OUT_OF_RANGE' in s for s in r['summary'] if s.startswith('ignored'))
