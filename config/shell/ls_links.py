"""Keep the native long listing and adjust directory order and symlink targets."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from collections.abc import Iterable, Iterator
from urllib.parse import unquote_to_bytes


# GNU ls terminates OSC 8 hyperlinks with BEL; eza uses ST.
HYPERLINK = re.compile(rb"\x1b\]8;;([^\x1b\x07]*)(?:\x07|\x1b\\)")
STYLE = rb"\x1b\[[0-9;:]*m"
ARROW = re.compile(
    rb"(?:" + STYLE + rb")* (?:" + STYLE + rb")*->(?:" + STYLE + rb")* (?:" + STYLE + rb")*"
)
MODE_FIELD = re.compile(rb"(?:^|[ \t])([.bdclps-])[rwxstST-]{9}[+@.]?(?=[ \t])")


def path_from_url(url: bytes) -> bytes | None:
    if url.startswith(b"file://"):
        start = url.find(b"/", len(b"file://"))
        if start >= 0:
            return unquote_to_bytes(url[start:])
    return None


def display_path(path: bytes) -> bytes:
    return os.fsencode(
        "".join(
            char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
            for char in os.fsdecode(path)
        )
    )


def show_absolute_target(row: bytes) -> bytes:
    links = list(HYPERLINK.finditer(row))
    if len(links) < 2:
        return row
    source, source_end = links[:2]
    source_path = path_from_url(source[1])
    if source_path is None or source_end[1]:
        return row
    arrow = ARROW.match(row, source_end.end())
    if arrow is None:
        return row

    if len(links) == 4 and links[2].start() == arrow.end() and not links[3][1]:
        target, target_end = links[2:]
        target_path = path_from_url(target[1])
        if target_path is not None:
            return row[:target.end()] + display_path(target_path) + row[target_end.start():]
        return row

    # eza uses the resolved target as the source hyperlink. For a broken link
    # that hyperlink points back to the link itself, so resolve what remains.
    target_path = os.path.realpath(source_path) if os.path.islink(source_path) else source_path
    reset = b"\x1b[0m" if re.search(STYLE, arrow[0]) else b""
    newline = b"\n" if row.endswith(b"\n") else b""
    return row[:arrow.end()] + display_path(target_path) + reset + newline


def plain_long_rows(arguments: list[str]) -> bool:
    # Custom layouts keep the backend's own grouping.
    for option in arguments:
        if option in {
            "--across", "--extended", "--grid", "--group-directories-last",
            "--mounts", "--no-permissions", "--octal-permissions", "--tree",
        }:
            return False
        if option.startswith("-") and not option.startswith("--") and set(option[1:]) & set("CGMT@ox"):
            return False
    return True


def directories_before_files(rows: Iterable[bytes]) -> Iterator[bytes]:
    files = []
    for row in rows:
        metadata = re.sub(STYLE, b"", row.split(b"\x1b]8;;", 1)[0])
        mode = MODE_FIELD.search(metadata)
        if mode is None:
            yield from files
            files.clear()
        elif mode[1] != b"d":
            files.append(row)
            continue
        yield row
    yield from files


def hyperlink_flag(executable: str) -> str:
    if os.path.basename(executable) == "eza":
        help_text = subprocess.run([executable, "--help"], capture_output=True, check=False).stdout
        if not re.search(rb"--hyperlink[^\n]*<WHEN>", help_text):
            return "--hyperlink"
    return "--hyperlink=always"


def list_with_absolute_targets(arguments: list[str]) -> int:
    # The interactive eza alias can prepend `env -u EZA_STRICT`.
    command_end = 4 if arguments[0] == "env" else 1
    options_end = arguments.index("--") if "--" in arguments else len(arguments)
    command = arguments[:command_end]
    requested = arguments[command_end:options_end]
    reorder = "--group-directories-first" in requested and plain_long_rows(requested)
    is_terminal = sys.stdout.isatty()
    use_color = is_terminal and os.environ.get("TERM", "") not in ("", "dumb")
    keep_hyperlinks = False
    options = [hyperlink_flag(command[-1])]
    if use_color:
        options.append("--color=always")

    for argument in requested:
        if argument == "--hyperlink":
            keep_hyperlinks = True
        elif argument in ("--hyperlink=always", "--hyperlink=auto", "--hyperlink=never"):
            keep_hyperlinks = argument == "--hyperlink=always" or (
                is_terminal and argument == "--hyperlink=auto"
            )
        elif use_color and argument in ("--color=auto", "--colour=auto"):
            continue
        elif reorder and argument == "--group-directories-first":
            continue
        else:
            options.append(argument)

    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    with subprocess.Popen(command + options + arguments[options_end:], stdout=subprocess.PIPE) as listing:
        assert listing.stdout is not None
        rows = directories_before_files(listing.stdout) if reorder else listing.stdout
        for row in rows:
            row = show_absolute_target(row)
            sys.stdout.buffer.write(row if keep_hyperlinks else HYPERLINK.sub(b"", row))
        return listing.wait()


if __name__ == "__main__":
    sys.exit(list_with_absolute_targets(sys.argv[1:]))
