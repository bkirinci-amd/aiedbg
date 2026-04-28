def test_console_logger_formats_simple_output():
    from aiedbg.console_logger import ConsoleLogger
    logger = ConsoleLogger()

    logger.switch_console("Console 1 — BOOT / ELF (reproduce)")
    logger.log_output("/proj/systest/bin/systest vek280-4")
    logger.log_output("[vek280-4] Systest# power 0")

    output = logger.get_formatted_output()
    expected = (
        "Console 1 — BOOT / ELF (reproduce)\n"
        "/proj/systest/bin/systest vek280-4\n"
        "[vek280-4] Systest# power 0\n"
    )
    assert output == expected


def test_console_logger_prints_realtime():
    import io
    import sys
    from aiedbg.console_logger import ConsoleLogger

    captured_output = io.StringIO()
    logger = ConsoleLogger(output_stream=captured_output)

    logger.switch_console("Console 1 — BOOT")
    logger.log_output("test command")

    assert captured_output.getvalue() == "Console 1 — BOOT\ntest command\n"