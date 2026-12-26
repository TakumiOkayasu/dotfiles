"""既存の Codex 設定から、配布済みのフック定義だけを更新する。"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

try:
    import tomllib
except ImportError:
    sys.exit("既存の config.toml を検証するには Python 3.11 以上が必要です。設定は変更していません。")


DISPATCHER = '"${CODEX_HOME:-$HOME/.codex}/hooks/hook-dispatcher.sh"'
DIRECT_REVIEW = '"${CODEX_HOME:-$HOME/.codex}/hooks/tdd-review.py"'
PINNED_REVIEW = '"${CODEX_HOME:-$HOME/.codex}/hooks/run-python.sh" tdd-review.py'
LEGACY = "$HOME/.codex/hooks/hook-dispatcher.sh"
NARROW_MATCHER = "Bash|Read|Edit|Write|apply_patch"


def hook_program(command: str) -> str:
    # 同じ起動スクリプトを使う別のフックは独立して扱う。
    if command.startswith(PINNED_REVIEW + " "):
        return DIRECT_REVIEW
    return command.split(" ", 1)[0]


def previous_versions(event: str, hook: dict, matcher: str | None) -> list[tuple[dict, str | None]]:
    """配布した組み合わせだけを認める。個別に似た値を組み合わせない。"""
    if hook["command"].startswith(PINNED_REVIEW + " "):
        previous = hook["command"].replace(PINNED_REVIEW, DIRECT_REVIEW, 1)
        return [({**hook, "command": previous}, matcher)]
    if hook_program(hook["command"]) != DISPATCHER:
        return []
    command = hook["command"].removesuffix(" || exit 2")
    original = {**hook, "command": command}
    versions = []
    if event == "PreToolUse":
        versions = [(original, matcher), ({**original, "timeout": 3600}, matcher)]
        matcher = NARROW_MATCHER
    if event in {"PreToolUse", "Stop"}:
        original = {**original, "timeout": 30}
        versions.append((original, matcher))
    versions.append(({**original, "command": command.replace(DISPATCHER, LEGACY)}, matcher))
    return versions


def replace_value(text: str, settings: dict, table: dict, key: str, value: str | int) -> str:
    # コメントや複数行文字列の中にも同じ代入があり得る。変更後の文書全体と照合する。
    old = table[key]
    table[key] = value
    literal = re.escape(json.dumps(old))
    if isinstance(old, str):
        literal += "|" + re.escape("'" + old + "'")
    pattern = rf"""^[ \t]*(?:{key}|"{key}"|'{key}')[ \t]*=[ \t]*({literal})(?=[ \t\r]*(?:#|$))"""
    for match in re.finditer(pattern, text, re.MULTILINE):
        replacement = f"'{value}'" if match[1].startswith("'") else json.dumps(value)
        proposed = text[:match.start(1)] + replacement + text[match.end(1):]
        try:
            if tomllib.loads(proposed) == settings:
                return proposed
        except tomllib.TOMLDecodeError:
            continue
    raise ValueError("対象の位置を特定できません。")


def plan_entry(event: str, entries: list[tuple[dict, dict]], desired: dict, target: dict) -> tuple[str, str, list]:
    """同じイベントの登録を照合し、更新できるフィールドだけを列挙する。"""
    program = hook_program(target["command"])
    dispatcher = program == DISPATCHER
    name = Path(program.strip('"')).name
    label = event if dispatcher else f"{event} ({name})"
    programs = {program, LEGACY} if dispatcher else {program}
    matches = [(g, h) for g, h in entries if hook_program(h.get("command", "")) in programs]
    if not matches:
        return ("personal" if dispatcher and entries else "missing"), label, []
    group, hook = matches[0]
    if len(matches) != 1 or group.keys() != desired.keys() or type(hook.get("timeout")) is not int:
        return "personal", label, []
    matcher = desired.get("matcher")
    pair = hook, group.get("matcher")
    if hook.get("async") is not target.get("async"):
        return "personal", label, []
    if pair == (target, matcher):
        return "current", label, []
    if pair not in previous_versions(event, target, matcher):
        return "personal", label, []
    changes = []
    if pair[1] != matcher:
        # 同じ matcher を参照する独自コマンドの発火条件は変更しない。
        if len(group["hooks"]) != 1:
            return "personal", label, []
        changes.append((group, "matcher", matcher))
    changes.extend((hook, key, target[key]) for key in ("command", "timeout") if hook[key] != target[key])
    return "update", label, changes


def update_hooks(text: str, settings: dict, template: dict) -> tuple[str, str]:
    if settings.get("features", {}).get("hooks", True) is not True:
        return text, "フックの無効設定または個別設定を維持します。/hooks で確認してください。"
    results = {"update": [], "missing": [], "personal": [], "current": []}
    for event, groups in template["hooks"].items():
        if event == "state":
            continue
        existing = settings.get("hooks", {}).get(event, [])
        entries = [(group, hook) for group in existing for hook in group["hooks"]]
        for desired in groups:
            for target in desired["hooks"]:
                status, label, changes = plan_entry(event, entries, desired, target)
                results[status].append(label)
                for table, key, value in changes:
                    text = replace_value(text, settings, table, key, value)

    notes = []
    if results["update"]:
        notes.append("update " + ", ".join(results["update"]))
    if results["missing"]:
        notes.append("未登録: " + ", ".join(results["missing"]))
    if results["personal"]:
        notes.append("個別設定または重複: " + ", ".join(results["personal"]))
    if results["missing"] or results["personal"]:
        notes.append("未登録や個別設定のフックは維持します。雛形と /hooks を確認してください。")
    return text, "\n".join(notes) or "更新不要です。"


def protected_metadata(path: Path, info: os.stat_result) -> bool:
    if not info.st_mode & stat.S_IWUSR or info.st_mode & 0o7000 or getattr(info, "st_flags", 0):
        return True
    if info.st_gid != path.parent.stat().st_gid and info.st_gid != os.getegid():
        return True
    if not os.access(path.parent, os.W_OK):
        return True
    if hasattr(os, "listxattr"):
        return bool(os.listxattr(path, follow_symlinks=False))
    if sys.platform == "darwin":
        # macOS の ls はアクセス権に続く 1 文字で ACL (+) と拡張属性 (@) を示す。
        import subprocess

        result = subprocess.run(["/bin/ls", "-ld", str(path)], capture_output=True)
        return result.returncode != 0 or result.stdout[10:11] != b" "
    return True


def read_config(path: Path) -> tuple[os.stat_result, bytes]:
    info = path.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or
            info.st_uid != os.geteuid() or path.parent.is_symlink()):
        raise ValueError("本人が所有する単独の通常ファイルを指定してください。")
    with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW)) as src:
        return info, src.read()


