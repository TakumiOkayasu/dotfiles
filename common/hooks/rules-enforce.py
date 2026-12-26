#!/usr/bin/env python3
"""Deterministic compliance gate for markdown rules.

This scanner enforces the mechanically-checkable subset of common/rules/*.md.
It intentionally scans changed lines instead of whole legacy files to avoid
blocking unrelated historical violations.

Exit codes:
  0: no blocking violation
  2: blocking violation
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

MAX_REPORT_ITEMS = int(os.environ.get("CODEX_RULES_MAX_REPORT_ITEMS", "25"))
MODE = os.environ.get("CODEX_RULES_ENFORCE_MODE", "block")  # block|warn
ALLOW_DEPENDENCY_CHANGE = os.environ.get("CODEX_RULES_ALLOW_DEPENDENCY_CHANGE", "0") == "1"
ALLOW_RULE_IGNORE = os.environ.get("CODEX_RULES_ALLOW_INLINE_IGNORE", "1") == "1"

CODE_EXTS = {
    ".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte",
    ".py", ".rb", ".php", ".java", ".kt", ".kts", ".go", ".rs", ".cs",
}
JS_EXTS = {".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs", ".vue", ".svelte"}
TS_EXTS = {".ts", ".tsx", ".vue", ".svelte"}
PY_EXTS = {".py"}
TEST_PATTERNS = re.compile(r"(^|/)(test|tests|__tests__|spec)(/|$)|\.(test|spec)\.[jt]sx?$|_test\.go$|test_.*\.py$")
GENERATED_PATTERNS = re.compile(r"(^|/)(node_modules|vendor|dist|build|coverage|\.git|target|\.next|out|generated|__generated__)(/|$)|\.min\.js$|lock$|package-lock\.json$|pnpm-lock\.yaml$|yarn\.lock$|Cargo\.lock$|poetry\.lock$")

LOOSE_EQUAL_RE = re.compile(r"(?<![=!<>])(?:==|!=)(?!=)")
EXPLICIT_BOOL_RE = re.compile(r"(===|!==)\s*(true|false)\b|\b(true|false)\s*(===|!==)")
ANY_RE = re.compile(r"(?<![A-Za-z0-9_$])(?:any)(?![A-Za-z0-9_$])|:\s*any\b|as\s+any\b|<\s*any\s*>|Array\s*<\s*any\s*>")
PROMISE_CHAIN_RE = re.compile(r"\.(then|catch|finally)\s*\(")
CONSOLE_RE = re.compile(r"\bconsole\.(log|debug|info|warn|error)\s*\(")
PY_PRINT_RE = re.compile(r"(^|[^\w.])print\s*\(")
BROAD_CATCH_RE = re.compile(r"\bcatch\s*\(\s*(Exception|Throwable|Error|\$?e\b|e\b|err\b|error\b)[^)]*\)|\bexcept\s+(Exception|BaseException)\b")
EMPTY_CATCH_RE = re.compile(r"\bcatch\s*\([^)]*\)\s*\{\s*\}|\bexcept\b[^:]*:\s*(pass)?\s*$")
TO_BE_DEFINED_RE = re.compile(r"\.toBeDefined\s*\(\s*\)")
TODO_RE = re.compile(r"\bTODO(?!\(@[^)]+\):)")
COMMENTED_OUT_CODE_RE = re.compile(r"^\s*(//|#)\s*(if|for|while|return|const|let|var|function|class|def|public|private|protected|import|export)\b")
DEPENDENCY_SECTIONS = ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies")

@dataclass(frozen=True)
class AddedLine:
    path: str
    line_no: int
    text: str
    is_untracked: bool = False
    old_blob: str | None = None

@dataclass(frozen=True)
class Violation:
    rule: str
    path: str
    line_no: int
    message: str


def run(cmd: Sequence[str], cwd: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(cmd, cwd=cwd, text=True, errors="surrogateescape", capture_output=True, check=False)


def git_root(cwd: str) -> Path | None:
    proc = run(["git", "-C", cwd, "rev-parse", "--show-toplevel"])
    if proc.returncode != 0:
        return None
    root = proc.stdout.strip()
    return Path(root) if root else None


def should_skip(path: str) -> bool:
    return (
        not (is_code(path) or Path(path).name == "package.json")
        or bool(GENERATED_PATTERNS.search(path))
        or bool(re.search(r"\.env(?:[./]|$)", path))
    )


def is_test(path: str) -> bool:
    return bool(TEST_PATTERNS.search(path))


def ext(path: str) -> str:
    return Path(path).suffix.lower()


def is_code(path: str) -> bool:
    return ext(path) in CODE_EXTS


def is_comment_only(line: str, path: str) -> bool:
    s = line.strip()
    if not s:
        return True
    if s.startswith(("//", "#", "*", "/*", "<!--")):
        return True
    return False


def read_json_stdin() -> dict:
    if sys.stdin.isatty():
        return {}
    raw = sys.stdin.read()
    if not raw.strip():
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}


def parse_diff_added_lines(diff_text: str) -> list[AddedLine]:
    lines: list[AddedLine] = []
    current_path: str | None = None
    new_line: int | None = None
    old_blob = None
    for raw in diff_text.split("\n"):
        if raw.startswith("diff --git "):
            current_path = new_line = old_blob = None
        if raw.startswith("index "):
            previous = raw[6:].partition("..")[0]
            old_blob = previous if previous.strip("0") else None
        if raw.startswith("+++ ") and new_line is None:
            name = raw[4:].rstrip("\t")
            if name.startswith('"'):
                name = ast.literal_eval(name)  # Git quotes paths containing control characters or quotes.
            current_path = name.removeprefix("b/") if name.startswith("b/") else None
            continue
        if raw.startswith("@@ "):
            m = re.search(r"\+(\d+)(?:,(\d+))?", raw)
            new_line = int(m.group(1)) if m else None
            continue
        if current_path is None or new_line is None:
            continue
        if raw.startswith("+"):
            text = raw[1:]
            lines.append(AddedLine(current_path, new_line, text, old_blob=old_blob))
            new_line += 1
        elif raw.startswith("-") or raw.startswith("\\"):
            # deletion: does not advance new file line number
            continue
        else:
            new_line += 1
    return lines


def changed_paths(root: Path) -> dict[str, str]:
    # 内容の取得前に、変更された検査対象の通常ファイルに絞る。
    status = run(["git", "--no-optional-locks", "status", "--porcelain=v1", "-z",
                  "--no-renames", "--untracked-files=all"], cwd=str(root))
    status.check_returncode()
    paths = {}
    for entry in status.stdout.split("\0"):
        rel = entry[3:]
        if not rel or should_skip(rel):
            continue
        path = root / rel
        # 削除された旧名も Git にだけ渡し、改名を全行追加と誤認しない。
        deleted = "D" in entry[:2] and not path.exists(follow_symlinks=False)
        if (deleted or path.is_file(follow_symlinks=False)) and path.resolve() == path:
            paths[rel] = entry[:2]
    return paths


def read_source(path: Path) -> list[str]:
    try:
        with open(path, encoding="utf-8", errors="replace",
                  opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW)) as source:
            return source.read().splitlines()
    except OSError:  # 変更の列挙後に削除されたファイルやリンクは読まない。
        return []


def collect_added_lines(root: Path, paths: dict[str, str]) -> list[AddedLine]:
    tracked = [rel for rel, status in paths.items() if status != "??"]
    new_files = [rel for rel, status in paths.items() if status == "??"]
    added = []
    if tracked:
        diff = run(["git", "--literal-pathspecs", "-c", "core.quotePath=false", "diff",
                    "--no-ext-diff", "--no-textconv", "--find-renames", "--diff-filter=d",
                    "--no-color", "--full-index", "--unified=0", "--dst-prefix=b/", "HEAD", "--", *tracked], cwd=str(root))
        if diff.returncode == 0:
            added = [line for line in parse_diff_added_lines(diff.stdout) if line.path in paths]
        elif (all(paths[rel].startswith("A") for rel in tracked)
              and run(["git", "rev-parse", "--verify", "--quiet", "HEAD"], cwd=str(root)).returncode == 1):
            # 初回コミット前はステージしたファイルも全行が検査対象。
            new_files.extend(tracked)
        else:
            diff.check_returncode()
    for rel in new_files:
        data = read_source(root / rel)
        added.extend(AddedLine(rel, idx, text, paths[rel] == "??") for idx, text in enumerate(data, 1))
    return added


def violation(rule: str, item: AddedLine, message: str) -> Violation:
    return Violation(rule, item.path, item.line_no, message)


def dependency_versions(source: str) -> dict[tuple[str, str], str]:
    try:
        manifest = json.loads(source)
    except json.JSONDecodeError:  # 編集途中の JSON から依存の変更を推定しない。
        return {}
    if not isinstance(manifest, dict):
        return {}
    return {
        (section, name): version
        for section in DEPENDENCY_SECTIONS
        if isinstance(manifest.get(section), dict)
        for name, version in manifest[section].items()
        if isinstance(version, str)
    }


def scan_dependencies(root: Path | None, path: str, changed: list[AddedLine]) -> list[Violation]:
    # Git の変更前の blob を使い、改名や整形で既存の依存を追加扱いしない。
    first = changed[0]
    previous = {}
    if root is not None and first.old_blob:
        result = run(["git", "cat-file", "blob", first.old_blob], cwd=str(root))
        result.check_returncode()
        previous = dependency_versions(result.stdout)
    lines = (read_source(root / path) if root is not None and not first.is_untracked
             else [item.text for item in changed])
    current = dependency_versions("\n".join(lines))
    violations = []
    for key, version in current.items():
        # 他のプロパティの除外理由は、この依存のバージョン指定には適用しない。
        if previous.get(key) == version or has_ignore_marker(version):
            continue
        # 行番号は診断位置にのみ使用し、判定には使わない。
        name = json.dumps(key[1], ensure_ascii=False)
        item = next((line for line in changed if name in line.text), first)
        if version in {"latest", "*"}:
            violations.append(violation("implementation-policy.md", item, "Dependency version must not use latest or wildcard."))
        elif not ALLOW_DEPENDENCY_CHANGE:
            violations.append(violation("implementation-policy.md", item, "Dependency changes require explicit approval and audit. Set CODEX_RULES_ALLOW_DEPENDENCY_CHANGE=1 only after approval."))
    return violations


def scan_javascript_line(item: AddedLine, suffix: str) -> list[Violation]:
    violations: list[Violation] = []
    text = item.text
    if LOOSE_EQUAL_RE.search(text):
        violations.append(violation("coding-conventions.md", item, "Use strict equality (`===` / `!==`) or add an explicit codex-rule-ignore reason."))  # codex-rule-ignore: scanner diagnostic names its supported suppression marker
    if EXPLICIT_BOOL_RE.search(text):
        violations.append(violation("coding-conventions.md", item, "Do not compare booleans with `=== true` / `=== false`; use truthy/falsy form."))
    if suffix in TS_EXTS and ANY_RE.search(text):
        violations.append(violation("coding-conventions.md", item, "Do not use `any`; use `unknown`, `object`, generics, or a concrete type."))
    if PROMISE_CHAIN_RE.search(text):
        violations.append(violation("coding-conventions.md", item, "Avoid Promise chains; prefer async/await."))
    if CONSOLE_RE.search(text) and not is_test(item.path):
        violations.append(violation("implementation-policy.md", item, "Do not use console.* directly in production code; use the project logger."))
    return violations


def scan_python_line(item: AddedLine) -> list[Violation]:
    violations: list[Violation] = []
    text = item.text
    if PY_PRINT_RE.search(text) and not is_test(item.path) and "/scripts/" not in f"/{item.path}":
        violations.append(violation("implementation-policy.md", item, "Do not use print() directly in production code; use the project logger."))  # codex-rule-ignore: scanner diagnostic names the blocked function
    if BROAD_CATCH_RE.search(text):
        violations.append(violation("coding-conventions.md", item, "Avoid broad Exception/BaseException catches unless handling is specific and justified."))
    if EMPTY_CATCH_RE.search(text):
        violations.append(violation("coding-conventions.md", item, "Do not use empty exception handlers or `pass` catches."))
    return violations


def scan_common_code_line(item: AddedLine, suffix: str) -> list[Violation]:
    violations: list[Violation] = []
    text = item.text
    if BROAD_CATCH_RE.search(text) and suffix not in PY_EXTS:
        violations.append(violation("coding-conventions.md", item, "Avoid broad catch clauses; catch specific errors or rethrow with context."))
    if EMPTY_CATCH_RE.search(text) and suffix not in PY_EXTS:
        violations.append(violation("coding-conventions.md", item, "Empty catch block is forbidden."))
    if TODO_RE.search(text):  # codex-rule-ignore: scanner implementation must invoke its task-marker rule
        violations.append(violation("coding-conventions.md", item, "TODO must use `TODO(@user): content` or the project existing format."))  # codex-rule-ignore: scanner diagnostic names the required task marker
    if TO_BE_DEFINED_RE.search(text) and is_test(item.path):
        violations.append(violation("coding-conventions.md", item, "Do not use toBeDefined()-only assertions; assert concrete behavior."))
    return violations


def has_ignore_marker(text: str) -> bool:
    return ALLOW_RULE_IGNORE and "codex-rule-ignore" in text  # codex-rule-ignore: recognize the supported marker


def scan_added_lines(lines: Iterable[AddedLine], root: Path | None = None) -> list[Violation]:
    violations: list[Violation] = []
    manifests: dict[str, list[AddedLine]] = {}

    for item in lines:
        if should_skip(item.path):
            continue
        # 未追跡ファイルは全行が必要。除外理由の検査より前に JSON を確保する。
        manifest = Path(item.path).name == "package.json"
        if manifest:
            manifests.setdefault(item.path, []).append(item)
        if has_ignore_marker(item.text):
            if not re.search(r"codex-rule-ignore(?::|\s+-\s+).{8,}", item.text):  # codex-rule-ignore: scanner definition validates this marker
                violations.append(violation("RULES_CORE", item, "codex-rule-ignore requires a concrete reason."))  # codex-rule-ignore: scanner diagnostic names its supported suppression marker
            continue
        if manifest:
            continue
        suffix = ext(item.path)
        comment_only = is_comment_only(item.text, item.path)
        if suffix in JS_EXTS and not comment_only:
            violations.extend(scan_javascript_line(item, suffix))
        if suffix in PY_EXTS and not comment_only:
            violations.extend(scan_python_line(item))
        if not comment_only:
            violations.extend(scan_common_code_line(item, suffix))
        if COMMENTED_OUT_CODE_RE.search(item.text):
            violations.append(violation("coding-conventions.md", item, "Do not add commented-out code; delete it and rely on git history."))
    for path, changed in manifests.items():
        violations.extend(scan_dependencies(root, path, changed))
    return violations


def function_length_violation(rel: str, start: int, length: int) -> Violation:
    return Violation(
        "coding-conventions.md",
        rel,
        start,
        f"Function appears too long ({length} lines). Split around single responsibilities.",
    )


def scan_python_function_lengths(rel: str, file_lines: list[str]) -> list[Violation]:
    starts = [
        (idx, line)
        for idx, line in enumerate(file_lines, 1)
        if re.match(r"^\s*def\s+\w+\s*\(", line)
    ]
    violations: list[Violation] = []
    for start, line in starts:
        indent = len(line) - len(line.lstrip(" "))
        end = len(file_lines) + 1
        for index in range(start, len(file_lines)):
            candidate = file_lines[index]
            candidate_indent = len(candidate) - len(candidate.lstrip(" "))
            if candidate.strip() and candidate_indent <= indent and not candidate.lstrip().startswith(("#", "@")):
                end = index + 1
                break
        length = end - start
        if length > 45:
            violations.append(function_length_violation(rel, start, length))
    return violations


def scan_javascript_function_lengths(rel: str, file_lines: list[str]) -> list[Violation]:
    function_re = re.compile(r"\b(function\s+\w+|const\s+\w+\s*=\s*(async\s*)?\([^)]*\)\s*=>|\w+\s*\([^)]*\)\s*\{)")
    starts = [(idx, line) for idx, line in enumerate(file_lines, 1) if function_re.search(line)]
    violations: list[Violation] = []
    for start, line in starts:
        brace_depth = line.count("{") - line.count("}")
        if brace_depth <= 0:
            continue
        end = start
        for index in range(start, len(file_lines)):
            brace_depth += file_lines[index].count("{") - file_lines[index].count("}")
            if brace_depth <= 0:
                end = index + 1
                break
        length = end - start + 1 if end >= start else 0
        if length > 45:
            violations.append(function_length_violation(rel, start, length))
    return violations


def scan_file_function_lengths(root: Path, rel: str) -> list[Violation]:
    suffix = ext(rel)
    if suffix not in JS_EXTS and suffix not in PY_EXTS:
        return []
    file_lines = read_source(root / rel)
    if suffix in PY_EXTS:
        return scan_python_function_lengths(rel, file_lines)
    return scan_javascript_function_lengths(rel, file_lines)


def scan_function_length(root: Path, paths: Iterable[str]) -> list[Violation]:
    """Report obviously overlong functions in changed JS/TS/Python files."""
    if os.environ.get("CODEX_RULES_CHECK_FUNCTION_LENGTH", "1") == "0":
        return []
    violations: list[Violation] = []
    for rel in sorted(paths):
        if should_skip(rel) or not is_code(rel):
            continue
        violations.extend(scan_file_function_lengths(root, rel))
    return violations


def format_report(violations: Sequence[Violation]) -> str:
    level = "WARN" if MODE == "warn" else "BLOCK"
    header = f"[rules-enforce] {level}: {len(violations)} markdown-rule violation(s) detected in changed code."
    body = [header]
    for v in violations[:MAX_REPORT_ITEMS]:
        body.append(f"- {v.rule}: {v.path}:{v.line_no}: {v.message}")
    if len(violations) > MAX_REPORT_ITEMS:
        body.append(f"- ... {len(violations) - MAX_REPORT_ITEMS} more omitted. Fix the reported violations and repeat the scan.")
    body.append("Use a narrower fix, or add `codex-rule-ignore: <specific reason>` only when a project rule explicitly permits an exception.")
    return "\n".join(body)


def main() -> int:
    data = read_json_stdin()
    cwd = data.get("cwd") or os.getcwd()
    hook_event = data.get("hook_event_name") or "manual"

    # For PreToolUse, do not scan; rules-guard handles read-before-mutate.
    if hook_event == "PreToolUse":
        return 0

    root = git_root(cwd)
    if root is None:
        return 0

    try:
        paths = changed_paths(root)
        added = collect_added_lines(root, paths)
        violations = scan_added_lines(added, root)
    except subprocess.CalledProcessError:
        print("[rules-enforce] Git の変更行を取得できません。", file=sys.stderr)
        return 0 if MODE == "warn" else 2
    violations.extend(scan_function_length(root, {item.path for item in added}))

    # Deduplicate while preserving order.
    seen: set[tuple[str, str, int, str]] = set()
    unique: list[Violation] = []
    for v in violations:
        key = (v.rule, v.path, v.line_no, v.message)
        if key in seen:
            continue
        seen.add(key)
        unique.append(v)

    if not unique:
        return 0

    report = format_report(unique)
    print(report, file=sys.stderr)
    if MODE == "warn":
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
