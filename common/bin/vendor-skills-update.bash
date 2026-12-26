# shellcheck shell=bash

DOCKER_IMAGE="alpine/git:2.47.2"
THROTTLE_SECONDS=86400  # 24h

# ── Options ──
FORCE=false
QUIET=false
DRY_RUN=false

# ── Dangerous patterns (Layer 2) ──
# Each line is a grep -Ei pattern with description
PATTERNS=(
    # Command execution
    'curl\s.*\|\s*sh'
    'wget\s.*\|\s*sh'
    '\beval\b\s'
    '\bexec\b\s'
    'base64\s+-d'
    'base64\s+--decode'
    'python[23]?\s+-c'
    'node\s+-e'
    '\bsh\s+-c\b'
    # Credential access
    '[~]\/\.ssh'
    '[~]\/\.aws'
    '[~]\/\.gnupg'
    'security\s+find-generic'
    '/etc/shadow'
    '/etc/passwd'
    'PRIVATE.KEY'
    # Prompt injection
    'ignore\s+(previous|above|all\s+prior)\s+instructions'
    'disregard\s+(previous|above|all)'
    'override\s+instructions'
    'you\s+are\s+now\s+in\s+.*\s+mode'
    'forget\s+(everything|all|your)\s+(above|previous|prior)'
    'system\s*prompt'
    'new\s+instructions'
    # Binary / suspicious
    '^Binary\s+files\s+.*\s+differ$'
    'https?://[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+'
)

# ── Functions ──

show_help() {
    sed -n '2,/^$/{ s/^# //; s/^#$//; p; }' "$0"
}

log() {
    if ! $QUIET || [ "${2:-}" = "force" ]; then
        echo "$1"
    fi
}

warn() {
    echo "⚠️  $1" >&2
}

error() {
    echo "❌ $1" >&2
}

should_update() {
    $FORCE && return 0
    [ ! -f "$STAMP_FILE" ] && return 0

    local now stamp age
    now=$(date +%s)

    # BSD stat / GNU stat
    if stat -f %m "$STAMP_FILE" >/dev/null 2>&1; then
        stamp=$(stat -f %m "$STAMP_FILE")
    else
        stamp=$(stat -c %Y "$STAMP_FILE" 2>/dev/null || echo "0")
    fi

    age=$(( now - stamp ))
    (( age >= THROTTLE_SECONDS ))
}

# Layer 2: Scan diff content for dangerous patterns
scan_diff() {
    local diff_content="$1"
    local repo_name="$2"
    local combined_pattern=""

    # Build combined pattern
    for pattern in "${PATTERNS[@]}"; do
        if [ -n "$combined_pattern" ]; then
            combined_pattern+="|"
        fi
        combined_pattern+="($pattern)"
    done

    local count grep_status=0
    count=$(grep -Eic "$combined_pattern" <<< "$diff_content") || grep_status=$?
    case $grep_status in
        0)
            error "Security scan FAILED for $repo_name (matched lines: $count)"
            return 1
            ;;
        1) return 0 ;;
        *)
            error "$repo_name: security scan failed to run"
            return 2
            ;;
    esac
}

# Detect default branch for a repo (inside Docker)
get_default_branch() {
    local repo_dir="$1"
    docker run --rm \
        -v "${repo_dir}:/repo:ro" \
        -w /repo \
        "$DOCKER_IMAGE" \
        symbolic-ref refs/remotes/origin/HEAD 2>/dev/null \
        | sed 's|refs/remotes/origin/||' || echo "main"
}

