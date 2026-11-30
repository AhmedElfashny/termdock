"""Decides which terminal output-to-server data was actually typed by the user."""

import re

# Answers a terminal sends on its own when a remote program queries it.
_REPORT = re.compile(
    r"\A(?:"
    r"\x1b\[\??[0-9;]*R"              # cursor position report
    r"|\x1b\[[?>=][0-9;]*c"           # device attributes
    r"|\x1b\[[?>]?[0-9;]*n"           # status report
    r"|\x1b\[\??[0-9;]*\$y"           # mode report
    r"|\x1b\[[0-9;]*t"                # window report
    r"|\x1b\[[IO]"                    # focus in / out
    r"|\x1b\[<[0-9;]*[Mm]"            # mouse (SGR)
    r"|\x1b\[M[\s\S]{3}"              # mouse (X10)
    r"|\x1b\][\s\S]*?(?:\x07|\x1b\\)"  # OSC reply
    r"|\x1bP[\s\S]*?\x1b\\"           # DCS reply
    r")+\Z"
)

_PASSWORD_PROMPT = re.compile(
    r"(password|passphrase|passcode|verification code|\bpin\b|\botp\b)[^\n]*[:?]\s*$",
    re.IGNORECASE,
)


def is_terminal_report(text):
    return bool(_REPORT.match(text))


def looks_like_password_prompt(line):
    return bool(_PASSWORD_PROMPT.search(line.rstrip("\n")))


def macro_chunks(text):
    """Split macro text into per-line chunks, with Enter sent as carriage return."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    chunks = []
    for part in text.split("\n"):
        chunks.append(part + "\r")
    # the split leaves one extra Enter after the final element
    chunks[-1] = chunks[-1][:-1]
    if chunks[-1] == "":
        chunks.pop()
    return chunks
