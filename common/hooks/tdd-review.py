#!/usr/bin/env -S python3 -I
"""Automatically review intent before edits, then review only the resulting changes."""
from __future__ import annotations

import difflib
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

LIMIT = 256 * 1024
REVIEW_ERRORS = (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired)
SENSITIVE = re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----|github_pat_\w{22,}|gh[pousr]_\w{30,}|'
                       r'\b(?:sk-|sk-ant-)[\w-]{20,}|Authorization:\s*Bearer\s+[^\s]{12,}', re.I)
EDIT_TOOLS = {'Edit', 'MultiEdit', 'Write', 'apply_patch', 'ApplyPatch', 'NotebookEdit'}
PUBLISH = re.compile(r'(?:^|[;&|]\s*)(?:git\s+(?:commit|push)|gh\s+pr\s+create)\b')
TEST = re.compile(r'(?:^|[;&|]\s*)(?:uv run )?(?:python[\d.]* -m )?(?:pytest|unittest|vitest|jest|ctest|'
                  r'(?:npm|pnpm|bun|go|cargo|dotnet) (?:run )?test|(?:sh|bash|pwsh|python[\d.]*) [^\s;&|]*test[_-]\w+)\b')
PRIVATE = re.compile(r'(^|/)(?:\.git/|\.env(?:\.|$)|\.ssh/)|secret|credential|\.pem$|\.key$', re.I)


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
    result = subprocess.run([python, '-I', str(runner), 'auto', '--runtime', runtime],
                            input=data, capture_output=True, timeout=420 if 'diff' in payload else 3400)
    if result.returncode:
        raise ValueError('tdd-review-check が失敗しました。要件・CLI 設定・実行環境を確認してください。')
    return json.loads(result.stdout)


