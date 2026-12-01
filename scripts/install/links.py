#!/usr/bin/env python3
"""Install direct links and record which source belongs at each destination."""

import argparse
from collections.abc import Collection
import fcntl
import hashlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile


Specs = set[tuple[str, str]]  # (source, destination), relative to repo and target


def parse_specs(lines: list[str]) -> Specs:
    specs = set()
    for line in lines:
        if not line:
            continue
        source, separator, dest = line.partition(":")
        if not separator or any(
            part in {"", ".", ".."} or any(char in part for char in "\x00\r\n")
            for path in (source, dest) for part in path.split("/")
        ):
            raise ValueError(f"invalid link specification: {line!r}")
        specs.add((source, dest))
    return specs


def read_manifest(path: Path) -> Specs:
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:  # codex-rule-ignore: no previous installation record
        return set()
    if not stat.S_ISREG(mode):
        raise ValueError(f"manifest must be a regular file: {path}")
    try:
        return parse_specs(path.read_text().split("\n"))
    except ValueError as error:  # codex-rule-ignore: add manifest path to the validation error
        raise ValueError(f"{path}: {error}") from error


def write_manifest(path: Path, specs: Specs) -> None:
    if not specs:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.writelines(f"{source}:{dest}\n" for source, dest in sorted(specs))
            staged.close()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def link_source(path: Path) -> Path | None:
    if path.is_symlink():
        raw = path.parent / path.readlink()
        normalized = Path(os.path.normpath(raw))
        # Resolve parent traversal if it could change the meaning of the link.
        if ".." in raw.parts and raw.parent.resolve() != normalized.parent.resolve():
            return None
        return normalized
    return None


def obstruction(target: Path, relative: str) -> Path | None:
    path = target
    leaf = target / relative
    for part in Path(relative).parts:
        path /= part
        try:
            mode = path.lstat().st_mode
        except (FileNotFoundError, NotADirectoryError):  # codex-rule-ignore: no existing obstruction
            return None
        if path == leaf or not stat.S_ISDIR(mode):
            return path
    return None


def check_state_directory(repo: Path, directory: Path) -> None:
    for path in (directory, *directory.parents):
        if path == repo:
            return
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise ValueError(f"installer state must be in a real directory: {path}")


def owned_links(repo: Path, target: Path, specs: Specs) -> set[Path]:
    owned = set()
    for source, dest in specs:
        path = target / dest
        if obstruction(target, dest) == path and link_source(path) == repo / source:
            owned.add(path)
    return owned


def published_source(source: str, preview: list[str] | None) -> str:
    if preview:
        stage, published = map(Path, preview)
        if Path(source).is_relative_to(stage):
            return (published / Path(source).relative_to(stage)).as_posix()
    return source


def backup_path(path: Path, reserved: set[Path]) -> Path:
    backup = path.with_name(f"{path.name}.bak")
    index = 0
    while backup in reserved or backup.exists() or backup.is_symlink():
        index += 1
        backup = path.with_name(f"{path.name}.bak.{index}")
    return backup


def remove_links(
    paths: set[Path], target: Path, *, dry_run: bool, keep_dirs: Collection[Path] = (),
) -> None:
    for path in sorted(paths):
        if dry_run:
            print(f"remove {path}")
            continue
        path.unlink()
        for parent in path.parents:
            if parent == target or parent in keep_dirs:
                break
            try:
                parent.rmdir()
            except OSError:  # codex-rule-ignore: already removed or still contains entries
                break


def install_links(
    args: argparse.Namespace, repo: Path, target: Path, manifest: Path, recorded: Specs,
) -> None:
    desired = {}
    for source, dest in sorted(parse_specs(args.specs.read_text().split("\n"))):
        original = repo / source
        if not original.exists() and not original.is_symlink():
            print(f"skip {original}")
            continue
        if dest in desired:
            raise ValueError(f"multiple sources for link destination: {dest}")
        desired[dest] = published_source(source, args.preview_source)
    for dest in desired:
        if any(str(parent) in desired for parent in Path(dest).parents):
            raise ValueError(f"nested link destination: {dest}")

    active = {(source, dest) for dest, source in desired.items()}
    removals = owned_links(repo, target, recorded - active)
    retained = owned_links(repo, target, active)
    reserved = {path for dest in desired for path in (target / dest, *(target / dest).parents)}
    backups = {}
    for dest in desired:
        path = target / dest
        blocked = obstruction(target, dest)
        if blocked is None or blocked in removals or path in retained:
            continue
        if blocked not in backups:
            backups[blocked] = backup_path(blocked, reserved)

    if not args.dry_run:
        # Record both sets before applying changes so a retry can find partial work.
        pending = recorded | active
        if pending != recorded:
            write_manifest(manifest, pending)
    remove_links(removals, target, dry_run=args.dry_run, keep_dirs=backups)
    for path, backup in backups.items():
        if not args.dry_run:
            path.rename(backup)
        print(f"backup {path} -> {backup}")
    for dest, source in desired.items():
        path = target / dest
        if args.dry_run:
            print(f"preview {path} <- {repo / source}")
        elif path not in retained:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.symlink_to(repo / source)
    if not args.dry_run and recorded - active:
        write_manifest(manifest, active)
    if desired or removals:
        print("done")


def apply_links(args: argparse.Namespace, repo: Path, target: Path) -> None:
    target_id = hashlib.sha256(os.fsencode(target)).hexdigest()
    directory = repo / ".generated/link-manifests" / target_id
    check_state_directory(repo, directory)
    manifest = directory / f"{args.package}.links"
    recorded = read_manifest(manifest)
    if args.uninstall:
        removals = owned_links(repo, target, recorded)
        remove_links(removals, target, dry_run=args.dry_run)
        if not args.dry_run:
            manifest.unlink(missing_ok=True)
        if removals:
            print("done")
        return
    install_links(args, repo, target, manifest, recorded)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--target", type=Path, required=True)
    parser.add_argument("--package", required=True)
    parser.add_argument("--specs", type=Path)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--uninstall", action="store_true")
    parser.add_argument("--preview-source", nargs=2, metavar=("STAGED", "PUBLISHED"))
    args = parser.parse_args()
    if not args.uninstall and args.specs is None:
        parser.error("--specs is required for installation")
    try:
        if not re.fullmatch(r"[A-Za-z0-9._][A-Za-z0-9._-]*", args.package) or args.package in {".", ".."}:
            raise ValueError(f"invalid link package: {args.package}")
        if not args.target.is_absolute():
            raise ValueError(f"link target must be absolute: {args.target}")
        if args.preview_source and not args.dry_run:
            raise ValueError("--preview-source requires --dry-run")
        repo = args.repo.resolve(strict=True)
        target = args.target.resolve()
        # A checkout's manifest updates and their link mutations share one lock.
        descriptor = os.open(repo, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_SH if args.dry_run else fcntl.LOCK_EX)
            apply_links(args, repo, target)
        finally:
            os.close(descriptor)
        return 0
    except (OSError, RuntimeError, ValueError) as error:  # codex-rule-ignore: report CLI failures
        print(f"install-links: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
