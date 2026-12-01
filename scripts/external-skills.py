#!/usr/bin/env python3
"""Deploy pinned standalone skills into both runtimes' personal skill folders."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

MANIFEST = Path(__file__).resolve().parents[1] / 'common/external-skills/manifest.json'
SKILL_NAME = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
COMMIT = re.compile(r'[0-9a-f]{40}')
CACHE_REVISION = re.compile(r'(?:[0-9a-f]{40}-[0-9a-f]{16}|local-[0-9a-f]{64})')
REPOSITORY = re.compile(r'[A-Za-z0-9_-]+/[A-Za-z0-9][A-Za-z0-9_.-]*')


def asset_path(value: str) -> PurePosixPath:
    parts = value.split('/')
    if any(part in ('', '.', '..') or part.lower() == '.git' for part in parts):
        raise ValueError(f'invalid skill resource path: {value}')
    if any(character in value for character in ('\\', ':', '\n', '\r', '\0')):
        raise ValueError(f'invalid skill resource path: {value}')
    return PurePosixPath(value)


@dataclass(frozen=True)
class Skill:
    name: str
    repository: str
    revision: str
    source: PurePosixPath | None
    license: PurePosixPath | None

    @classmethod
    def from_manifest(cls, name: str, entry: dict[str, str]) -> Skill:
        if not SKILL_NAME.fullmatch(name):
            raise ValueError(f'invalid skill name: {name}')
        if not isinstance(entry, dict) or set(entry) - {'repository', 'revision', 'path', 'license'}:
            raise ValueError(f'{name}: invalid manifest entry')
        repository, revision = entry.get('repository'), entry.get('revision')
        if not isinstance(repository, str) or not REPOSITORY.fullmatch(repository):
            raise ValueError(f'{name}: invalid GitHub repository')
        if not isinstance(revision, str) or not COMMIT.fullmatch(revision):
            raise ValueError(f'{name}: a full commit SHA is required')
        paths = [entry[key] for key in ('path', 'license') if key in entry]
        if any(not isinstance(path, str) for path in paths) or ('license' in entry and 'path' not in entry):
            raise ValueError(f'{name}: invalid skill resource configuration')
        return cls(name, repository, revision,
                   asset_path(entry['path']) if 'path' in entry else None,
                   asset_path(entry['license']) if 'license' in entry else None)

    def materialize(self, cache: Path, local_root: Path, offline: bool) -> Path | None:
        parent = cache / self.name
        if self.source is None:
            local = local_root / self.name
            resources = local_resources(local)
            digest = hashlib.sha256()
            digest.update(self.revision.encode())
            for relative, content in resources.items():
                digest.update(relative.as_posix().encode() + b'\0')
                digest.update(hashlib.sha256(content).digest())
            directory = parent / f'local-{digest.hexdigest()}'
        else:
            recipe = f'{self.repository}\0{self.source}\0{self.license}'
            recipe_digest = hashlib.sha256(recipe.encode()).hexdigest()[:16]
            directory = parent / f'{self.revision}-{recipe_digest}'

        if cache.is_symlink() or parent.is_symlink():
            raise ValueError(f'expected real cache directories: {parent}')
        if cached_skill(directory):
            return directory
        if self.source is not None and offline:
            return None
        for folder in (cache, parent):
            ensure_directory(folder)
        with tempfile.TemporaryDirectory(prefix='.prepare-', dir=parent) as temporary:
            staging = Path(temporary)
            candidate = staging / 'skill'
            if self.source is None:
                for relative, content in resources.items():
                    target = candidate / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
            else:
                self.export(staging, candidate)
            if not cached_skill(candidate):
                raise ValueError('SKILL.md is missing')
            try:
                candidate.rename(directory)
            except OSError:  # codex-rule-ignore: concurrent publication of the same pin is sufficient
                if not cached_skill(directory):
                    raise
        return directory

    def export(self, staging: Path, destination: Path) -> None:
        assert self.source is not None
        git_dir = staging / 'git'
        run_git(staging, 'init', '--bare', '--quiet', str(git_dir))
        run_git(git_dir, 'fetch', '--quiet', '--depth=1', '--no-tags',
                f'https://github.com/{self.repository}.git', self.revision)
        paths = [self.source.as_posix()]
        if self.license:
            paths.append(self.license.as_posix())
        archive = run_git(git_dir, 'archive', '--format=tar', self.revision, '--', *paths)
        skill_root = self.source.parent if self.source.name == 'SKILL.md' else self.source
        with tarfile.open(fileobj=io.BytesIO(archive), mode='r:') as bundle:
            for member in bundle:
                if member.isdir():
                    continue
                path = asset_path(member.name)
                relative = PurePosixPath(path.name) if path == self.license else path.relative_to(skill_root)
                content = bundle.extractfile(member) if member.isfile() else None
                if content is None:
                    raise ValueError(f'only regular skill resources can be installed: {path}')
                target = destination.joinpath(*relative.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with content, target.open('xb') as output:
                    shutil.copyfileobj(content, output)
                target.chmod(0o755 if member.mode & 0o111 else 0o644)


def run_git(directory: Path, *args: str) -> bytes:
    env = {key: value for key, value in os.environ.items()
           if key not in {'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR'}}
    env['GIT_TERMINAL_PROMPT'] = '0'
    result = subprocess.run(['git', *args], cwd=directory, env=env,
                            capture_output=True, timeout=15, check=False)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.decode(errors='replace').strip() or f'git {args[0]} failed')
    return result.stdout


def local_resources(directory: Path) -> dict[Path, bytes]:
    if directory.is_symlink() or not directory.is_dir():
        raise ValueError(f'expected a real skill directory: {directory}')
    resources = {}
    for resource in sorted(directory.rglob('*')):
        if resource.is_symlink():
            raise ValueError(f'only regular skill resources can be installed: {resource}')
        if resource.is_file():
            resources[resource.relative_to(directory)] = resource.read_bytes()
    return resources


def cached_skill(directory: Path) -> bool:
    skill_file = directory / 'SKILL.md'
    return directory.is_dir() and not directory.is_symlink() and skill_file.is_file() and not skill_file.is_symlink()


def ensure_directory(directory: Path) -> None:
    if directory.is_symlink():
        raise ValueError(f'expected a real directory: {directory}')
    directory.mkdir(parents=True, exist_ok=True)


def read_owned_link(link: Path, cache: Path) -> Path | None:
    if not link.is_symlink():
        return None
    try:
        target = link.readlink()
    except FileNotFoundError:  # codex-rule-ignore: another invocation already removed the link
        return None
    if os.name == 'nt':
        # Windows can return a device path for an ordinary absolute symlink.
        value = str(target)
        if value.startswith('\\\\?\\UNC\\'):
            target = Path('\\\\' + value[8:])
        else:
            target = Path(value.removeprefix('\\\\?\\'))
    if target.parent == cache / link.name and CACHE_REVISION.fullmatch(target.name):
        return target
    return None


def install_link(directory: Path, target: Path, cache: Path) -> None:
    previous = read_owned_link(target, cache)
    if previous == directory:
        return
    if previous is None and (target.is_symlink() or target.exists()):
        print(f'外部スキル: 既存の配置を保持: {target}', file=sys.stderr)
        return
    ensure_directory(target.parent)
    if previous is None:
        try:
            target.symlink_to(directory, target_is_directory=True)
        except FileExistsError:  # codex-rule-ignore: preserve a concurrent placement
            return
    else:
        with tempfile.TemporaryDirectory(prefix='.skill-link-', dir=target.parent) as temporary:
            replacement = Path(temporary) / 'link'
            replacement.symlink_to(directory, target_is_directory=True)
            if os.name == 'nt':
                # Windows cannot replace directory symlinks via os.replace.
                backup = Path(temporary) / 'previous'
                target.rename(backup)
                try:
                    replacement.rename(target)
                except OSError:  # codex-rule-ignore: restore the old link unless another installer won
                    if not target.is_symlink() and not target.exists():
                        backup.rename(target)
                    raise
            else:
                replacement.replace(target)
    print(f'外部スキル: 配置: {target}')


def remove_links(root: Path, cache: Path, keep: set[str], dry_run: bool) -> None:
    if not root.is_dir():
        return
    for link in sorted(root.iterdir()):
        if link.name in keep or read_owned_link(link, cache) is None:
            continue
        if not dry_run:
            link.unlink(missing_ok=True)
        prefix = '[ドライラン] ' if dry_run else ''
        print(f'{prefix}外部スキル: リンク解除: {link}')


def deploy(args: argparse.Namespace) -> None:
    if not args.home.is_absolute():
        raise ValueError('--home must be an absolute directory')
    cache = args.home / '.local/share/dotfiles/external-skills'
    roots = [root for root in (args.claude_skills, args.home / '.agents/skills' if args.codex else None)
             if root is not None]
    if not roots:
        return
    for root in roots:
        if not root.is_absolute() or root.is_symlink() or root.parent.is_symlink():
            raise ValueError(f'invalid skills directory: {root}')

    if args.operation == 'uninstall':
        for root in roots:
            remove_links(root, cache, set(), args.dry_run)
        return

    manifest = json.loads(args.manifest.read_text(encoding='utf-8'))
    if not isinstance(manifest, dict):
        raise TypeError('expected a skills manifest object')
    skills = [Skill.from_manifest(name, entry) for name, entry in manifest.items()]
    offline = os.environ.get('DOTFILES_EXTERNAL_SKILLS_OFFLINE') == '1'
    for skill in skills:
        if args.dry_run:
            for root in roots:
                print(f'[ドライラン] 外部スキル: 配置候補: {root / skill.name}')
            continue
        try:
            directory = skill.materialize(cache, args.manifest.parent, offline)
        except (OSError, RuntimeError, ValueError, tarfile.TarError, subprocess.TimeoutExpired) as error:
            print(f'外部スキル: {skill.name} の取得・検証に失敗: {error}', file=sys.stderr)
            continue
        if directory is None:
            print(f'外部スキル: {skill.name} の固定版はキャッシュにありません', file=sys.stderr)
            continue
        for root in roots:
            install_link(directory, root / skill.name, cache)
    for root in roots:
        remove_links(root, cache, set(manifest), args.dry_run)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('operation', choices=('install', 'uninstall'))
    parser.add_argument('--home', type=Path, required=True)
    parser.add_argument('--claude-skills', type=Path)
    parser.add_argument('--codex', action='store_true')
    parser.add_argument('--dry-run', action='store_true')
    parser.add_argument('--manifest', type=Path, default=MANIFEST)
    try:
        deploy(parser.parse_args())
    except (OSError, TypeError, ValueError) as error:  # codex-rule-ignore: CLI reports a deployment failure
        print(f'external-skills: {error}', file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