def replace_config(path: Path, backup: Path, info: os.stat_result, old: bytes, new: bytes) -> None:
    def check_current() -> None:
        current, content = read_config(path)
        if not os.path.samestat(current, info) or current.st_ctime_ns != info.st_ctime_ns or content != old:
            raise ValueError("設定が処理中に変更されました。再実行してください。")

    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as staged:
        temporary = Path(staged.name)
        try:
            staged.write(new)
            staged.close()
            if temporary.stat().st_gid != info.st_gid:
                os.chown(temporary, -1, info.st_gid)
            temporary.chmod(stat.S_IMODE(info.st_mode) & 0o777)
            check_current()
            with open(backup, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as copy:
                copy.write(old)
            check_current()
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)


def main(path: Path, template: Path, backup: Path, mode: str) -> None:
    info, original = read_config(path)
    text = original.decode("utf-8")
    settings = tomllib.loads(text)
    if mode == "check":
        return
    target = tomllib.loads(template.read_text(encoding="utf-8"))
    try:
        result, notice = update_hooks(text, settings, target)
    except (AttributeError, KeyError, TypeError, ValueError):
        print("フックの定義を特定できません。設定を維持します。雛形と /hooks を確認してください。")
        return
    if result == text:
        print(notice)
        return
    try:
        protected = protected_metadata(path, info)
    except OSError:
        protected = True
    if protected:
        print("権限または属性を保つため更新を見送りました。雛形と /hooks を確認してください。")
        return
    if mode == "apply":
        replace_config(path, backup, info, original, result.encode("utf-8"))
    print(notice)


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
    except (tomllib.TOMLDecodeError, UnicodeError):
        sys.exit("config.toml または雛形の形式が不正です。設定は変更していません。")
    except OSError:
        sys.exit("config.toml を安全に読み書きできません。配置先と権限を確認してください。")
    except ValueError as error:
        sys.exit(f"config.toml を更新できません。{error}")
