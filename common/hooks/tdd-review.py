#!/usr/bin/env -S python3 -I
"""Automatically review intent in the background, then review only the resulting changes."""
from __future__ import annotations

import difflib
import fcntl
import getopt
import hashlib
import json
import os
import re
import shlex
import shutil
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


def strip_container(words: list[str]) -> tuple[list[str], bool]:
    compose = True
    if words[:2] == ['docker', 'compose']:
        words = words[2:]
    elif words[:1] == ['docker-compose']:
        words = words[1:]
    elif words[:1] == ['docker']:
        compose = False
        words = words[1:]
    else:
        return words, False
    while words and words[0] in ('-f', '--file', '--project-name', '-p', '--profile', '--env-file'):
        words = words[2:]
    if not words or words[0] not in ('run', 'exec'):
        return [], False
    run = words[0] == 'run'
    words = words[1:]
    while words and words[0].startswith('-'):
        option = words.pop(0)
        if option in ('-e', '--env', '-w', '--workdir', '-u', '--user', '-v', '--volume', '--name'):
            words = words[1:]
        elif option not in ('--rm', '--build', '-T', '-i', '-t', '-it', '--no-deps', '--no-TTY'):
            return [], False
    if not words:
        return [], False
    return words[1:], compose and run and len(words) == 1 and words[0] in {
        'hooks-test', 'codex-hooks-test', 'bin-test', 'install-test', 'shell-test'}


def test_command(command: str) -> str:
    if not command or any(c in command for c in '\n;&|<>$' + chr(96)):
        return 'unknown'
    try:
        words, service = strip_container(shlex.split(command))
    except ValueError:
        return 'unknown'
    if service:
        return 'test'
    if words[:2] == ['uv', 'run']:
        words = words[2:]
    if not words:
        return 'unknown'
    binary = Path(words[0]).name
    args = words[1:]
    if binary == 'php':
        if args[:2] == ['artisan', 'test']:
            binary, args = 'phpunit', args[2:]
        elif args and Path(args[0]).name == 'phpunit':
            binary, args = 'phpunit', args[1:]
    if binary == 'phpunit' and ('' in args or '--filter=' in args):
        return 'empty'
    if any(a in ('--version', '--help', '-h', '--list-tests', '--list-tests-xml', '--list-groups', '--collect-only', '--co') for a in args):
        return 'unknown'
    if re.fullmatch(r'python[\d.]*', binary) and args[:1] == ['-m'] and len(args) >= 2:
        binary, args = args[1], args[2:]
    if binary in ('phpunit', 'pytest', 'unittest', 'vitest', 'jest', 'ctest', 'rspec'):
        return 'test'
    if binary in ('npm', 'pnpm', 'bun', 'yarn') and (args[:1] in (['test'], ['t']) or args[:2] == ['run', 'test']):
        return 'test'
    if binary in ('go', 'cargo', 'dotnet', 'gradlew', 'gradle', 'mvn', 'mvnw') and args[:1] == ['test']:
        return 'test'
    if args and re.fullmatch(r'(?:sh|bash|pwsh|python[\d.]*)', binary) and re.match(r'test[_-]\w+', Path(args[0]).name):
        return 'test'
    return 'unknown'


def test_passed(response: object) -> bool:
    if not isinstance(response, dict) or response.get('is_error') or response.get('interrupted'):
        return False
    if 'exit_code' in response:
        return response['exit_code'] == 0
    return response.get('is_error') is False or (response.get('interrupted') is False and 'stdout' in response)


def transcript_passed(rows: list) -> bool:
    results = {item.get('tool_use_id'): item for item in rows if item.get('type') == 'tool_result'}
    for item in reversed(rows):
        if item.get('type') == 'tool_use' and item.get('name') == 'Bash' and item.get('id'):
            if test_command(item.get('input', {}).get('command', '')) == 'test':
                return test_passed(results.get(item['id']))
    return False


def block(message: str) -> int:
    sys.stderr.write(message[:5000] + '\n')
    return 2


