import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.install_helpers import run_installer_functions

ROOT = Path(__file__).resolve().parents[1]


def deploy(home: Path, *args: str, manifest: Path | None = None, offline: bool = False,
           git_env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(ROOT / 'scripts/external-skills.py'), '--home', str(home)]
    if manifest is not None:
        command.extend(['--manifest', str(manifest)])
    env = {**os.environ, **(git_env or {}), 'DOTFILES_EXTERNAL_SKILLS_OFFLINE': str(int(offline))}
    return subprocess.run(command + list(args), env=env, capture_output=True, text=True,
                          encoding='utf-8', timeout=30, check=False)


def test_previews_pinned_skills_for_both_runtimes_without_writes(tmp_path: Path) -> None:
    home = tmp_path / 'home'
    claude = home / 'custom claude' / 'skills'
    result = deploy(home, 'install', '--dry-run', '--claude-skills', str(claude), '--codex')
    assert result.returncode == 0, result.stderr
    for root in (claude, home / '.agents' / 'skills'):
        for skill in ('yomiyasu', 'textlint-ai-writing', 'ponytail', 'humanizer',
                      'i-have-adhd', 'security-audit'):
            assert str(root / skill) in result.stdout
        assert str(root / 'unslop') not in result.stdout
    assert not home.exists()


@pytest.mark.skipif(os.name == 'nt', reason='install.sh uses the POSIX shell in WSL on Windows')
def test_installer_uses_the_selected_claude_root_without_placing_codex_skills(tmp_path: Path) -> None:
    result = run_installer_functions(tmp_path, '''
        export DOTFILES_EXTERNAL_SKILLS_OFFLINE=1
        CLAUDE_CONFIG_ROOT="$HOME/alternate claude"
        deploy_external_skills install true false
        test -f "$CLAUDE_CONFIG_ROOT/skills/textlint-ai-writing/SKILL.md"
        test -f "$CLAUDE_CONFIG_ROOT/skills/security-audit/agents/openai.yaml"
        test ! -e "$HOME/.agents/skills"
        deploy_external_skills uninstall true false
        test ! -L "$CLAUDE_CONFIG_ROOT/skills/textlint-ai-writing"
        test ! -L "$CLAUDE_CONFIG_ROOT/skills/security-audit"
    ''')
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize('operation', ['install', 'uninstall'])
def test_installs_pinned_resources_reuses_cache_and_removes_only_owned_links(
    tmp_path: Path, operation: str,
) -> None:
    upstream = tmp_path / 'upstream'
    upstream.mkdir()

    def git(*args: str) -> str:
        return subprocess.check_output(['git', '-C', str(upstream), *args], text=True).strip()

    git('init', '-q')
    skill = upstream / 'skills/demo'
    skill.mkdir(parents=True)
    (skill / 'SKILL.md').write_text('---\nname: demo\ndescription: Demo.\n---\nPinned.\n')
    (skill / 'example.md').write_text('Pinned reference.')
    (upstream / 'LICENSE').write_text('Test license')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'Pinned')
    revision = git('rev-parse', 'HEAD')
    (skill / 'example.md').write_text('Newer reference.')
    git('add', '.')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.com', 'commit', '-qm', 'Newer')
    newer_revision = git('rev-parse', 'HEAD')

    manifest = tmp_path / 'skills.json'
    entry = {'repository': 'example/demo', 'revision': revision, 'path': 'skills/demo', 'license': 'LICENSE'}
    manifest.write_text(json.dumps({'demo': entry}))
    home = tmp_path / 'home'
    claude = home / 'custom claude' / 'skills'
    codex = home / '.agents/skills'
    options = ('--claude-skills', str(claude), '--codex')
    git_env = {'GIT_ALLOW_PROTOCOL': 'file', 'GIT_CONFIG_COUNT': '1',
               'GIT_CONFIG_KEY_0': f'url.{upstream.as_posix()}.insteadOf',
               'GIT_CONFIG_VALUE_0': 'https://github.com/example/demo.git'}

    result = deploy(home, 'install', *options, manifest=manifest, offline=True)
    assert result.returncode == 0, result.stderr
    assert 'demo' in result.stderr
    assert not (codex / 'demo').exists()

    first = deploy(home, 'install', *options, manifest=manifest, git_env=git_env)
    assert first.returncode == 0, first.stderr
    assert (claude / 'demo').is_symlink(), first.stderr
    assert (claude / 'demo').readlink() == (codex / 'demo').readlink()
    assert (codex / 'demo/example.md').read_text() == 'Pinned reference.'
    assert (claude / 'demo/LICENSE').read_text() == 'Test license'

    (codex / 'demo').unlink()
    (codex / 'demo').mkdir()
    (codex / 'demo/SKILL.md').write_text('Existing user skill')
    repeated = deploy(home, 'install', *options, manifest=manifest, offline=True)
    assert repeated.returncode == 0, repeated.stderr
    assert (claude / 'demo/example.md').read_text() == 'Pinned reference.'
    assert (codex / 'demo/SKILL.md').read_text() == 'Existing user skill'

    manifest.write_text(json.dumps({'demo': dict(entry, revision=newer_revision)}))
    unavailable = deploy(home, 'install', *options, manifest=manifest, offline=True)
    assert unavailable.returncode == 0, unavailable.stderr
    assert (claude / 'demo/example.md').read_text() == 'Pinned reference.'
    updated = deploy(home, 'install', *options, manifest=manifest, git_env=git_env)
    assert updated.returncode == 0, updated.stderr
    assert (claude / 'demo/example.md').read_text() == 'Newer reference.'
    assert (codex / 'demo/SKILL.md').read_text() == 'Existing user skill'

    # 通常の再配置でも、配布対象から外れたスキルの管理リンクだけを解除する。
    cached = (claude / 'demo').readlink()
    manifest.write_text('{}')
    preview = deploy(home, operation, '--dry-run', *options, manifest=manifest, offline=True)
    assert preview.returncode == 0, preview.stderr
    assert str(claude / 'demo') in preview.stdout
    assert (claude / 'demo').is_symlink()
    removed = deploy(home, operation, *options, manifest=manifest, offline=True)
    assert removed.returncode == 0, removed.stderr
    assert not (claude / 'demo').is_symlink()
    assert (cached / 'example.md').read_text() == 'Newer reference.'
    assert (codex / 'demo/SKILL.md').read_text() == 'Existing user skill'


@pytest.mark.parametrize('slug', ['../demo', 'demo', 'user/repo/extra'])
def test_rejects_invalid_repository_before_install(tmp_path: Path, slug: str) -> None:
    manifest = tmp_path / 'skills.json'
    manifest.write_text(json.dumps({'demo': {'repository': slug, 'revision': 'a' * 40,
                                             'path': 'skills/demo'}}))
    home = tmp_path / 'home'
    result = deploy(home, 'install', '--codex', manifest=manifest, offline=True)
    assert result.returncode != 0
    assert 'repository' in result.stderr
    assert not home.exists()
