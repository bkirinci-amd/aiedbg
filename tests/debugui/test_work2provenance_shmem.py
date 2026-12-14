"""Shmem bridge hops for out-of-bounds DMA hardware placement."""

import json
import os
import sys

import pytest

from aiedbg.debugui import work2provenance as w2p

_TESTKERNEL_WORK = os.environ.get(
    "AIEDBG_TESTKERNEL_WORK",
    "",
)


def _shmem_hops(dmaphop):
    hops = []
    for path in dmaphop["communication_paths"]:
        ch = next(s for s in path["stages"] if s["role"] == "channel")
        hops.extend(h for h in ch["hops"] if h.get("hop_type") == "shmem")
    return hops


@pytest.mark.skipif(not os.path.isdir(_TESTKERNEL_WORK),
                    reason="set AIEDBG_TESTKERNEL_WORK to the matching testkernel Work/ fixture")
def test_out_of_bounds_dma_hw_emits_shmem_bridge(tmp_path):
    out = str(tmp_path / "prov")
    w2p.work_to_provenance(_TESTKERNEL_WORK, out)
    with open(os.path.join(out, "dmaphopprovenacemap.json")) as f:
        dmaphop = json.load(f)

    shmem = _shmem_hops(dmaphop)
    assert shmem, "expected shmem hops between DMA hw tile and kernel tile"
    assert any(
        h["from"] == "f0_shmemOut(4,3)" and h["to"] == "f0_shmemIn(4,4)"
        and h["shmem_kind"] == "dma"
        for h in shmem
    )
    assert any(
        h["from"] == "f1_shmemOut(4,4)" and h["to"] == "f1_shmemIn(4,3)"
        and h["shmem_kind"] == "dma"
        for h in shmem
    )