# Update a single vendor repo
update_repo() {
    local repo_dir="$1"
    local repo_name
    repo_name=$(basename "$repo_dir")

    # Validate
    if [ ! -d "${repo_dir}/.git" ]; then
        return 0
    fi

    log "🔄 Checking $repo_name..."

    # Layer 1: Docker fetch
    if ! docker run --rm \
        -v "${repo_dir}:/repo" \
        -w /repo \
        "$DOCKER_IMAGE" \
        fetch origin 2>/dev/null; then
        warn "$repo_name: fetch failed (network?)"
        return 2
    fi

    # Detect branch
    local branch
    branch=$(get_default_branch "$repo_dir")

    # Resolve once so a later fetch cannot change the commit after the scan.
    local target
    if ! target=$(docker run --rm \
        -v "${repo_dir}:/repo:ro" \
        -w /repo \
        "$DOCKER_IMAGE" \
        rev-parse --verify "refs/remotes/origin/${branch}^{commit}" 2>/dev/null); then
        warn "$repo_name: cannot resolve origin/$branch"
        return 2
    fi

    # Get diff (Docker, read-only)
    local diff_output
    if ! diff_output=$(docker run --rm \
        -v "${repo_dir}:/repo:ro" \
        -w /repo \
        "$DOCKER_IMAGE" \
        diff "HEAD..${target}" --no-color 2>/dev/null); then
        warn "$repo_name: diff failed"
        return 2
    fi

    # No changes
    if [ -z "$diff_output" ]; then
        log "  ✅ $repo_name: up to date"
        return 0
    fi

    # Layer 2: Pattern scan (on host, diff content only)
    local scan_status=0
    scan_diff "$diff_output" "$repo_name" || scan_status=$?
    if (( scan_status != 0 )); then
        error "$repo_name: update BLOCKED. Review manually:"
        error "  cd $repo_dir && git diff HEAD..${target}"
        return "$scan_status"
    fi

    # Dry run stops here
    if $DRY_RUN; then
        log "  🔍 $repo_name: changes available (dry-run, not merging)"
        return 0
    fi

    # Layer 1: Docker merge (ff-only for safety)
    if ! docker run --rm \
        -v "${repo_dir}:/repo" \
        -w /repo \
        "$DOCKER_IMAGE" \
        merge --ff-only "$target" 2>/dev/null; then
        warn "$repo_name: merge --ff-only failed (diverged?)"
        return 2
    fi

    log "  ✅ $repo_name: updated" "force"
    return 0
}

vendor_skills_update() {
    local VENDOR_DIR="$1" STAMP_FILE="$2"
    shift 2

    # Parse args
    while [ $# -gt 0 ]; do
        case "$1" in
            --force)   FORCE=true ;;
            --quiet)   QUIET=true ;;
            --dry-run) DRY_RUN=true ;;
            -h| --help) show_help; exit 0 ;;
            *) error "Unknown option: $1"; exit 2 ;;
        esac
        shift
    done

    # Check vendor dir
    if [ ! -d "$VENDOR_DIR" ]; then
        log "No vendor directory"
        exit 0
    fi

    # Check for repos
    local has_repos=false
    for d in "$VENDOR_DIR"/*/; do
        [ -d "${d}.git" ] && has_repos=true && break
    done
    if ! $has_repos; then
        log "No vendor repos found"
        exit 0
    fi

    # Throttle check
    if ! should_update; then
        log "⏭  Skipped (last check < 24h, use --force to override)"
        exit 0
    fi

    # Check Docker
    if ! command -v docker >/dev/null 2>&1; then
        warn "Docker required for secure vendor updates"
        exit 2
    fi

    if ! docker info >/dev/null 2>&1; then
        warn "Docker daemon not running"
        exit 2
    fi

    # Update each repo
    local final_exit=0
    for repo_dir in "$VENDOR_DIR"/*/; do
        [ ! -d "${repo_dir}.git" ] && continue

        local rc=0
        update_repo "$repo_dir" || rc=$?

        case $rc in
            1) final_exit=1 ;;               # Security issue → always propagate
            2) [ $final_exit -ne 1 ] && final_exit=2 ;;  # Error (lower priority)
        esac
    done

    # A dry run must not delay the next update.
    if [ "$final_exit" -eq 0 ] && ! $DRY_RUN; then
        touch "$STAMP_FILE"
    fi

    exit $final_exit
}