def patch_paths(patch: str) -> list:
    return re.findall(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$', patch, re.M)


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


def edit_paths(tool: str, args: dict, cwd: Path, root: Path) -> list:
    if tool == 'Bash':
        paths = shell_paths(args.get('command', ''))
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


def read_text(root: Path, name: str) -> str:
    path = root / safe_path(root / name, root)
    if not path.exists():
        return ''
    if not path.is_file() or path.stat().st_size > LIMIT:
        raise ValueError('審査対象は 256 KiB 以下の通常ファイルに限ります。')
    content = path.read_bytes().decode()
    if '\0' in content or SENSITIVE.search(content):
        raise ValueError('機密情報の可能性がある内容またはバイナリは自動審査できません。')
    return content


def design(state: dict, runtime: str) -> int:
    if state.get('blocked'):
        return block(state['blocked'])
    try:
        result = run_review(runtime, requirements=state['requirements'])
        tests = result['tests']
        if not tests or not result['challenges']:
            raise ValueError('期待結果または反例がありません。')
        summary = '\n'.join(f"- {c['failure']} ({c['outcome']}: {c['reason']})" for c in result['challenges'])
        summary += '\n' + '\n'.join(f"- {t['when']} → {t['then']}" for t in tests)
    except REVIEW_ERRORS as error:  # Keep failures sticky until a new request arrives.
        state['blocked'] = f'独立審査未完了。{error} 訂正後の依頼で再審査します。'
        return block(state['blocked'])
    state['tests'] = tests
    # The pending edit was written before the parent could see the counterexamples.
    return block('独立審査が完了しました。以下を照合し、必要な修正を反映して編集を再発行してください。\n' + summary)


def worktree_diff(state: dict, root: Path) -> str:
    parts = []
    for name, original in state.get('originals', {}).items():
        current = read_text(root, name)
        parts.extend(difflib.unified_diff(original.splitlines(True), current.splitlines(True),
                                          fromfile='a/' + name, tofile='b/' + name))
    return ''.join(line if line.endswith('\n') else line + '\n\\ No newline at end of file\n' for line in parts)


def final(state: dict, runtime: str, root: Path) -> str | None:
    """Return None for no change, an empty string for a clean review, or a blocking reason."""
    diff = worktree_diff(state, root)
    if not diff:
        return None
    if 'tests' not in state:
        return state.get('blocked') or '独立審査未完了。依頼の変更後に設計を再審査していません。'
    fingerprint = hashlib.sha256(diff.encode()).hexdigest()
    if state.get('failed') == fingerprint:
        return '独立審査未完了。審査環境を確認し、新しい依頼または編集後に再審査してください。'
    if state.get('checked') == fingerprint:
        return state['findings']
    try:
        result = run_review(runtime, requirements=state['requirements'], tests=state['tests'], diff=diff)
        state['findings'] = '\n'.join(result['findings'])
    except REVIEW_ERRORS as error:
        if runtime == 'claude':
            state['failed'] = fingerprint
        return f'独立審査未完了。{error}'
    state['checked'] = fingerprint
    return state['findings']


def stop(event: dict, state: dict, runtime: str, root: Path) -> int:
    issues = []
    try:
        findings = final(state, runtime, root)
    except REVIEW_ERRORS as error:
        findings = f'独立審査未完了。{error}'
    if findings:
        issues.append('独立レビュー\n' + findings)
    if findings is not None and (not state.get('tested') or not state.get('diff')):
        issues.append('最終編集後のテストまたは差分確認を記録できませんでした。')
    if runtime == 'claude' and issues:
        print(json.dumps({'systemMessage': '\n'.join(issues)[:5000]}, ensure_ascii=False))
        if findings:
            return 0
    elif issues and not event.get('stop_hook_active'):
        return block('\n'.join(issues))
    state.clear()
    return 0


def check_tool(event: dict, state: dict, runtime: str, root: Path, cwd: Path) -> int:
    tool = event.get('tool_name')
    args = event.get('tool_input') or {}
    cmd = args.get('command', '').strip() if tool == 'Bash' else ''
    if event['hook_event_name'] == 'PreToolUse':
        paths = edit_paths(tool, args, cwd, root)
        publishing = PUBLISH.search(cmd)
        if paths and publishing:
            return block('編集とコミット・公開は別の操作に分けてください。')
        if 'tests' not in state and (paths or (publishing and state.get('originals'))):
            return design(state, runtime)
        if paths:
            state.pop('failed', None)
            state.update(tested=False, diff=False)
        for name in paths:
            originals = state.setdefault('originals', {})
            if name not in originals:
                originals[name] = read_text(root, name)
        if publishing:
            findings = final(state, runtime, root)
            if findings:
                return block(findings)
        return 0
    if event['hook_event_name'] == 'PostToolUse':
        response = event.get('tool_response') or {}
        ok = (not (response.get('is_error') or response.get('exit_code') or response.get('interrupted'))
              if isinstance(response, dict) else not re.search(r'exited with code [1-9]', str(response)))
        if TEST.search(cmd):
            state['tested'] = ok
        if re.match(r'git diff\b', cmd):
            state['diff'] = ok
    return 0


def handle(event: dict, state: dict, runtime: str, root: Path, cwd: Path) -> int:
    if event['hook_event_name'] == 'SessionEnd':
        state.clear()
        return 0
    if event['hook_event_name'] == 'UserPromptSubmit':
        prompt = '\n'.join(filter(None, (state.get('requirements'), event.get('prompt'))))
        originals = state.get('originals')
        state.clear()
        if SENSITIVE.search(prompt) or len(prompt.encode()) > LIMIT:
            state['blocked'] = '機密情報の可能性があるか、依頼が長すぎます。内容を見直してください。'
        else:
            state['requirements'] = prompt
        if originals:
            state['originals'] = originals
        return 0
    if not state:
        if event['hook_event_name'] == 'PreToolUse' and edit_paths(
                event.get('tool_name'), event.get('tool_input') or {}, cwd, root):
            return block('依頼を確認できません。編集前にこの作業ツリーで依頼を送信してください。')
        return 0
    if runtime == 'codex' and 'originals' in state and 'tests' not in state and not state.get('blocked'):
        if event['hook_event_name'] in ('PreToolUse', 'Stop'):
            return design(state, runtime)
    if event['hook_event_name'] == 'Stop':
        return stop(event, state, runtime, root)
    return check_tool(event, state, runtime, root, cwd)


def main(runtime: str) -> int:
    event = json.load(sys.stdin)
    session = event.get('session_id')
    if not session or not event.get('cwd') or not event.get('hook_event_name'):
        return 0
    cwd = Path(event['cwd']).resolve()
    if cwd.name.startswith('tdd-review-worker-') and event['hook_event_name'] == 'UserPromptSubmit':
        return 0
    root = next((p for p in (cwd, *cwd.parents) if (p / '.git').exists()), cwd)
    key = hashlib.sha256(json.dumps([runtime, session, str(root)]).encode()).hexdigest()
    directory = Path.home() / '.cache/dotfiles/tdd-review'
    path = directory / key
    if event['hook_event_name'] != 'UserPromptSubmit' and not path.exists():
        return handle(event, {}, runtime, root, cwd)
    os.umask(0o077)
    directory.mkdir(parents=True, exist_ok=True)
    with path.open('a+') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        previous = stream.read()
        state = json.loads(previous or '{}')
        status = handle(event, state, runtime, root, cwd)
        updated = json.dumps(state, ensure_ascii=False) if state else ''
        if updated != previous:
            stream.seek(0)
            stream.truncate()
            stream.write(updated)
    return status


if __name__ == '__main__':
    try:
        sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'codex'))
    except REVIEW_ERRORS as error:  # A failed hook must return a blocking exit status.
        sys.exit(block(f'独立審査未完了。{error}'))
