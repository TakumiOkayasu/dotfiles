"""Direct links keep the repository settings as the source of truth."""

import os
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

from tests.install_helpers import LINK_BACKEND, run_link_backend


def install(
    repo: Path, home: Path, *, spec: str = "config/bashrc:.bashrc", dry_run: bool = False,
) -> subprocess.CompletedProcess[str]:
    return run_link_backend(repo, home, "shell", spec, dry_run=dry_run)


def setup_paths(tmp_path: Path) -> tuple[Path, Path, Path]:
    repo = tmp_path / "repo"
    source = repo / "config/bashrc"
    source.parent.mkdir(parents=True)
    source.write_text("# shared settings\n")
    home = tmp_path / "home"
    home.mkdir()
    return repo, home, source


def test_append_through_installed_rc_changes_tracked_source(tmp_path: Path) -> None:
    repo, home, source = setup_paths(tmp_path)
    subprocess.run(["git", "init", "-q", str(repo)], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "config/bashrc"], check=True)
    result = install(repo, home)
    assert result.returncode == 0, result.stderr
    assert (home / ".bashrc").readlink() == source
    with (home / ".bashrc").open("a") as rc:
        rc.write("export TOOL_MODE=shared\n")
    assert "export TOOL_MODE=shared" in source.read_text()
    diff = subprocess.run(["git", "-C", str(repo), "diff", "--", "config/bashrc"],
                          capture_output=True, text=True, check=True)
    assert "+export TOOL_MODE=shared" in diff.stdout


def test_dry_run_does_not_materialize_packages(tmp_path: Path) -> None:
    repo, home, _ = setup_paths(tmp_path)
    result = install(repo, home, dry_run=True)
    assert result.returncode == 0, result.stderr
    assert list(home.iterdir()) == []
    assert sorted(p.name for p in repo.iterdir()) == ["config"]


def test_uninstall_preserves_replaced_local_file(tmp_path: Path) -> None:
    repo, home, source = setup_paths(tmp_path)
    assert install(repo, home).returncode == 0
    rc = home / ".bashrc"
    rc.unlink()
    rc.write_text("# local replacement\n")
    result = run_link_backend(repo, home, "shell", uninstall=True)
    assert result.returncode == 0, result.stderr
    assert rc.read_text() == "# local replacement\n"
    assert source.read_text() == "# shared settings\n"


def test_install_backs_up_a_conflicting_local_file(tmp_path: Path) -> None:
    repo, home, source = setup_paths(tmp_path)
    rc = home / ".bashrc"
    rc.write_text("# keep existing\n")
    result = install(repo, home)
    assert result.returncode == 0, result.stderr
    assert rc.readlink() == source
    assert (home / ".bashrc.bak").read_text() == "# keep existing\n"
    assert source.read_text() == "# shared settings\n"


def test_uninstall_never_follows_a_replaced_parent_link(tmp_path: Path) -> None:
    repo, home, source = setup_paths(tmp_path)
    result = install(repo, home, spec="config/bashrc:.config/rc")
    assert result.returncode == 0, result.stderr
    parent = home / ".config"
    (parent / "rc").unlink()
    parent.rmdir()
    external = tmp_path / "external"
    external.mkdir()
    (external / "rc").symlink_to(source)
    parent.symlink_to(external)

    result = run_link_backend(repo, home, "shell", uninstall=True)
    assert result.returncode == 0, result.stderr
    assert parent.readlink() == external
    assert (external / "rc").readlink() == source


def test_fresh_install_and_reinstall_keep_one_direct_link(tmp_path: Path) -> None:
    """再実行で同じリンクを作り直さず、記録には原本と配置先だけが含まれる。"""
    repo, home, source = setup_paths(tmp_path)
    rc = home / ".bashrc"
    result = install(repo, home)
    assert result.returncode == 0, result.stderr
    assert rc.readlink() == source
    inode = rc.lstat().st_ino

    result = install(repo, home)
    assert result.returncode == 0, result.stderr
    assert rc.readlink() == source
    assert rc.lstat().st_ino == inode
    (manifest,) = (repo / ".generated/link-manifests").rglob("*.links")
    assert manifest.read_text() == "config/bashrc:.bashrc\n"


def test_uninstall_is_scoped_to_the_installation_target(tmp_path: Path) -> None:
    """別の HOME へのインストール後も、元の HOME の削除済み原本を追跡する。"""
    repo, home, source = setup_paths(tmp_path)
    other_home = tmp_path / "other home"
    other_home.mkdir()
    replacement = repo / "config/replacement"
    replacement.write_text("# another setting\n")

    first = install(repo, home)
    assert first.returncode == 0, first.stderr
    second = install(repo, other_home, spec="config/replacement:.replacement")
    assert second.returncode == 0, second.stderr
    source.unlink()
    result = run_link_backend(repo, home, "shell", uninstall=True)
    assert result.returncode == 0, result.stderr

    assert not os.path.lexists(home / ".bashrc")
    assert not os.path.lexists(other_home / ".bashrc")
    assert (other_home / ".replacement").readlink() == replacement


def test_uninstall_can_clean_up_a_partially_applied_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    """2件目の配置が失敗しても、次の実行で1件目の所有リンクを解除できる。"""
    repo, home, source = setup_paths(tmp_path)
    other_source = repo / "config/other"
    other_source.write_text("# other setting\n")
    real_symlink = Path.symlink_to

    def fail_on_second(path: Path, destination: Path) -> None:
        if path == home / ".other":
            raise OSError("injected failure while creating the second link")
        real_symlink(path, destination)

    specifications = tmp_path / "links"
    specifications.write_text("config/bashrc:.bashrc\nconfig/other:.other\n")
    main = runpy.run_path(str(LINK_BACKEND))["main"]
    argv = [str(LINK_BACKEND), "--repo", str(repo), "--target", str(home), "--package", "shell",
            "--specs", str(specifications)]
    with monkeypatch.context() as fault:
        fault.setattr(sys, "argv", argv)
        fault.setattr(Path, "symlink_to", fail_on_second)
        assert main() == 2
    assert (home / ".bashrc").readlink() == source
    assert not os.path.lexists(home / ".other")

    result = run_link_backend(repo, home, "shell", uninstall=True)
    assert result.returncode == 0, result.stderr
    assert not os.path.lexists(home / ".bashrc")
    assert not list((repo / ".generated/link-manifests").rglob("*.links"))


def test_uninstall_preserves_a_retargeted_link(tmp_path: Path) -> None:
    """別のリンクを経由して同じ原本に到達する場合も、利用者のリンクを保持する。"""
    repo, home, source = setup_paths(tmp_path)
    first = install(repo, home)
    assert first.returncode == 0, first.stderr
    replacement = tmp_path / "my-settings"
    replacement.symlink_to(source)
    rc = home / ".bashrc"
    rc.unlink()
    rc.symlink_to(replacement)

    result = run_link_backend(repo, home, "shell", uninstall=True)
    assert result.returncode == 0, result.stderr
    assert rc.readlink() == replacement
    assert source.read_text() == "# shared settings\n"


def test_reinstall_can_replace_an_emptied_managed_directory(tmp_path: Path) -> None:
    """更新で配置対象から外れたリンクを取り除いて空になったディレクトリを、同じ実行内で直接リンクに替える。"""
    repo, home, source = setup_paths(tmp_path)
    first = install(repo, home, spec="config/bashrc:.config/rc")
    assert first.returncode == 0, first.stderr

    result = install(repo, home, spec="config/bashrc:.config")
    assert result.returncode == 0, result.stderr
    assert (home / ".config").readlink() == source
    assert list((home / ".config.bak").iterdir()) == []
