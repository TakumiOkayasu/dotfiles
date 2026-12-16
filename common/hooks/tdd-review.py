#!/usr/bin/env -S python3 -I
"""A workflow check for Codex and Claude Code. No model calls or prompt logs."""
import fcntl
import hashlib
import json
import re
import secrets
import sys
from pathlib import Path

REVIEW = re.compile(
    r'^\s*[/@$]fix\b|独立審査|再審査|問題点.*修正|(?:バグ|不具合)(?:の|を)?(?:修正|調査|直)|'
    r'(?:仕様|設計)(?:の|を)?変更|\b(?:bug fix|fix (?:a |the )?bug|design change|spec change)\b|'
    r'\btdd\b.*\bdeep-review\b|\bdeep-review\b.*\btdd\b', re.I | re.S | re.A)
CHALLENGE = re.compile(
    r'前提|そもそも|想定と違|間違って(?:い)?たら|両方.*異な|what if|wrong assumption', re.I)
WRITE = re.compile(r'(?:^|[;&|]\s*)(?:apply_patch|tee|sed\s+-\w*i|git\s+(?:commit|push)|gh\s+pr\s+create)\b'
                   r'|(?:^|\s)>{1,2}\s*(?!/dev/null)\S')
VERIFY = re.compile(r'^(?:uv run --python 3\.14 )?(?:python(?:3(?:\.14)?)? )?'
                    r'(?:[^\s;&|]+/)?tdd-review-check verify\s+[^;&|\n<>$]+$')
TEST = re.compile(r'(?:^|[;&|]\s*)(?:uv run )?(?:python[\d.]* -m )?(?:pytest|unittest|vitest|jest|ctest|'
                  r'(?:npm|pnpm|bun|go|cargo|dotnet) (?:run )?test|(?:sh|bash|pwsh|python[\d.]*) [^\s;&|]*test[_-]\w+)\b')
EDIT_TOOLS = {'Edit', 'MultiEdit', 'Write', 'apply_patch', 'ApplyPatch', 'NotebookEdit'}


def guidance(state: dict, runtime: str) -> str:
    return ("独立審査が必要です。要件と訂正を実装案から分けてください。"
            "作業ツリー外に bundle.json を単独で用意し、"
            f"tdd-review-check run --runtime {runtime} --review-id {state['id']} "
            "--bundle FILE --output DIR を実行してください。続けて別のコマンドで "
            "tdd-review-check verify --bundle FILE --output DIR を実行し、反例の扱いを確認してください。")


def failed(response: object) -> bool:
    if isinstance(response, dict):
        return bool(response.get('is_error') or response.get('exit_code') or response.get('interrupted'))
    return isinstance(response, str) and bool(re.search(r'exited with code [1-9]', response))


def verified(response: object, ticket: str) -> bool:
    if isinstance(response, dict):
        response = response.get('stdout', response.get('output', ''))
    if not isinstance(response, str):
        return False
    for line in response.splitlines():
        if ticket not in line:
            continue
        try:
            report = json.loads(line)
        except json.JSONDecodeError as error:  # A malformed report cannot release a pending edit.
            sys.stderr.write(f'検証結果の JSON を読み取れません (列 {error.colno})。\n')
            return False
        if (isinstance(report, dict) and report.get('procedural_status') == 'ready'
                and report.get('verified') == ticket and report.get('run_id')):
            return True
    return False


def preparing_bundle(tool: str, args: dict, project: Path) -> bool:
    if tool in {'apply_patch', 'ApplyPatch'}:
        patch = args.get('command') or args.get('patch', '')
        paths = re.findall(r'^\*\*\* (?:Add File|Update File|Delete File|Move to): (.+)$', patch, re.M)
    else:
        paths = [args.get('file_path', '')]
    if len(paths) != 1:
        return False
    path = Path(paths[0])
    return path.is_absolute() and path.name == 'bundle.json' and project not in path.resolve().parents


def check(event: dict, state: dict, runtime: str, project: Path) -> int:
    name = event.get('hook_event_name')
    if name == 'UserPromptSubmit':
        prompt = event.get('prompt', '')
        if REVIEW.search(prompt) or (state and CHALLENGE.search(prompt)):
            state.clear()
            state['id'] = secrets.token_hex(16)
            sys.stdout.write(guidance(state, runtime) + '\n')
        elif state.get('done'):
            state.clear()
        return 0
    if not state or state.get('done'):
        return 0
    if name == 'Stop':
        if not state.get('edited'):
            return 0
        if not event.get('stop_hook_active') and (not state.get('tested') or not state.get('diff')):
            sys.stderr.write('最終変更後のテストと差分確認が不足しています。実行できない場合は未確認事項を明記してください。\n')
            return 2
        state.clear()
        state['done'] = True
        return 0

    return check_tool(event, state, runtime, project)


def check_tool(event: dict, state: dict, runtime: str, project: Path) -> int:
    name = event.get('hook_event_name')
    tool = event.get('tool_name')
    args = event.get('tool_input') or {}
    cmd = args.get('command', '').strip() if tool == 'Bash' else ''
    if tool in EDIT_TOOLS and preparing_bundle(tool, args, project):
        return 0
    edit = tool in EDIT_TOOLS or WRITE.search(cmd)
    if VERIFY.match(cmd):
        # A failed tool call can omit PostToolUse. Invalidate first.
        response = event.get('tool_response')
        state['verified'] = (name == 'PostToolUse' and not failed(response)
                             and verified(response, runtime + ':' + state['id']))
        return 0
    if name == 'PreToolUse' and edit and not state.get('verified'):
        sys.stderr.write(guidance(state, runtime) + '\n')
        return 2
    if name == 'PostToolUse':
        if edit and not re.match(r'(?:git (?:commit|push)|gh pr create)\b', cmd):
            state.update(edited=True, tested=False, diff=False)
        elif TEST.search(cmd):
            state['tested'] = not failed(event.get('tool_response'))
        elif re.match(r'git diff\b', cmd):
            state['diff'] = not failed(event.get('tool_response'))
    return 0


def main(runtime: str) -> int:
    event = json.load(sys.stdin)
    session = event.get('session_id')
    if not session or not event.get('cwd'):
        return 0
    cwd = Path(event['cwd']).resolve()
    # Nested, tool-less workers receive the original requirements as data.
    if (event.get('hook_event_name') == 'UserPromptSubmit' and cwd.name.startswith('tdd-review-worker-')
            and event.get('prompt', '').startswith('You are a test analyst, not an implementer.')):
        return 0
    project = next((p for p in (cwd, *cwd.parents) if (p / '.git').exists()), cwd)
    key = hashlib.sha256(json.dumps([runtime, session, str(project)]).encode()).hexdigest()
    directory = Path.home() / '.local/state/dotfiles/tdd-review'
    path = directory / key
    if not path.exists() and not (event.get('hook_event_name') == 'UserPromptSubmit'
                                  and REVIEW.search(event.get('prompt', ''))):
        return 0
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Serialize concurrent tool events. Never persist messages, file contents or tool output.
    with path.open('a+') as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        stream.seek(0)
        previous = stream.read()
        state = json.loads(previous or '{}')
        status = check(event, state, runtime, project)
        updated = json.dumps(state)
        if updated != previous:
            stream.seek(0)
            stream.truncate()
            stream.write(updated)
    return status


if __name__ == '__main__':
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else 'codex'))
