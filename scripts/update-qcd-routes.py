"""Propose QCD route changes only after verified paired observations."""
from __future__ import annotations

import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import re
import runpy
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parents[1]
CODEX = runpy.run_path(str(ROOT / "scripts" / "update-codex-models.py"))
QCD = runpy.run_path(str(ROOT / "bin" / "ai-qcd"))
CLAUDE_RELEASE = "https://api.github.com/repos/anthropics/claude-code/releases/latest"
CLAUDE_EFFORT_REF = "https://api.github.com/repos/anthropics/skills/commits/main"
CLAUDE_ID = re.compile(r"claude-(opus|sonnet)-(\d+(?:-\d+)*)")
EFFORTS = {"low", "medium", "high", "xhigh", "max"}


def markdown_tables(text: str) -> list[list[list[str]]]:
    return [[line.strip().strip("|").split("|") for line in block.splitlines()]
            for block in re.findall(r"(?:^\|[^\n]*\|[ \t]*\n?)+", text, re.MULTILINE)]


def claude_candidates(changelog: str, config: str | None) -> dict[str, tuple[str, set[str] | None]]:
    """Read exact default-model IDs from stable CLI releases and documented effort support."""
    candidates = {}
    ids = {}
    efforts = {}
    for table in markdown_tables(config or ""):
        header = [cell.strip() for cell in table[0]]
        if header[0] != "Model":
            continue
        for column, destination in (("Model ID", ids), ("Effort levels", efforts)):
            if column in header:
                index = header.index(column)
                for raw in table[2:]:
                    if len(raw) == len(header):
                        destination.setdefault(raw[0].strip(), []).append(raw[index].strip())
    pattern = r"^- Added Claude (Opus|Sonnet) (\d+(?:\.\d+)*) \(`([^`]+)`\), now the default\b"
    for family_name, generation, model in re.findall(pattern, changelog, re.MULTILINE):
        family = family_name.lower()
        match = CLAUDE_ID.fullmatch(model)
        if not match or match[1] != family or match[2].replace("-", ".") != generation:
            raise ValueError("Claude release model name and ID do not match")
        if family in candidates and claude_version(candidates[family][0]) >= claude_version(model):
            continue
        name = f"Claude {family_name} {generation}"
        values = efforts.get(name, [])
        verified = None
        if ids.get(name) == [f"`{model}`"] and len(values) == 1:
            explicit = re.match(r"^`[^`]+`(?:/`[^`]+`)*(?=$| - | \()", values[0])
            if explicit:
                listed = set(re.findall(r"`([^`]+)`", explicit[0]))
                if listed <= EFFORTS:
                    verified = listed
        candidates[family] = (model, verified)
    if set(candidates) != {"opus", "sonnet"}:
        raise ValueError("Expected exact default Opus and Sonnet IDs in the stable Claude Code changelog")
    return candidates


def fetch_claude_candidates() -> tuple[dict, str, str | None]:
    release = CODEX["read_json"](CLAUDE_RELEASE)
    tag = release.get("tag_name", "")
    if (release.get("draft") is not False or release.get("prerelease") is not False
            or not re.fullmatch(r"v\d+\.\d+\.\d+", tag)):
        raise ValueError("Expected a stable Claude Code release")
    source = f"https://raw.githubusercontent.com/anthropics/claude-code/{tag}/CHANGELOG.md"
    changelog = CODEX["read_text"](source)
    effort_source = None
    config = None
    try:
        revision = CODEX["read_json"](CLAUDE_EFFORT_REF).get("sha", "")
        if not re.fullmatch(r"[0-9a-f]{40}", revision):
            raise ValueError("Expected an immutable Anthropic skills revision")
        url = f"https://raw.githubusercontent.com/anthropics/skills/{revision}/skills/claude-api/SKILL.md"
        config = CODEX["read_text"](url)
        effort_source = url
    except HTTPError as response:
        response.close()
    except (OSError, ValueError):
        # Failed effort discovery is not compatibility evidence.
        pass
    return claude_candidates(changelog, config), source, effort_source


