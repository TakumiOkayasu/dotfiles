#!/usr/bin/env -S python3 -I
"""Automatically review intent in the background, then review only the resulting changes."""
from __future__ import annotations

import fcntl
import getopt
import hashlib
import json
import os
import re
import shlex
import signal
import subprocess
import sys
from contextlib import contextmanager
from pathlib import Path

LIMIT = 256 * 1024
REVIEW_ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired)
SENSITIVE = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_\w{22,}|gh[pousr]_\w{30,}|'
                       r'\b(?:sk-|sk-ant-)[\w-]{20,}|Authorization:\s*Bearer\s+[^\s]{12,}', re.I)
EDIT_TOOLS = {'Edit', 'MultiEdit', 'Write', 'apply_patch', 'ApplyPatch', 'NotebookEdit'}
GIT_PUBLISH = re.compile(r'(?:^|[;&|\n]\s*)git\s+(?:commit|push)\b')
PR_CREATE = re.compile(r'(?:^|[;&|\n]\s*)gh\s+pr\s+create\b')
PRIVATE = re.compile(r'(^|/)(?:\.git/|\.env(?:\.|$)|\.ssh/)|secret|credential|\.pem$|\.key$', re.I)
PENDING = '要件に未確定の点があります。'


def is_test_command(command: str) -> bool:
    """Recognize a single direct invocation, without evaluating shell input."""
    if not command or re.search(r'[\n;&|<>$`]', command):
        return False
    try:
        words = shlex.split(command)
    except ValueError:
        return False
    if words[:2] == ['uv', 'run']:
        words = words[2:]
    if not words or '' in words:
        return False
    binary, args = Path(words[0]).name, words[1:]
    info = {'-h', '--help', '--version', '--collect-only', '--co', '--list-tests', '--listTests',
            '--dry-run', '--no-run', '--list', '--dryrun'}
    if any(arg.partition('=')[0] in info for arg in args):
        return False
    if binary in {'pytest', 'unittest', 'jest', 'vitest', 'ctest', 'rspec', 'phpunit'}:
        return True
    if binary == 'test':
        return '/' in words[0] and not Path(words[0]).is_absolute()
    if binary in {'npm', 'pnpm', 'bun', 'yarn'}:
        return args[:1] in (['test'], ['t']) or args[:2] == ['run', 'test']
    if binary == 'make':
        return args == ['test']
    if binary in {'go', 'cargo', 'dotnet', 'gradlew', 'gradle', 'mvn', 'mvnw'}:
        return args[:1] == ['test']
    if re.fullmatch(r'python[\d.]*', binary) and args[:1] == ['-m']:
        return args[1:2] in (['pytest'], ['unittest'])
    if args and re.fullmatch(r'sh|bash|pwsh|python[\d.]*', binary):
        return bool(re.match(r'test[_-]\w+', Path(args[0]).name))
    return False


def test_passed(response: object, *, bash_post: bool = False) -> bool:
    if not isinstance(response, dict) or response.get('backgroundTaskId'):
        return False
    if response.get('interrupted', False) is not False or response.get('is_error', False) is not False:
        return False
    if 'exit_code' in response:
        code = response['exit_code']
        return type(code) is int and code == 0
    if 'is_error' in response:
        return response['is_error'] is False
    # Claude emits PostToolUse on success and PostToolUseFailure on failure.
    return (bash_post and response.get('interrupted') is False
            and isinstance(response.get('stdout'), str) and isinstance(response.get('stderr'), str)
            and isinstance(response.get('isImage'), bool))


def transcript_passed(rows: list[dict]) -> bool:
    latest = None
    passed = False
    for item in rows:
        if item['type'] == 'tool_use' and item.get('name') == 'Bash':
            if is_test_command(item['input'].get('command', '')):
                latest = None if item['input'].get('run_in_background') else item.get('id')
                passed = False
        elif item['type'] == 'tool_result' and latest and item.get('tool_use_id') == latest:
            passed = test_passed(item)
            latest = None
    return passed


def block(message: str) -> int:
    sys.stderr.write(message[:5000] + '\n')
    return 2


