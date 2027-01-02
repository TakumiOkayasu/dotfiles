ARG DOTFILES_PYTHON_VERSION
FROM python:${DOTFILES_PYTHON_VERSION}-slim AS base

ARG DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
    jq \
    grep \
    coreutils \
    git \
    bash \
    shellcheck \
    zsh \
    && rm -rf /var/lib/apt/lists/*

RUN git config --global user.email "test@test.com" && \
    git config --global user.name "Test" && \
    git config --global init.defaultBranch main

WORKDIR /workspace

FROM base AS lint
COPY .shellcheckrc install.sh ./
COPY config/ config/
COPY claude/ claude/
COPY codex/ codex/
COPY common/ common/
COPY scripts/ scripts/
COPY tests/test_shell_lint.sh tests/verify-local.sh tests/verify-generated-assets.sh tests/
ENTRYPOINT ["sh", "/workspace/tests/test_shell_lint.sh"]

FROM base AS cli
COPY bin/ bin/
COPY claude/notes/README.md claude/notes/_template.md claude/notes/
COPY claude/scratch/README.md claude/scratch/_template.md claude/scratch/
COPY tests/test_bin.sh tests/test_ai_init_project.sh tests/test_git_new_feature_validation.sh ./
ENTRYPOINT ["sh", "-c", "status=0; ./test_bin.sh || { echo 'FAIL: test_bin.sh' >&2; status=1; }; bash test_ai_init_project.sh || { echo 'FAIL: test_ai_init_project.sh' >&2; status=1; }; sh test_git_new_feature_validation.sh || { echo 'FAIL: test_git_new_feature_validation.sh' >&2; status=1; }; exit \"$status\""]

FROM base AS hooks
COPY common/hooks/ hooks/
RUN printf '%s\n' "$(command -v python3)" "$PYTHON_VERSION" > hooks/python-runtime

FROM hooks AS codex-hooks
COPY codex/hooks/ hooks/
COPY codex/bin/ bin/
COPY tests/test_codex_hooks.sh tests/test_simple_engineering_hook.sh ./
ENTRYPOINT ["sh", "-c", "status=0; sh test_codex_hooks.sh || { echo 'FAIL: test_codex_hooks.sh' >&2; status=1; }; sh test_simple_engineering_hook.sh || { echo 'FAIL: test_simple_engineering_hook.sh' >&2; status=1; }; exit \"$status\""]

FROM hooks AS claude-hooks
COPY claude/hooks/ hooks/
COPY tests/test_hooks.sh ./
ENTRYPOINT ["/workspace/test_hooks.sh"]