def claude_version(model: str) -> tuple[int, ...]:
    return tuple(map(int, CLAUDE_ID.fullmatch(model)[2].split("-")))


def claude_replacement(current: str, effort: str, candidates: dict) -> str:
    match = CLAUDE_ID.fullmatch(current)
    family = match[1] if match else current
    if family not in candidates:
        raise ValueError(f"Unsupported Claude model: {current}")
    target, efforts = candidates[family]
    if efforts is None:
        raise ValueError(f"official effort unverified for {target}; unchanged")
    if effort not in efforts:
        raise ValueError(f"unsupported effort {effort} for {target}")
    if match and claude_version(current) > claude_version(target):
        return current
    return target


def valid_metrics(row: dict) -> bool:
    for field in ("quota_delta", "duration_ms", "input_tokens", "cached_input_tokens", "output_tokens"):
        if field in row:
            value = row[field]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                return False
    return ("cached_input_tokens" not in row or
            row["cached_input_tokens"] <= row.get("input_tokens", 0))


def evaluate(rows: list[dict], runtime: str, task: str,
             current: str, target: str, effort: str) -> dict | None:
    cohorts = {}
    for row in rows:
        cohort = row.get("cohort_id")
        if (row.get("runtime") == runtime and row.get("task_class") == task
                and row.get("requested_effort") == effort and row.get("requested_model") in (current, target)
                and isinstance(cohort, str) and cohort):
            cohorts.setdefault(cohort, []).append(row)
    if not cohorts:
        return None
    try:
        latest = {}
        for cohort, group in cohorts.items():
            timestamps = [datetime.fromisoformat(row["timestamp"]) for row in group]
            if any(timestamp.tzinfo is None for timestamp in timestamps):
                return None
            latest[cohort] = max(timestamps)
    except (KeyError, TypeError, ValueError):
        return None
    newest = max(latest.values())
    selected = [cohort for cohort, timestamp in latest.items() if timestamp == newest]
    if len(selected) != 1:
        return None
    cohort = selected[0]
    group = cohorts[cohort]
    baseline_ids = {row.get("effective_model") for row in group if row.get("requested_model") == current
                    and isinstance(row.get("effective_model"), str)}
    if len(baseline_ids) != 1:
        return None
    baseline = baseline_ids.pop()
    if current in ("opus", "sonnet"):
        match = CLAUDE_ID.fullmatch(baseline)
        if not match or match[1] != current or claude_version(baseline) > claude_version(target):
            return None
    elif baseline != current:
        return None
    if baseline == target:
        return None  # Same effective route is not a paired model comparison.
    if any(row.get("effective_verified") is not True or row.get("schema_version") != 1
           or row.get("effective_model") != (baseline if row["requested_model"] == current else target)
           or row.get("effective_effort") != effort or not isinstance(row.get("scenario_id"), str)
           or not row["scenario_id"] or not valid_metrics(row) for row in group):
        return None
    # A ranking metric is comparable only if every sample has its full inputs.
    comparable = [dict(row) for row in group]
    for fields in (("quota_delta",), ("input_tokens", "cached_input_tokens", "output_tokens"), ("duration_ms",)):
        if not all(all(field in row for field in fields) for row in comparable):
            for row in comparable:
                for field in fields:
                    row.pop(field, None)
    result = QCD["paired_cohort_result"](
        cohort, comparable, {(baseline, effort), (target, effort)},
        QCD["DEFAULT_MIN_SAMPLES"], QCD["DEFAULT_MIN_PASS_RATE"],
    )
    if result is None:
        return None
    measured = {item["model"]: item for item in result["measured_routes"]}
    result["baseline"] = measured[baseline]
    result["candidate"] = measured[target]
    candidate_metric = result["candidate"][result["metric"]]
    baseline_metric = result["baseline"][result["metric"]]
    if not (math.isfinite(candidate_metric) and math.isfinite(baseline_metric)
            and candidate_metric < baseline_metric):
        return None
    return result


