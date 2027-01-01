#!/usr/bin/env bash
# install-test の隔離環境から、CI と同じ生成物の検査を実行する。
set -euo pipefail

python3 scripts/generate-ai-assets.py --repo .
status=0
python3 tests/test_generate_ai_assets.py || status=1
python3 tests/test_ai_knowledge_policy.py || status=1
python3 tests/test_ai_tool_approval.py || status=1
python3 tests/test_ai_qcd.py || status=1
python3 tests/test_ai_knowledge_sync.py || status=1
python3 tests/test_ai_knowledge_search.py || status=1
git diff --exit-code || status=1
exit "$status"
