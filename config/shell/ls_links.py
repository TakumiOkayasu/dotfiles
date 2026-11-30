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
from time import monotonic


# GNU ls terminates OSC 8 hyperlinks with BEL; eza uses ST.
HYPERLINK = re.compile(rb"\x1b\]8;;([^\x1b\x07]*)(?:\x07|\x1b\\)")
HYPERLINK_START = b"\x1b]8;;"
STYLE = re.compile(rb"\x1b\[[0-9;:]*m")
ARROW = re.compile(
    rb"(?:" + STYLE.pattern + rb")* (?:" + STYLE.pattern + rb")*->(?:"
    + STYLE.pattern + rb")* (?:" + STYLE.pattern + rb")*"
)
MODE_FIELD = re.compile(rb"(?:^|[ \t])([.bdclps-])[rwxstST-]{9}[+@.]?(?=[ \t])")
ERASE_LINE = b"\r\x1b[2K"
SPINNER_DELAY = 0.3
SPINNER_INTERVAL = 0.12
EZA_LEGACY_HYPERLINK_ERROR = b"eza: Flag --hyperlink cannot take a value\n"


class LegacyHyperlinkFlag(Exception):
    """Older eza versions require the bare --hyperlink flag."""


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


def strip_hyperlinks(row: bytes, terminator: bytes) -> bytes:
    """Strip the usual single OSC 8 pair, with regex support for other rows."""
    start = row.find(HYPERLINK_START)
    if start < 0:
        return row
    url_start = start + len(HYPERLINK_START)
    url_end = row.find(terminator, url_start)
    if (
        url_end >= 0
        and row.find(b"\x1b", url_start, url_end) < 0
        and row.find(b"\x07", url_start, url_end) < 0
    ):
        label_start = url_end + len(terminator)
        close = row.find(HYPERLINK_START, label_start)
        if close >= 0 and row.startswith(terminator, close + len(HYPERLINK_START)):
            label_end = close + len(HYPERLINK_START) + len(terminator)
            if row.find(HYPERLINK_START, label_end) < 0:
                return row[:start] + row[label_start:close] + row[label_end:]
    return HYPERLINK.sub(b"", row)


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


def row_mode(row: bytes) -> bytes | None:
    mode = MODE_FIELD.match(row)
    if mode is None and row.startswith(b"\x1b["):
        # eza colors each permission character. Strip just the leading field.
        end = row.find(b" ")
        if end >= 0:
            mode = MODE_FIELD.match(STYLE.sub(b"", row[:end + 1]))
    if mode is None:
        # Custom columns such as inode or block size can precede the permissions.
        metadata_end = row.find(HYPERLINK_START)
        if metadata_end < 0:
            metadata_end = len(row)
        if row.find(b"\x1b[", 0, metadata_end) >= 0:
            mode = MODE_FIELD.search(STYLE.sub(b"", row[:metadata_end]))
        else:
            mode = MODE_FIELD.search(row, 0, metadata_end)
    return mode[1] if mode is not None else None


def directories_before_files(rows: Iterable[bytes]) -> Iterator[bytes]:
    # Both backends also group symlinks to directories. Use the displayed mode instead.
    files = []
    for row in rows:
        mode = row_mode(row)
        if mode is None:
            yield from files
            files.clear()
        elif mode != b"d":
            files.append(row)
            continue
        yield row
    yield from files


class Spinner:
    def __init__(self, enabled: bool) -> None:
        self.deadline = monotonic() + SPINNER_DELAY if enabled else None
        self.frames = cycle(("◐", "◓", "◑", "◒"))
        self.visible = False

    def timeout(self) -> float | None:
        if self.deadline is None:
            return None
        return max(0.0, self.deadline - monotonic())

    def refresh(self) -> None:
        if self.deadline is not None and monotonic() >= self.deadline:
            sys.stderr.buffer.write(ERASE_LINE + f"{next(self.frames)} 読み込み中…".encode("utf-8"))
            sys.stderr.buffer.flush()
            self.visible = True
            self.deadline = monotonic() + SPINNER_INTERVAL

    def stop(self) -> None:
        self.deadline = None
        if self.visible:
            sys.stderr.buffer.write(ERASE_LINE)
            sys.stderr.buffer.flush()
            self.visible = False

    def write_diagnostic(self, chunk: bytes) -> None:
        self.stop()
        sys.stderr.buffer.write(chunk)
        sys.stderr.buffer.flush()