def render_routes(original: str, before: dict, after: dict) -> str:
    """Preserve formatting and verify only planned route assignments changed."""
    def entries(data: dict) -> list[dict]:
        return [entry for runtime in data["runtimes"].values() for task in runtime.values() for entry in task]

    matches = list(re.finditer(r'"model"\s*:\s*("[^"\\]*")\s*,\s*"effort"\s*:\s*("[^"\\]*")', original))
    updated = original
    for match, old, new in reversed(list(zip(matches, entries(before), entries(after), strict=True))):
        if (json.loads(match[1]), json.loads(match[2])) != (old["model"], old["effort"]):
            raise ValueError("Cannot locate exact QCD route assignment")
        if old != new:
            updated = updated[:match.start(1)] + json.dumps(new["model"]) + updated[match.end(1):]
    if json.loads(updated) != after:
        raise ValueError("QCD update would change other content")
    return updated


def cross_family_candidates(pairs: list[tuple[str, str]], models: list[dict],
                            plan: str, cli_version: str) -> list[str]:
    """Compare unrepresented Codex families with the original primary route only."""
    current, effort = pairs[0]
    try:
        CODEX["validate_current_model"](current, models, cli_version)
    except ValueError:
        return []  # The same-family selection already reports an invalid baseline.
    represented = {match[2] for model, _ in pairs if (match := CODEX["MODEL_ID"].fullmatch(model))}
    latest = CODEX["latest_compatible_models"](models, plan, cli_version)
    return [model["slug"] for family, model in sorted(latest.items())
            if family not in represented and CODEX["supports_effort"](model, effort)]


def plan_updates(path: Path, catalog: dict, plan: str, cli_version: str,
                 claude: dict, rows: list[dict]) -> tuple[str, str]:
    if path.is_symlink():
        raise ValueError(f"Expected a canonical regular source file: {path}")
    routes = QCD["load_routes"](path)
    original = path.read_text(encoding="utf-8")
    updated = json.loads(original)
    models = CODEX["catalog_models"](catalog)
    CODEX["version"](cli_version)
    report = ["## QCD route candidates", "", "Compatibility: official stable catalogs and Anthropic API effort table only; Claude Code effective effort and account access must be verified.",
              "Evaluation: distinct concrete effective model IDs, same effort/scenarios, at least five samples per route, 100% quality.",
              "Compare complete quota delta, usage proxy, then duration; strict improvement required. No inference requests.", ""]
    for runtime, tasks in routes.items():
        for task, pairs in tasks.items():
            entries = updated["runtimes"][runtime][task]
            for index, (current, effort) in enumerate(pairs):
                label = f"- {runtime}/{task}: `{current}` / `{effort}`"
                targets = []
                try:
                    target = (CODEX["replacement"](current, effort, models, plan, cli_version)
                              if runtime == "codex" else claude_replacement(current, effort, claude))
                    if target != current:
                        targets.append(target)
                except ValueError as error:
                    report.append(f"{label}: {error}")
                if runtime == "codex" and index == 0:
                    targets.extend(cross_family_candidates(pairs, models, plan, cli_version))
                qualified = []
                for target in targets:
                    proposal = f"{label} → `{target}`"
                    if any(entry["model"] == target and entry["effort"] == effort for entry in entries):
                        report.append(f"{proposal}: duplicate route; unchanged")
                        continue
                    result = evaluate(rows, runtime, task, current, target, effort)
                    if result is None:
                        report.append(f"{proposal}: evaluation pending or gate not met")
                        continue
                    metric = result["metric"]
                    baseline, candidate = result["baseline"], result["candidate"]
                    report.append(f"{proposal}: verified `{baseline['model']}` vs `{candidate['model']}`; "
                                  f"{result['scenario_count']} paired samples, 100% quality, "
                                  f"{metric} {baseline[metric]} → {candidate[metric]}")
                    qualified.append(target)
                if len(qualified) == 1:
                    entries[index]["model"] = qualified[0]
                elif len(qualified) > 1:
                    report.append(f"{label}: multiple qualified candidates; unchanged")
    if updated == json.loads(original):
        report.append("\nNo evaluated route changes.")
        return original, "\n".join(report) + "\n"
    return render_routes(original, json.loads(original), updated), "\n".join(report) + "\n"


