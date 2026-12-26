#!/usr/bin/env python3
from pathlib import Path
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]


def test_project_knowledge_stays_local() -> None:
    gitignore = ROOT / "config/git/.gitignore.common"
    with tempfile.TemporaryDirectory() as project:
        subprocess.run(["git", "init", "-q"], cwd=project, check=True)
        result = subprocess.run(
            ["git", "-c", f"core.excludesFile={gitignore}", "check-ignore", "--",
             ".ai/knowledge/private.md", "docs/public.md"],
            cwd=project, text=True, capture_output=True, check=True,
        )
        assert result.stdout.splitlines() == [".ai/knowledge/private.md"]

    policy = (ROOT / "common/rules/project-ai-knowledge.md").read_text(encoding="utf-8")
    assert "project-local `.ai/` directory is the only source" in policy
    assert (
        "Do not make the collector scrape `.claude/`, `.codex/`, `claude_tmp/`, or `codex_tmp/` directly"
        in policy
    )


if __name__ == "__main__":
    test_project_knowledge_stays_local()