def run_review(runtime: str, **payload) -> dict:
    runner = Path.home() / '.local/bin/tdd-review-check'
    if not runner.is_file():
        raise ValueError('~/.local/bin/tdd-review-check が必要です。')
    data = json.dumps(payload, ensure_ascii=False).encode()
    if SENSITIVE.search(data.decode()):
        raise ValueError('秘密情報の可能性があるため審査へ送信できません。')
    if len(data) > LIMIT:
        raise ValueError('審査入力が 256 KiB を超えました。対象を分割してください。')
    final_review = 'diff' in payload
    stage = '最終審査' if final_review else '設計審査'
    try:
        result = subprocess.run([sys.executable, '-I', str(runner), 'auto', '--runtime', runtime],
                                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=420 if final_review else 3400)
    except subprocess.TimeoutExpired as error:
        raise ValueError(f'{stage}がタイムアウトしました ({error.timeout} 秒)。') from error
    # Keep the exact marker check. Malformed output is a runner failure.
    if (not final_review and result.returncode == 2
            and result.stdout.strip() == b'{"status":"needs_clarification"}'):
        raise ValueError(PENDING)
    try:
        report = json.loads(result.stdout)
    except ValueError:
        report = None
    if result.returncode:
        reason = failure_reason(result.returncode, report)
        raise ValueError(f'{stage} ({runtime}) で失敗しました。{reason}')
    if not valid_report(report, final_review):
        raise ValueError(f'{stage}で tdd-review-check の応答形式が不正です。')
    return report


def valid_report(report: object, final_review: bool) -> bool:
    if not isinstance(report, dict) or 'status' in report:
        return False
    if not final_review:
        return all(isinstance(report.get(key), list) for key in ('tests', 'challenges'))
    # Only [] means no findings. Joining a malformed string could also produce an empty message.
    findings = report.get('findings')
    return isinstance(findings, list) and all(isinstance(item, str) and item.strip() for item in findings)


def failure_reason(exit_code: int, report: object) -> str:
    """Only show a single bounded diagnostic from the runner."""
    if exit_code == 2 and isinstance(report, dict) and report.get('status') == 'blocked':
        reason = report.get('reason')
        if (isinstance(reason, str) and 0 < len(reason) <= 300
                and reason.isprintable() and not SENSITIVE.search(reason)):
            return reason
    return f'tdd-review-check (exit {exit_code}) から詳細を取得できません。'