def export_cohort(rows: list[dict], cohort: str) -> str:
    """Export only comparison fields; replace local cohort/scenario identifiers."""
    scenarios = {}
    exported = []
    for row in rows:
        if row.get("cohort_id") != cohort:
            continue
        runtime = row.get("runtime")
        scenario = row.get("scenario_id")
        if (runtime not in QCD["RUNTIMES"] or row.get("task_class") not in QCD["TASK_CLASSES"]
                or not isinstance(scenario, str) or not scenario or not valid_metrics(row)
                or row.get("schema_version") != 1
                or type(row.get("quality_pass")) is not bool or type(row.get("effective_verified")) is not bool):
            raise ValueError("Invalid observation in selected cohort")
        pattern = CODEX["MODEL_ID"] if runtime == "codex" else CLAUDE_ID
        for key in ("requested_model", "effective_model"):
            value = row.get(key)
            if value is None and key == "effective_model":
                continue
            if not isinstance(value, str) or not (pattern.fullmatch(value) or
                    (runtime == "claude" and key == "requested_model" and value in ("opus", "sonnet"))):
                raise ValueError("Expected concrete model IDs (alias permitted only for the requested baseline)")
        for key in ("requested_effort", "effective_effort"):
            if row.get(key) not in EFFORTS and not (key == "effective_effort" and row.get(key) is None):
                raise ValueError("Unsupported effort in selected cohort")
        timestamp = datetime.fromisoformat(row["timestamp"])
        if timestamp.tzinfo is None:
            raise ValueError("Missing time zone in selected cohort")
        fields = ("schema_version", "runtime", "task_class", "requested_model", "requested_effort",
                  "effective_model", "effective_effort", "effective_verified", "quality_pass",
                  "quota_delta", "duration_ms", "input_tokens", "cached_input_tokens", "output_tokens")
        entry = {key: row[key] for key in fields if key in row}
        entry.update(timestamp=timestamp.isoformat(), cohort_id="submitted",
                     scenario_id=str(scenarios.setdefault(scenario, len(scenarios))))
        exported.append(json.dumps(entry, separators=(",", ":"), allow_nan=False))
    if not exported:
        raise ValueError("No observations in selected cohort")
    payload = "\n".join(exported) + "\n"
    if len(payload) > 65535:
        raise ValueError("Cohort exceeds workflow_dispatch input size; evaluate locally")
    return payload


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--plan")
    parser.add_argument("--observations", type=Path, help="Verified paired QCD JSONL; no input means preview only")
    parser.add_argument("--export-cohort", help="Print only comparison fields from one local cohort")
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--codex-settings", action="store_true", help="Also prepare the existing Codex settings update")
    args = parser.parse_args(argv)
    if args.observations and not args.observations.is_file():
        parser.error("--observations must be an existing JSONL file")
    rows = QCD["read_observations"](args.observations) if args.observations else []
    if args.export_cohort:
        if not args.observations or args.write or args.codex_settings:
            parser.error("--export-cohort requires --observations and does not write settings")
        print(export_cohort(rows, args.export_cohort), end="")
        return 0
    if not args.plan:
        parser.error("--plan is required for candidate discovery")
    catalog, cli_version, codex_source = CODEX["fetch_catalog"]()
    claude, claude_source, effort_source = fetch_claude_candidates()
    path = args.repo / "common/qcd/routes.json"
    updated, report = plan_updates(path, catalog, args.plan, cli_version, claude, rows)
    print(f"Codex: {codex_source} (CLI {cli_version}, plan {args.plan})\nClaude: {claude_source}\nAnthropic API effort: {effort_source or 'unavailable'}\n\n{report}", end="")
    updates = CODEX["plan_updates"](args.repo, catalog, args.plan, cli_version) if args.codex_settings else {}
    if args.codex_settings:
        print("\n## Codex settings (#541)\n")
        print(CODEX["render_report"](args.repo, updates, catalog, args.plan, cli_version, codex_source), end="")
    if updated != path.read_text(encoding="utf-8"):
        updates[path] = updated
    if args.write:
        for file, content in updates.items():
            file.write_text(content, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
