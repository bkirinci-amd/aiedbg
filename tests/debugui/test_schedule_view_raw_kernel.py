import os
import sys

from aiedbg.debugui import schedule_view as sv


def test_parse_raw_xaie_wrapper(tmp_path):
    source = tmp_path / "perf.cc"
    source.write_text(
        "void perf(input_window_int32 *in, output_window_int32 *out) {\n"
        "  window_writeincr(out, window_readincr(in));\n"
        "}\n")
    wrapper_dir = tmp_path / "kernelcfg" / "perf"
    wrapper_dir.mkdir(parents=True)
    wrapper = wrapper_dir / "wrapper.cc"
    wrapper.write_text(
        "#define BUF_SZ 512\n"
        "volatile int32 win_ping[BUF_SZ];\n"
        "volatile int32 out_ping[BUF_SZ];\n"
        '#include "../../perf.cc"\n'
        "int main(void) {\n"
        "  window_internal inwin_ping_win_ping[1];\n"
        "  window_init(inwin_ping_win_ping,1,win_ping,BUF_SZ,BUF_SZ);\n"
        "  input_window_int32* win_ping_win_ptr = "
        "get_input_async_window_int32(inwin_ping_win_ping);\n"
        "  window_internal outout_ping_out_ping[1];\n"
        "  window_init(outout_ping_out_ping,1,out_ping,BUF_SZ,BUF_SZ);\n"
        "  output_window_int32* out_ping_win_ptr = "
        "get_output_async_window_int32(outout_ping_out_ping);\n"
        "  perf(win_ping_win_ptr,out_ping_win_ptr);\n"
        "}\n")

    parsed = sv.parse_kernel(str(wrapper))

    assert parsed["function"] == "perf"
    assert parsed["source"]["path"] == str(source)
    assert [arg["window"] for arg in parsed["args"]] == [
        "win_ping", "out_ping"]
    assert [win["buf_size"] for win in parsed["windows"]] == [512, 512]