def run_review(runtime: str, **payload) -> dict:
    runner = Path.home() / '.local/bin/tdd-review-check'
    python = sys.executable if sys.version_info >= (3, 14) else shutil.which('python3.14')
    if not python or not runner.is_file():
        raise ValueError('Python 3.14+ と ~/.local/bin/tdd-review-check が必要です。')
    data = json.dumps(payload, ensure_ascii=False).encode()
    if SENSITIVE.search(data.decode()):
        raise ValueError('秘密情報の可能性があるため審査へ送信できません。')
    if len(data) > LIMIT:
        raise ValueError('審査入力が 256 KiB を超えました。対象を分割してください。')
    final_review = 'diff' in payload
    stage = '最終審査' if final_review else '設計審査'
    try:
        result = subprocess.run([python, '-I', str(runner), 'auto', '--runtime', runtime],
                                input=data, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                timeout=420 if final_review else 3400)
    except subprocess.TimeoutExpired as error:
        raise ValueError(f'{stage}がタイムアウトしました ({error.timeout} 秒)。') from error
    # Keep the exact marker check. Malformed output is a runner failure.
    if (runtime == 'claude' and not final_review and result.returncode == 2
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


def claude_shell_paths(command: str, cwd: Path, root: Path) -> list:
    """Recognize literal patch exports at the start of a recovery command, never evaluate shell input."""
    if '--binary' not in command or '\n' in command:
        return shell_paths(command)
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
    return paths + shell_paths(command[offset:])


def shell_paths(command: str) -> list:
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


def edit_paths(tool: str, args: dict, cwd: Path, root: Path, runtime: str) -> list:
    if tool == 'Bash':
        command = args.get('command', '').strip()
        paths = claude_shell_paths(command, cwd, root) if runtime == 'claude' else shell_paths(command)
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


def worktree_diff(state: dict, files: dict) -> tuple[str, dict]:
    parts, changes = [], {}
    for name, original in state.get('originals', {}).items():
        current = files[name]
        if original == current:
            continue
        changes[path_id(name)] = [blob_id(original), blob_id(current)]
        before = '/dev/null' if original is None else 'a/' + name
        after = '/dev/null' if current is None else 'b/' + name
        if not original and not current:
            # unified_diff emits no headers for the creation or deletion of an empty file.
            parts.append(f'--- {before}\n+++ {after}\n')
        else:
            parts.extend(difflib.unified_diff((original or '').splitlines(True), (current or '').splitlines(True),
                                              fromfile=before, tofile=after))
    diff = ''.join(line if line.endswith('\n') else line + '\n\\ No newline at end of file\n' for line in parts)
    return diff, changes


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


def verify_pr(root: Path, cmd: str, reviewed: dict) -> int:
    if not reviewed:
        return block('このセッションに審査済みの差分がありません。')
    base, head = pr_refs(root, cmd)
    git = ('git', '--no-replace-objects')
    if command_output(root, *git, 'rev-parse', '--is-shallow-repository') != 'false':
        return block('浅いクローンでは PR の分岐点を確認できません。')
    start = command_output(root, *git, 'merge-base', '--all', base, head)
    if not re.fullmatch('[0-9a-f]{40}', start):
        return block('PR の分岐点を一意に特定できません。')
    raw = command_output(root, *git, 'diff-tree', '-r', '-z', '--raw', '--no-abbrev', '--no-renames',
                         '--ignore-submodules=none', start, head, '--').split('\0')
    changes = {}
    for i in range(0, len(raw) - 1, 2):
        old_mode, new_mode, old, new, _ = raw[i][1:].split()
        if (old_mode, new_mode) not in {('100644', '100644'), ('100755', '100755'),
                                       ('000000', '100644'), ('100644', '000000')}:
            return block('PR に審査対象外のファイル形式または権限変更があります。')
        changes[path_id(raw[i + 1])] = [old, new]
    if changes != reviewed:
        return block('PR の差分が独立審査の対象と一致しません。base、head、コミット内容を確認してください。')
    return 0


def final(state: dict, runtime: str, diff: str, changes: dict, *, creating_pr: bool) -> str | None:
    """Return None for no change, an empty string for a clean review, or a blocking reason."""
    if not diff:
        return None
    if 'tests' not in state:
        return state.get('blocked') or '独立審査未完了。依頼の変更後に設計を再審査していません。'
    if state.get('failed') == changes and (not creating_pr or state.get('failed_at_pr')):
        return state.get('failure_reason') or '独立審査未完了。新しい依頼または編集後に再審査してください。'
    if state.get('checked') == changes:
        return state['findings']
    try:
        result = run_review(runtime, requirements=state['requirements'], tests=state['tests'], diff=diff)
        state['findings'] = '\n'.join(result['findings'])
    except REVIEW_ERRORS as error:
        message = f'独立審査未完了。{error}'
        state.update(failed=changes, failure_reason=message, failed_at_pr=creating_pr)
        return message
    state.pop('failed', None)
    state['checked'] = changes
    return state['findings']


def reviewed_changes(state: dict, findings: str | None) -> dict:
    # Compose only contiguous transitions. Do not count a repeated publication check as a new edit.
    if findings or 'blocked' in state:
        return {}
    reviewed = state.get('reviewed', {})
    if not isinstance(reviewed, dict):
        return {}
    if findings is None:
        return {} if 'tests' in state else reviewed
    reviewed = reviewed.copy()
    for path, (old, new) in state['checked'].items():
        first, previous = reviewed.get(path, (old, old))
        if previous != old:
            return {}
        if first == new:
            reviewed.pop(path, None)
        else:
            reviewed[path] = [first, new]
    return reviewed


def stop(state: dict, findings: str | None) -> int:
    issues = []
    if findings:
        issues.append('独立レビュー\n' + findings)
    if findings is not None and (not state.get('tested') or not state.get('diff')):
        issues.append('最終編集後のテストまたは差分確認を記録できませんでした。')
    if issues:
        print(json.dumps({'systemMessage': '\n'.join(issues)[:5000]}, ensure_ascii=False))
        if findings:
            return 0
    reviewed = reviewed_changes(state, findings)
    state.clear()
    if reviewed:
        state['reviewed'] = reviewed
    return 0


def record_event(event: dict, state: dict, cmd: str, paths: list, root: Path) -> int:
    if paths:
        if not state.get('requirements'):
            return block(state.get('blocked') or '依頼を確認できません。編集前にこの作業ツリーで依頼を送信してください。')
        before_edit(state, root, paths)
    elif event['hook_event_name'] == 'PostToolUse':
        response = event.get('tool_response') or {}
        ok = (not (response.get('is_error') or response.get('exit_code') or response.get('interrupted'))
              if isinstance(response, dict) else not re.search(r'exited with code [1-9]', str(response)))
        if test_command(cmd) == 'test':
            state['tested'] = test_passed(event.get('tool_response'))
        if re.match(r'git diff\b', cmd):
            state['diff'] = ok
    elif event['hook_event_name'] == 'SessionEnd':
        state.clear()
    elif event['hook_event_name'] == 'UserPromptSubmit':
        prompt = '\n'.join(filter(None, (state.get('requirements'), event.get('prompt'))))
        reviewed = state.get('reviewed')
        originals = state.get('originals')
        state.clear()
        if SENSITIVE.search(prompt) or len(prompt.encode()) > LIMIT:
            state['blocked'] = '機密情報の可能性があるか、依頼が長すぎます。内容を見直してください。'
        else:
            state['requirements'] = prompt
            if reviewed:
                state['reviewed'] = reviewed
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
    if 'tests' in state or not state.get('originals'):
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
        elif event == 'Stop' and summary is None:
            print(json.dumps({'systemMessage': current['pending']}, ensure_ascii=False))
        return current


def review_diff(path: Path, worker, state: dict, runtime: str, root: Path, cmd: str) -> int:
    creating_pr = bool(PR_CREATE.search(cmd))
    files = read_worktree(state, root)
    diff, changes = worktree_diff(state, files)
    findings = final(state, runtime, diff, changes, creating_pr=creating_pr)
    status = 0
    if creating_pr and not findings:
        try:
            status = verify_pr(root, cmd, reviewed_changes(state, findings))
        except REVIEW_ERRORS as error:
            status = block(f'PR の差分を確認できません。{error}')

    with current_request(path, worker) as current:
        if current.get('edit') != state.get('edit') or read_worktree(current, root) != files:
            raise ValueError('審査中に差分が変わりました。再審査が必要です。')
        for key in ('checked', 'findings', 'failed', 'failure_reason', 'failed_at_pr'):
            if key in state:
                current[key] = state[key]
            else:
                current.pop(key, None)
        if not cmd:
            return stop(current, findings)
    return block(findings) if findings else status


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
        state = review_design(path, worker, state, runtime, event, bool(publishing and PR_CREATE.search(cmd)))
        if event == 'PostToolUse':
            return 0
        if state.get('pending'):
            return block(state['pending']) if publishing else 0
        return review_diff(path, worker, state, runtime, root, cmd if publishing else '')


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
    root = next((p for p in (cwd, *cwd.parents) if (p / '.git').exists()), cwd)
    key = hashlib.sha256(json.dumps([runtime, session, str(root)]).encode()).hexdigest()
    directory = Path.home() / '.cache/dotfiles/tdd-review'
    path = directory / key
    name = event['hook_event_name']
    tool = event.get('tool_name')
    args = event.get('tool_input') or {}
    cmd = args.get('command', '').strip() if tool == 'Bash' else ''
    if name == 'PreToolUse' and test_command(cmd) == 'empty':
        return block('テスト対象が空です。対象ファイルを指定するか、全件実行なら空の引数を外してください。')
    paths = edit_paths(tool, args, cwd, root, runtime) if name == 'PreToolUse' else []
    publishing = name == 'PreToolUse' and (PR_CREATE.search(cmd) or GIT_PUBLISH.search(cmd))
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
        if sys.argv[1:] == ['check-transcript']:
            sys.exit(0 if transcript_passed(json.load(sys.stdin)) else 1)
        sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'codex', design_only=sys.argv[2:] == ['design']))
    except REVIEW_ERRORS as error:  # A failed hook must return a blocking exit status.
        sys.exit(block(f'独立審査未完了。{error}'))
