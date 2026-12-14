"""Unit tests for live_scan_summary — LLM-facing /grid summaries."""

import os
import sys

from aiedbg.debugui import live_scan_summary as lss


def test_dma_highlights_stalled_channels():
    res = {
        "what": "dma",
        "cells": {
            "0,3": {
                "state": "stalled",
                "channels": {
                    "mm2s0": {"state": "stalled", "stalls": ["stream"], "cur_bd": 2},
                    "s2mm0": {"state": "idle"},
                },
            },
        },
    }
    summary = lss.summarize_live_scan("dma", res)
    assert summary["what"] == "dma"
    assert "stalled" in summary["text"]
    assert "(0,3)" in summary["text"]
    assert "stream" in summary["text"]
    assert "bd=2" in summary["text"]
    llm = lss.format_for_llm(summary)
    assert llm.startswith("Live scan (dma @")
    assert "mm2s0:stalled" in llm


def test_switch_mismatch_and_dynamic():
    res = {
        "what": "switch",
        "cells": {
            "2,3": {"state": "mismatch"},
            "4,0": {"state": "match"},
        },
        "mismatch_tiles": 1,
        "dynamic": {"n_flows": 7},
    }
    summary = lss.summarize_live_scan("switch", res)
    assert "disagree" in summary["text"]
    assert "(2,3)" in summary["text"]
    assert "7 flow" in summary["text"]
    short = lss.format_for_llm(summary, include_detail=False)
    assert "Live scan (switch @" in short
    assert "\n" not in short or short.count("\n") <= 1


def test_scan_error():
    summary = lss.summarize_live_scan("cores", {"error": "not connected"})
    assert "failed" in summary["text"]
    assert lss.format_for_llm(summary).endswith("not connected")


def test_empty_get_live_scan():
    assert lss.format_for_llm(None) == "(no scan recorded yet)"
