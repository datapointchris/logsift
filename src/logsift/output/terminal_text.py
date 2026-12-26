"""Text logsift did not write, made safe to print on a terminal."""

import re

# OSC up to its BEL or ST, CSI to its final byte, any other ESC sequence, then each C0 or C1 byte
# but newline and tab. A log line printed as it arrived could otherwise set the clipboard, retitle
# the window, or hide the lines around it. Rich drops only BEL, BS, VT, FF and CR.
CONTROL_SEQUENCE = re.compile(
    r'\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)?|(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]|\x1b[ -/]*[0-~]|[\x00-\x08\x0b-\x1f\x7f-\x9f]'
)


def strip_control_sequences(text: str) -> str:
    """Text with nothing left in it that a terminal would act on, its lines and tabs kept."""
    return CONTROL_SEQUENCE.sub('', text)