def patch_paths(patch: str) -> list:
    return re.findall(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$', patch, re.M)


def shell_paths(command: str, cwd: Path, root: Path) -> list:
    """Recognize literal patch exports at the start of a recovery command, never evaluate shell input."""
    if '--binary' not in command or '\n' in command:
        return explicit_shell_paths(command)
    notes = r'\.claude/notes/[\w-]+'
    start = re.match(r'([A-Za-z_]\w*)=(' + notes + r')\s*&&\s*(?:mkdir\s+-p\s+\$\1\s*&&\s*)?', command)
    destination = r'\$' + start[1] if start else notes
    export = re.compile(r'git\s+diff\s+(?:--cached\s+)?--binary(?:\s+HEAD)?\s*>\s*(' + destination
                        + r')/([\w.-]+\.patch)\s*(?:&&\s*|$)')
    offset = start.end() if start else 0
    paths = []
    while match := export.match(command, offset):
        path = cwd / (start[2] if start else match[1]) / match[2]
        name = safe_path(path, root)
        if path.exists() or command_output(root, 'git', 'ls-files', '--', name):
            paths.append(str(path))
        offset = match.end()
    return paths + explicit_shell_paths(command[offset:])


def explicit_shell_paths(command: str) -> list:
    """Track explicit shell destinations. Never evaluate shell text or expand variable names."""
    if '*** Begin Patch' in command:
        return patch_paths(command)
    if not re.search(r'(?:^|[;&|]\s*)(?:tee|sed\s+-\w*i|apply_patch)\b|(?<![>&])>>?\s*[^&>]', command):
        return []
    paths = []
    lexer = shlex.shlex(command, posix=True, punctuation_chars=';&|>')
    lexer.whitespace_split = True
    words = []
    for word in [*lexer, ';']:
        if word in (';', '&&', '||', '|', '&'):
            if words[:1] == ['tee']:
                paths.extend(w for w in words[1:] if not w.startswith('-'))
            if words[:1] == ['sed'] and any(w.startswith('-') and 'i' in w for w in words[1:]):
                paths.append(words[-1])
            words.clear()
        else:
            if words[-1:] in (['>'], ['>>']) and word != '/dev/null':
                paths.append(word)
            words.append(word)
    return paths


def edit_paths(tool: str, args: dict, cwd: Path, root: Path) -> list:
    if tool == 'Bash':
        command = args.get('command', '').strip()
        paths = shell_paths(command, cwd, root)
    elif tool in {'apply_patch', 'ApplyPatch'}:
        paths = patch_paths(args.get('command') or args.get('patch', ''))
    elif tool in EDIT_TOOLS:
        paths = [args.get('file_path') or args.get('notebook_path')]
    else:
        return []
    if tool in EDIT_TOOLS and (not paths or not all(paths)):
        raise ValueError('変更対象のパスを確認できません。')
    return [safe_path(cwd / path, root) for path in paths]


def safe_path(path: Path, root: Path) -> str:
    if path.absolute() != path.resolve() or not path.is_relative_to(root):
        raise ValueError('作業ツリー外またはリンク先は自動審査できません。')
    name = str(path.relative_to(root))
    if PRIVATE.search(name):
        raise ValueError('秘密情報を含む可能性があるファイルは自動審査できません。')
    return name


def read_text(root: Path, name: str) -> str | None:
    path = root / safe_path(root / name, root)
    if not path.exists():
        return None
    if not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError('審査対象は 256 KiB 以下の通常ファイルに限ります。')
    content = path.read_bytes().decode()
    if '\0' in content or SENSITIVE.search(content):
        raise ValueError('機密情報の可能性がある内容またはバイナリは自動審査できません。')
    return content


def design(runtime: str, requirements: str) -> tuple[list, str]:
    result = run_review(runtime, requirements=requirements)
    tests = result['tests']
    if not tests or not result['challenges']:
        raise ValueError('期待結果または反例がありません。')
    summary = '\n'.join(f"- {c['failure']} ({c['outcome']}: {c['reason']})" for c in result['challenges'])
    summary += '\n' + '\n'.join(f"- {t['when']} → {t['then']}" for t in tests)
    return tests, summary


def before_edit(state: dict, root: Path, paths: list) -> None:
    originals = state.setdefault('originals', {})
    for name in paths:
        if name not in originals:
            originals[name] = read_text(root, name)
    state.pop('checked', None)
    state.pop('missing_checks', None)
    state.update(tested=False, diff=False, edit=state.get('edit', 0) + 1)


def notify_design(state: dict, summary: str | None) -> None:
    if summary is None:
        message = state['pending'] + ' ローカル編集は続行できます。PR 作成時に再審査します。'
        context = '失敗理由を利用者に伝え、ローカル編集とテストを続けてください。PR 作成時に再審査します。手動実行やフック解除は不要です。'
    else:
        message = '独立審査の反例と期待結果を受け取りました。'
        context = '以下は独立審査の参考資料です。反例と期待結果を要件と照合してください。\n' + summary
    print(json.dumps({'systemMessage': message, 'hookSpecificOutput': {
        'hookEventName': 'PostToolUse', 'additionalContext': context[:5000]}}, ensure_ascii=False))


def blob_id(content: str | None) -> str:
    """Match GitHub's Git blob IDs without writing objects or applying clean filters."""
    if content is None:
        return '0' * 40
    data = content.encode()
    return hashlib.sha1(f'blob {len(data)}\0'.encode() + data).hexdigest()


def path_id(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()


def read_worktree(state: dict, root: Path) -> dict:
    return {name: read_text(root, name) for name in state.get('originals', {})}


def transitions(state: dict, files: dict) -> dict:
    changes = state.get('tracked', {}).copy()
    for name, current in files.items():
        key = path_id(name)
        old = blob_id(state['originals'][name])
        first, previous = changes.get(key, (old, old))
        if previous != old:
            raise ValueError('セッション外の変更があります。編集履歴が一致しません。')
        new = blob_id(current)
        if first == new:
            changes.pop(key, None)
        else:
            changes[key] = [first, new]
    return changes


def command_output(root: Path, *args: str) -> str:
    result = subprocess.run(args, cwd=root, capture_output=True, timeout=15,
                            env=dict(os.environ, GIT_NO_LAZY_FETCH='1'))
    if result.returncode:
        raise ValueError('PR の比較対象を取得できません。認証とローカルの履歴を確認してください。')
    return result.stdout.decode().rstrip('\n')


def pr_branches(cmd: str) -> tuple[str, str]:
    message = 'PR の作成先を確認できません。gh pr create を単独で実行してください。'
    lexer = shlex.shlex(cmd, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    lexer.commenters = ''  # A '#' inside a shell word does not start a comment.
    words = list(lexer)
    if words[:3] != ['gh', 'pr', 'create'] or re.search(r'[$`\n]', cmd):
        raise ValueError(message)
    try:
        options, rest = getopt.getopt(words[3:], 'B:H:t:b:F:dfel:a:r:p:m:T:', [
            'base=', 'head=', 'title=', 'body=', 'body-file=', 'draft', 'fill', 'fill-first', 'fill-verbose',
            'editor', 'label=', 'assignee=', 'reviewer=', 'project=', 'milestone=', 'template=', 'no-maintainer-edit'])
    except getopt.GetoptError:
        raise ValueError(message)
    bases = [v for k, v in options if k in ('-B', '--base')]
    heads = [v for k, v in options if k in ('-H', '--head')]
    if rest or len(bases) > 1 or len(heads) > 1 or not all(
            re.fullmatch(r'[\w./-]+', ref) for ref in bases + heads):
        raise ValueError(message)
    return (bases[0] if bases else ''), (heads[0] if heads else '')


def implicit_head(root: Path) -> tuple[str, str]:
    branch = command_output(root, 'git', 'branch', '--show-current')
    remotes = command_output(root, 'git', 'remote').splitlines()
    if not branch or len(remotes) != 1 or os.environ.get('GH_REPO'):
        raise ValueError('作成元を特定できません。push 済みのブランチを --head で指定してください。')
    tracking = f'refs/remotes/{remotes[0]}/{branch}'
    upstream = command_output(root, 'git', 'for-each-ref', '--format=%(upstream)', 'refs/heads/' + branch)
    local = command_output(root, 'git', 'rev-parse', 'HEAD')
    if upstream not in ('', tracking) or command_output(root, 'git', 'rev-parse', '--verify', tracking) != local:
        raise ValueError('追跡先と HEAD を確認できません。push の状態を確認してください。')
    return branch, local


def pr_refs(root: Path, cmd: str) -> tuple[str, str]:
    base, head = pr_branches(cmd)
    local = None
    if not head:
        head, local = implicit_head(root)
    if not base:
        base = command_output(root, 'git', 'config', '--default', '', '--get', f'branch.{head}.gh-merge-base')

    # Only include a named base in the query when gh would use one.
    base_param = ', $base:String!' if base else ''
    base_ref = 'ref(qualifiedName:$base)' if base else 'defaultBranchRef'
    query = (f'query($owner:String!, $name:String!, $head:String!{base_param}) {{'
             ' repository(owner:$owner, name:$name) {'
             f' base:{base_ref}{{target{{oid}}}}'
             ' head:ref(qualifiedName:$head){target{oid}} } }')
    variables = ['-F', 'owner={owner}', '-F', 'name={repo}', '-f', 'head=refs/heads/' + head]
    if base:
        variables.extend(['-f', 'base=refs/heads/' + base])
    response = command_output(root, 'gh', 'api', 'graphql', '-f', 'query=' + query, *variables)
    repo = json.loads(response)['data']['repository']
    base_oid = repo['base']['target']['oid']
    head_oid = repo['head']['target']['oid']
    if not all(re.fullmatch('[0-9a-f]{40}', oid) for oid in (base_oid, head_oid)):
        raise ValueError('PR のコミットを特定できません。')
    if local and head_oid != local:
        raise ValueError('GitHub のブランチと HEAD が一致しません。')
    return base_oid, head_oid


def pr_range(root: Path, cmd: str, reviewed: dict) -> tuple[str, str, str]:
    if not reviewed:
        raise ValueError('このセッションに審査済みの差分がありません。')
    base, head = pr_refs(root, cmd)
    git = ('git', '--no-replace-objects')
    if command_output(root, *git, 'rev-parse', '--is-shallow-repository') != 'false':
        raise ValueError('浅いクローンでは PR の分岐点を確認できません。')
    start = command_output(root, *git, 'merge-base', '--all', base, head)
    if not re.fullmatch('[0-9a-f]{40}', start):
        raise ValueError('PR の分岐点を一意に特定できません。')
    raw = command_output(root, *git, 'diff-tree', '-r', '-z', '--raw', '--no-abbrev', '--no-renames',
                         '--ignore-submodules=none', start, head, '--').split('\0')
    changes = {}
    for i in range(0, len(raw) - 1, 2):
        old_mode, new_mode, old, new, _ = raw[i][1:].split()
        if (old_mode, new_mode) not in {('100644', '100644'), ('100755', '100755'),
                                       ('000000', '100644'), ('100644', '000000')}:
            raise ValueError('PR に審査対象外のファイル形式または権限変更があります。')
        changes[path_id(raw[i + 1])] = [old, new]
    if changes != reviewed:
        raise ValueError('PR の差分が独立審査の対象と一致しません。base、head、コミット内容を確認してください。')
    return base, start, head


def committed_diff(root: Path, start: str, head: str) -> str:
    # No external diff drivers, text conversion or path filtering. Include empty files.
    diff = command_output(root, 'git', '--no-replace-objects', '-c', 'core.quotePath=false',
                          'diff', '--no-ext-diff', '--no-textconv', '--no-renames', '--no-color',
                          '--ignore-submodules=none', '--text', '--src-prefix=a/', '--dst-prefix=b/',
                          start, head, '--')
    if not diff or '\0' in diff:
        raise ValueError('PR の差分をテキストとして取得できません。')
    return diff + '\n'


def clear_checkpoint(state: dict) -> None:
    # Stop の応答検査とは順不同。成功の有無だけを次の依頼か SessionEnd まで残す。
    tested = state.get('tested') is True
    state.clear()
    if tested:
        state['tested'] = True


def checkpoint(state: dict, files: dict) -> None:
    if state.pop('missing_checks', False):
        warn_missing_checks()
    if not files:
        if not state.get('tracked'):
            clear_checkpoint(state)
        return
    changes = transitions(state, files)
    if changes == state.get('tracked', {}):
        if not changes and not state.get('pending'):
            clear_checkpoint(state)
        return
    state.pop('previously_reviewed', None)
    state['tracked'] = changes
    state.pop('originals')
    if not state.get('tested') or not state.get('diff'):
        warn_missing_checks()


def warn_missing_checks() -> None:
    print(json.dumps({'systemMessage': '最終編集後のテストまたは差分確認を記録できませんでした。'},
                     ensure_ascii=False))


def record_event(event: dict, state: dict, cmd: str, paths: list, root: Path) -> int:
    if paths:
        if not state.get('requirements'):
            return block(state.get('blocked') or '依頼を確認できません。編集前にこの作業ツリーで依頼を送信してください。')
        before_edit(state, root, paths)
        state.pop('test_id', None)
    elif event['hook_event_name'] == 'PreToolUse' and is_test_command(cmd):
        state.update(tested=False, test_id=event.get('tool_use_id'))
    elif event['hook_event_name'] == 'PostToolUse':
        response = event.get('tool_response') or {}
        if is_test_command(cmd) and state.get('test_id') == event.get('tool_use_id'):
            background = (event.get('tool_input') or {}).get('run_in_background')
            state['tested'] = not background and test_passed(response, bash_post=True)
        if re.match(r'git diff\b', cmd):
            state['diff'] = (not (response.get('is_error') or response.get('exit_code') or response.get('interrupted'))
                             if isinstance(response, dict) else not re.search(r'exited with code [1-9]', str(response)))
    elif event['hook_event_name'] == 'SessionEnd':
        state.clear()
    elif event['hook_event_name'] == 'UserPromptSubmit':
        prompt = '\n'.join(filter(None, (state.get('requirements'), event.get('prompt'))))
        previously_reviewed = state.get('previously_reviewed')
        tracked = state.get('tracked')
        originals = state.get('originals')
        state.clear()
        if SENSITIVE.search(prompt) or len(prompt.encode()) > LIMIT:
            state['blocked'] = '機密情報の可能性があるか、依頼が長すぎます。内容を見直してください。'
        else:
            state['requirements'] = prompt
        if tracked:
            state['tracked'] = tracked
            if previously_reviewed:
                state['previously_reviewed'] = True
        if originals:
            state['originals'] = originals
    return 0


@contextmanager
def locked_state(path: Path):
    """Hold the session lock only while reading or committing local state."""
    with path.open('a+') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        previous = stream.read()
        state = json.loads(previous or '{}')
        # Older sessions used a boolean for unknowns and blocked for runner failures.
        if state.get('pending') is True:
            state['pending'] = '独立審査未完了。' + PENDING
        if state.get('blocked') and state.get('requirements'):
            state['pending'] = state.pop('blocked').splitlines()[0]
        yield state
        updated = json.dumps(state, ensure_ascii=False) if state else ''
        if updated != previous:
            stream.seek(0)
            stream.truncate()
            stream.write(updated)


def review_timeout(signum, frame) -> None:
    # Fail closed before the CLI's 4200 s timeout, including time waiting for another reviewer.
    raise TimeoutError('公開前の審査が制限時間を超えました。')


@contextmanager
def current_request(path: Path, worker):
    # A new prompt replaces the worker lock, even for two identical prompts.
    # Check its identity under the state lock before accepting any late result.
    with locked_state(path) as state:
        lock = path.with_suffix('.lock')
        if not lock.exists() or not os.path.samefile(lock, worker.fileno()):
            raise ValueError('審査中に依頼が変わりました。再審査が必要です。')
        yield state


def review_design(path: Path, worker, state: dict, runtime: str, event: str, creating_pr: bool) -> dict:
    if 'requirements' not in state or 'tests' in state or not (state.get('originals') or state.get('tracked')):
        return state
    if creating_pr:
        if state.get('design_retried'):
            return state
    elif not state.get('edit') or state.get('pending'):
        return state

    try:
        tests, summary = design(runtime, state['requirements'])
    except REVIEW_ERRORS as error:
        summary = None
        failure = f'独立審査未完了。{error}'
    with current_request(path, worker) as current:
        # Design depends only on the prompt. Preserve concurrent edits and test results.
        if summary is None:
            current['pending'] = failure
            if creating_pr:
                current['design_retried'] = True
        else:
            current.pop('pending', None)
            current['tests'] = tests
        if event == 'PostToolUse':
            notify_design(current, summary)
        return current


def review_pr(path: Path, worker, state: dict, runtime: str, root: Path, cmd: str) -> int:
    files = read_worktree(state, root)
    tracked = transitions(state, files)
    if files and state.get('previously_reviewed') and tracked == state.get('tracked'):
        return block('編集結果を確認できません。変更を確認してください。')
    base, start, head = pr_range(root, cmd, tracked)
    key = [base, head]
    if state.get('checked') == key:
        findings = state['findings']
    else:
        if not state.get('tests') or not state.get('requirements'):
            return block('PR の対象が変わりました。新しい依頼で再審査してください。')
        diff = committed_diff(root, start, head)
        try:
            result = run_review(runtime, requirements=state['requirements'], tests=state['tests'], diff=diff)
            findings = '\n'.join(result['findings'])
        except REVIEW_ERRORS as error:
            findings = f'独立審査未完了。{error}'
        if pr_refs(root, cmd) != (base, head):
            raise ValueError('審査中に PR の対象が変わりました。')
    with current_request(path, worker) as current:
        if current.get('edit') != state.get('edit') or read_worktree(current, root) != files:
            raise ValueError('審査中に差分が変わりました。再審査が必要です。')
        if not findings:
            missing_checks = current.get('missing_checks') or bool(files and not (current.get('tested') and current.get('diff')))
            current.clear()
            current.update(tracked=tracked, previously_reviewed=True, missing_checks=missing_checks)
        current.update(checked=key, findings=findings)
    return block(findings) if findings else 0


def review_job(path: Path, runtime: str, root: Path, event: str, cmd: str) -> int:
    """Serialize reviewers, never editors. An interrupted process releases its lock."""
    publishing = event == 'PreToolUse'
    if publishing:
        signal.signal(signal.SIGALRM, review_timeout)
        signal.alarm(4100)
    with path.with_suffix('.lock').open('a') as worker:
        try:
            flags = fcntl.LOCK_NB if event == 'PostToolUse' else 0
            fcntl.flock(worker, fcntl.LOCK_EX | flags)
        except BlockingIOError:
            if event == 'PostToolUse':
                return 0
            raise
        with current_request(path, worker) as state:
            if state.get('blocked'):
                return block(state['blocked']) if publishing else 0
        if event == 'Stop':
            with current_request(path, worker) as current:
                checkpoint(current, read_worktree(current, root))
            return 0
        state = review_design(path, worker, state, runtime, event, publishing)
        if event == 'PostToolUse':
            return 0
        if state.get('pending'):
            return block(state['pending'])
        return review_pr(path, worker, state, runtime, root, cmd)


def project_root(directory: str | Path) -> Path:
    cwd = Path(directory).resolve()
    return next((p for p in (cwd, *cwd.parents) if (p / '.git').exists()), cwd)


def session_path(runtime: str, session: str, root: Path) -> Path:
    key = hashlib.sha256(json.dumps([runtime, session, str(root)]).encode()).hexdigest()
    return Path.home() / '.cache/dotfiles/tdd-review' / key


def has_test_evidence(event: dict, runtime: str, tools: list[dict]) -> bool:
    if tools:
        return transcript_passed(tools)
    if not event.get('session_id') or not event.get('cwd'):
        return False
    path = session_path(runtime, event['session_id'], project_root(event['cwd']))
    if not path.is_file():
        return False
    with locked_state(path) as state:
        return state.get('tested') is True


def main(runtime: str, *, design_only: bool) -> int:
    event = json.load(sys.stdin)
    session = event.get('session_id')
    if not session or not event.get('cwd') or not event.get('hook_event_name'):
        if event.get('hook_event_name') == 'PreToolUse' and event.get('tool_name') == 'Bash' and PR_CREATE.search(
                (event.get('tool_input') or {}).get('command', '').strip()):
            return block('PR の審査記録を確認するにはセッションと作業ツリーが必要です。')
        return 0
    cwd = Path(event['cwd']).resolve()
    if cwd.name.startswith('tdd-review-worker-') and event['hook_event_name'] == 'UserPromptSubmit':
        return 0
    root = project_root(cwd)
    path = session_path(runtime, session, root)
    directory = path.parent
    name = event['hook_event_name']
    tool = event.get('tool_name')
    args = event.get('tool_input') or {}
    cmd = args.get('command', '').strip() if tool == 'Bash' else ''
    paths = edit_paths(tool, args, cwd, root) if name == 'PreToolUse' else []
    publishing = name == 'PreToolUse' and (PR_CREATE.search(cmd) or GIT_PUBLISH.search(cmd))
    if publishing and GIT_PUBLISH.search(cmd):
        return block('git commit と git push はユーザーが実行してください。')
    if paths and publishing:
        return block('編集とコミット・公開は別の操作に分けてください。')
    if name != 'UserPromptSubmit' and not path.exists():
        if publishing and PR_CREATE.search(cmd):
            return block('このセッションに審査済みの差分がありません。')
        return record_event(event, {}, cmd, paths, root)
    os.umask(0o077)
    directory.mkdir(parents=True, exist_ok=True)
    if publishing or name == 'Stop' or (name == 'PostToolUse' and design_only):
        try:
            return review_job(path, runtime, root, name, cmd)
        except REVIEW_ERRORS as error:
            if publishing:
                raise
            if name == 'Stop':
                print(json.dumps({'systemMessage': f'独立審査未完了。{error}'}, ensure_ascii=False))
            return 0
    with locked_state(path) as state:
        if name in ('SessionEnd', 'UserPromptSubmit'):
            path.with_suffix('.lock').unlink(missing_ok=True)
        return record_event(event, state, cmd, paths, root)


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'codex', design_only=sys.argv[2:] == ['design']))
    except REVIEW_ERRORS as error:  # A failed hook must return a blocking exit status.
        sys.exit(block(f'独立審査未完了。{error}'))
