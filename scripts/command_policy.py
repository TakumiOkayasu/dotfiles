"""Read the command prefixes shared by the native permission adapters."""

import json
import re
from pathlib import Path


def load_command_policy(repo: Path) -> dict[str, list[list[str]]]:
    path = repo / "common/hooks/command-policy.json"
    policy = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(policy, dict) or set(policy) != {"prompt", "forbidden"}:
        raise ValueError(f"{path}: expected prompt and forbidden")
    seen = set()
    for decision, prefixes in policy.items():
        if not isinstance(prefixes, list) or not prefixes:
            raise ValueError(f"{path}: expected a nonempty list for {decision}")
        for prefix in prefixes:
            # Only literal argv tokens have the same meaning in both permission syntaxes.
            if not isinstance(prefix, list) or not prefix or not all(
                isinstance(word, str) and re.fullmatch(r"[A-Za-z0-9_-]+", word)
                for word in prefix
            ):
                raise ValueError(f"{path}: invalid command prefix for {decision}")
            if tuple(prefix) in seen:
                raise ValueError(f"{path}: duplicate command prefix for {decision}")
            seen.add(tuple(prefix))
    return policy
