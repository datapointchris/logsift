"""Log text printed to a terminal keeps its characters and loses every terminal control."""

from logsift.output.terminal_text import strip_control_sequences


def test_log_text_keeps_its_lines_and_loses_every_terminal_control():
    text = 'a\x1b]52;c;cHduZWQ=\x07b\x1b]0;title\x1b\\c\x1b[2J\x1b[31md\x9b1Ae\x1b(Bf\x07\r\x00\x85\tg\nh'

    assert strip_control_sequences(text) == 'abcdef\tg\nh'
