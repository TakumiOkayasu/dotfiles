#!/bin/sh
# shellcheck shell=bash
# skills-update.sh - Vendor skills auto-updater with 2-layer security
#
# Layer 1: Docker isolation (git fetch/merge in container)
# Layer 2: Pattern scan (prompt injection, command exec, credential theft)
#
# Usage:
#   skills-update.sh [options]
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

SCRIPT_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
CLAUDE_CONFIG_DIR="${CLAUDE_CONFIG_DIR:-$HOME/.claude}"

# ── Constants ──
VENDOR_DIR="${CLAUDE_CONFIG_DIR}/vendor"
STAMP_FILE="${VENDOR_DIR}/.skills-update-stamp"

UPDATER="${SCRIPT_DIR}/vendor-skills-update.bash"
if [[ ! -f "$UPDATER" && ! -L "${BASH_SOURCE[0]}" ]]; then
    UPDATER="${SCRIPT_DIR}/../../common/bin/vendor-skills-update.bash"
fi
# shellcheck source=/dev/null
source "$UPDATER"
vendor_skills_update "$VENDOR_DIR" "$STAMP_FILE" "$@"