def piped_rows(listing: subprocess.Popen[bytes], spinner: Spinner, retry_hyperlink: bool) -> Iterator[bytes]:
    """Keep diagnostics separate and show progress only before the first output."""
    assert listing.stdout is not None and listing.stderr is not None
    stdout_fd, stderr_fd = listing.stdout.fileno(), listing.stderr.fileno()
    pending = b""
    saw_stdout = False
    legacy_error = b"" if retry_hyperlink else None
    with DefaultSelector() as selector:
        selector.register(stdout_fd, EVENT_READ)
        selector.register(stderr_fd, EVENT_READ)
        while selector.get_map():
            for key, _ in selector.select(spinner.timeout()):
                chunk = os.read(key.fd, 65536)
                if not chunk:
                    selector.unregister(key.fileobj)
                    continue
                if key.fd == stderr_fd:
                    if legacy_error is not None:
                        chunk = legacy_error + chunk
                        if EZA_LEGACY_HYPERLINK_ERROR.startswith(chunk):
                            legacy_error = chunk
                            continue
                        legacy_error = None
                    spinner.write_diagnostic(chunk)
                    continue
                saw_stdout = True
                lines = (pending + chunk).split(b"\n")
                pending = lines.pop()
                for line in lines:
                    yield line + b"\n"
            if selector.get_map():
                spinner.refresh()
    if legacy_error:
        if not saw_stdout and legacy_error == EZA_LEGACY_HYPERLINK_ERROR and listing.wait() == 3:
            raise LegacyHyperlinkFlag
        spinner.write_diagnostic(legacy_error)
    if pending:
        yield pending


def print_listing(
    command: list[str], spinner: Spinner, animate: bool, reorder: bool,
    keep_hyperlinks: bool, terminator: bytes, *, retry_hyperlink: bool = False,
) -> int:
    with subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE if animate or retry_hyperlink else None,
    ) as listing:
        assert listing.stdout is not None
        rows: Iterable[bytes] = listing.stdout
        if listing.stderr is not None:
            rows = piped_rows(listing, spinner, retry_hyperlink)
        if reorder:
            rows = directories_before_files(rows)
        output = sys.stdout.buffer
        flush_first_row = animate
        try:
            for row in rows:
                if b"->" in row:
                    row = show_absolute_target(row)
                if not keep_hyperlinks:
                    row = strip_hyperlinks(row, terminator)
                if flush_first_row:
                    spinner.stop()
                    output.write(row)
                    output.flush()
                    flush_first_row = False
                else:
                    output.write(row)
            return listing.wait()
        except KeyboardInterrupt:
            listing.kill()
            return 130


def list_with_absolute_targets(arguments: list[str]) -> int:
    # The interactive eza alias can prepend `env -u EZA_STRICT`.
    if arguments[:3] == ["env", "-u", "EZA_STRICT"]:
        os.environ.pop("EZA_STRICT", None)
        arguments = arguments[3:]
    options_end = arguments.index("--") if "--" in arguments else len(arguments)
    executable = arguments[0]
    is_eza = os.path.basename(executable) == "eza"
    requested = arguments[1:options_end]
    reorder = "--group-directories-first" in requested and plain_long_rows(requested)
    is_terminal = sys.stdout.isatty()
    use_color = is_terminal and os.environ.get("TERM", "") not in ("", "dumb")
    keep_hyperlinks = False
    options: list[str] = []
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
    spinner = Spinner(animate)
    options.extend(arguments[options_end:])
    command = [executable, "--hyperlink=always", *options]
    terminator = b"\x1b\\" if is_eza else b"\x07"
    try:
        try:
            return print_listing(
                command, spinner, animate, reorder, keep_hyperlinks, terminator, retry_hyperlink=is_eza,
            )
        except LegacyHyperlinkFlag:
            command[1] = "--hyperlink"
            return print_listing(command, spinner, animate, reorder, keep_hyperlinks, terminator)
    finally:
        spinner.stop()


if __name__ == "__main__":
    sys.exit(list_with_absolute_targets(sys.argv[1:]))
