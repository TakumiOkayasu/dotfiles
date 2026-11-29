"""Keep the native long listing and adjust directory order and symlink targets."""

from __future__ import annotations

import os
import re
import signal
import subprocess
import sys
from collections.abc import Iterable, Iterator
from itertools import cycle
from selectors import EVENT_READ, DefaultSelector


# GNU ls terminates OSC 8 hyperlinks with BEL; eza uses ST.
HYPERLINK = re.compile(rb"\x1b\]8;;([^\x1b\x07]*)(?:\x07|\x1b\\)")
STYLE = re.compile(rb"\x1b\[[0-9;:]*m")
ARROW = re.compile(
    rb"(?:" + STYLE.pattern + rb")* (?:" + STYLE.pattern + rb")*->(?:"
    + STYLE.pattern + rb")* (?:" + STYLE.pattern + rb")*"
)
MODE_FIELD = re.compile(rb"(?:^|[ \t])([.bdclps-])[rwxstST-]{9}[+@.]?(?=[ \t])")
ERASE_LINE = b"\r\x1b[2K"
SPINNER_DELAY = 0.3
SPINNER_INTERVAL = 0.12


def path_from_url(url: bytes) -> bytes | None:
    if not url.startswith(b"file://"):
        return None
    start = url.find(b"/", len(b"file://"))
    if start < 0:
        return None
    path = url[start:]
    if b"%" not in path:
        return path
    from urllib.parse import unquote_to_bytes

    return unquote_to_bytes(path)


def display_path(path: bytes) -> bytes:
    decoded = os.fsdecode(path)
    if decoded.isprintable():
        return path
    return os.fsencode(
        "".join(
            char if char.isprintable() else char.encode("unicode_escape").decode("ascii")
            for char in decoded
        )
    )


def show_absolute_target(row: bytes) -> bytes:
    if b"->" not in row:
        return row
    links = list(HYPERLINK.finditer(row))
    if len(links) < 2:
        return row
    source, source_end = links[:2]
    if not source[1].startswith(b"file://") or source_end[1]:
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
    source_path = path_from_url(source[1])
    if source_path is None:
        return row
    target_path = os.path.realpath(source_path) if os.path.islink(source_path) else source_path
    reset = b"\x1b[0m" if STYLE.search(arrow[0]) else b""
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
        metadata_end = row.find(b"\x1b]8;;")
        if metadata_end < 0:
            metadata_end = len(row)
        if row.find(b"\x1b[", 0, metadata_end) >= 0:
            mode = MODE_FIELD.search(STYLE.sub(b"", row[:metadata_end]))
        else:
            mode = MODE_FIELD.search(row, 0, metadata_end)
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


def terminal_rows(stdout_fd: int, stderr_fd: int) -> Iterator[bytes]:
    """Keep diagnostics separate and show progress only before the first output."""
    terminal = sys.stderr.buffer
    frames = cycle(("◐", "◓", "◑", "◒"))
    delay: float | None = SPINNER_DELAY
    spinning = False
    pending = b""
    with DefaultSelector() as selector:
        selector.register(stdout_fd, EVENT_READ)
        selector.register(stderr_fd, EVENT_READ)
        try:
            while selector.get_map():
                events = selector.select(delay)
                if not events:
                    terminal.write(ERASE_LINE + f"{next(frames)} 読み込み中…".encode("utf-8"))
                    terminal.flush()
                    spinning = True
                    delay = SPINNER_INTERVAL
                    continue
                for key, _ in events:
                    chunk = os.read(key.fd, 65536)
                    if not chunk:
                        selector.unregister(key.fileobj)
                        continue
                    if spinning:
                        terminal.write(ERASE_LINE)
                        terminal.flush()
                        spinning = False
                    delay = None
                    if key.fd == stderr_fd:
                        terminal.write(chunk)
                        terminal.flush()
                        continue
                    *lines, pending = (pending + chunk).split(b"\n")
                    for line in lines:
                        yield line + b"\n"
        finally:
            if spinning:
                terminal.write(ERASE_LINE)
                terminal.flush()
    if pending:
        yield pending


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
    animate = os.name == "posix" and use_color and sys.stderr.isatty()
    with subprocess.Popen(
        command + options + arguments[options_end:],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if animate else None,
    ) as listing:
        assert listing.stdout is not None
        rows: Iterable[bytes] = listing.stdout
        if listing.stderr is not None:
            rows = terminal_rows(listing.stdout.fileno(), listing.stderr.fileno())
        if reorder:
            rows = directories_before_files(rows)
        flush_first_row = animate
        try:
            for row in rows:
                row = show_absolute_target(row)
                sys.stdout.buffer.write(row if keep_hyperlinks else HYPERLINK.sub(b"", row))
                if flush_first_row:
                    sys.stdout.buffer.flush()
                    flush_first_row = False
            return listing.wait()
        except KeyboardInterrupt:
            listing.kill()
            return 130


if __name__ == "__main__":
    sys.exit(list_with_absolute_targets(sys.argv[1:]))
