ARG DOTFILES_PYTHON_VERSION
FROM python:${DOTFILES_PYTHON_VERSION}-slim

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
COPY claude/hooks/ /workspace/hooks/
COPY common/hooks/ /workspace/hooks/
COPY bin/ /workspace/bin/
COPY tests/test_hooks.sh /workspace/test_hooks.sh
COPY tests/test_bin.sh /workspace/test_bin.sh

RUN printf '%s\n' "$(command -v python3)" "$PYTHON_VERSION" > /workspace/hooks/python-runtime
RUN chmod +x /workspace/hooks/*.sh /workspace/bin/* \
    /workspace/test_hooks.sh /workspace/test_bin.sh

ENTRYPOINT ["/workspace/test_hooks.sh"]
