#!/bin/sh
# shellcheck shell=bash
# vendor-skills-update-manual.sh - Manual vendor skills updater with 2-layer security
#
# Layer 1: Docker isolation (git fetch/merge in container)
# Layer 2: Pattern scan (prompt injection, command exec, credential theft)
#
# Usage:
#   vendor-skills-update-manual.sh [options]
#
# Options:
#   --force    Bypass 24h throttle
#   --quiet    Suppress "no update" messages
#   --dry-run  Scan only, do not merge
#   -h,--help  Show help
#
# Exit codes:
#   0  Updated or no update needed
#   1  Security issue detected (update blocked)
#   2  Error (Docker unavailable, network error, etc.)

# Re-exec with bash (required for (( )), +=, local arrays)
if [ -z "$BASH_VERSION" ]; then
    exec bash "$0" "$@"
fi

set -euo pipefail

# ── Constants ──
SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
CODEX_DIR=$(cd "${SCRIPT_DIR}/.." && pwd -P)
VENDOR_DIR="${CODEX_VENDOR_DIR:-${CODEX_DIR}/vendor}"
STAMP_FILE="${TMPDIR:-/tmp}/vendor-skills-update-manual-stamp-$(id -u)"

UPDATER="${SCRIPT_DIR}/vendor-skills-update.bash"
if [[ ! -f "$UPDATER" && ! -L "${BASH_SOURCE[0]}" ]]; then
    UPDATER="${SCRIPT_DIR}/../../common/bin/vendor-skills-update.bash"
fi
# shellcheck source=/dev/null
source "$UPDATER"
vendor_skills_update "$VENDOR_DIR" "$STAMP_FILE" "$@"
