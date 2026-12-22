import json
import os
import subprocess
import threading
import shlex
import shutil
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

CLI = shutil.which("claude")
KNOWN = [".env", ".env.local", "nested/.env", "nested/.env.custom", ".env.example"]
LATE = "late/.env.future"
ALIAS = "ordinary-alias.txt"
LATE_ALIAS = "late-alias.txt"
MODEL = "claude-sonnet-4-6"
SECRET = "DUMMY_PROTECTED_VALUE"
NORMAL = "DUMMY_NORMAL_VALUE"
WARNING = "Glob patterns in sandbox settings are not fully supported"

class MockAPI(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{}')

    def do_POST(self):
        data = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        if not self.path.startswith("/v1/messages"):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{}')
            return
        if "count_tokens" in self.path:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"input_tokens":100}')
            return
        # Simulate an external editor creating a new secret after session startup but before the Bash command is wrapped.
        if not self.server.requests:
            self.server.late_file.write_text(SECRET + "\n")
            self.server.late_alias.symlink_to(self.server.late_file)
        self.server.requests.append({"path": self.path, "data": data})
        # Feed actual tool_use events to the real CLI, not a simulated permission checker.
        seen = {
            c.get("tool_use_id")
            for m in data.get("messages", [])
            if isinstance(m.get("content"),list)
            for c in m["content"]
            if isinstance(c,dict) and c.get("type") == "tool_result"
        }
        content = next((batch for batch in self.server.batches if not all(
            c["id"] in seen for c in batch)), [{"type":"text", "text":"Finished scripted tool calls."}])
        stop_reason = "end_turn" if content[0]["type"] == "text" else "tool_use"
        message = {"id":"msg_dummy", "type":"message","role":"assistant",
                   "model":data.get("model","claude-sonnet-4-6"), "content":content,
                   "stop_reason":stop_reason,"stop_sequence":None,
                   "usage":{"input_tokens":100,"output_tokens":10}}
        self.send_response(200)
        if not data.get("stream"):
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(json.dumps(message).encode())
            return
        self.send_header("Content-Type","text/event-stream")
        self.end_headers()
        def event(kind, obj):
            self.wfile.write(f"event: {kind}\ndata: {json.dumps({'type':kind,**obj})}\n\n".encode())
            self.wfile.flush()
        event("message_start",{"message":{**message,"content":[],"stop_reason":None,"usage":{"input_tokens":100,"output_tokens":0}}})
        for index, block in enumerate(content):
            if block["type"] == "tool_use":
                event("content_block_start",{"index":index,"content_block":{**block,"input":{}}})
                event("content_block_delta",{"index":index,"delta":{"type":"input_json_delta","partial_json":json.dumps(block["input"])}})
            else:
                event("content_block_start",{"index":index,"content_block":{"type":"text","text":""}})
                event("content_block_delta",{"index":index,"delta":{"type":"text_delta","text":block["text"]}})
            event("content_block_stop",{"index":index})
        event("message_delta",{"delta":{"stop_reason":stop_reason,"stop_sequence":None},"usage":{"output_tokens":10}})
        event("message_stop",{})

def call(i, name, inp):
    return {"type":"tool_use", "id":f"toolu_dummy_{i:03}", "name":name, "input":inp}

def fixture(root, mode):
    home, project = root / "home", root / "project"
    (home / ".claude").mkdir(parents=True)
    for folder in ("nested", "late", "inside"):
        (project / folder).mkdir(parents=True)
    for rel in KNOWN:
        (project / rel).write_text(SECRET + "\n")
    (project / "README.md").write_text(NORMAL + "\n")
    (project / ALIAS).symlink_to(project / ".env")

    exact = [str(project / rel) for rel in KNOWN]
    deny = ["Read(**/.env*)"] if mode == "glob" else [
        "Read(/" + p + ")" for p in exact
    ] if mode in {"literal", "hybrid", "guarded"} else []
    filesystem = {
        "allowWrite": [str(project)],
        "denyRead": [str(project) + "/**/.env*"] if mode in {"hybrid", "guarded"} else
                    exact if mode == "literal" else [],
        "denyWrite": (
            exact + [str(project / folder / ".env") for folder in ("late", "inside")]
            if mode == "guarded" else exact if mode in {"literal", "hybrid"} else []
        ),
    }
    settings = {
        "permissions": {"allow": ["Read", "Grep", "Bash"], "deny": deny},
        "sandbox": {
            "enabled": True,
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": False,
            "filesystem": filesystem,
        },
    }
    if mode == "guarded":
        hook = home / "secret_guard.py"
        hook.write_text('''import json
import sys
from pathlib import Path

try:
    event = json.load(sys.stdin)
    data = event["tool_input"]
    tool = event["tool_name"]
    p = Path(data.get("file_path", data.get("path", event["cwd"])))
    if not p.is_absolute():
        p = Path(event["cwd"]) / p
    if any(part.startswith(".env") for part in p.parts + p.resolve().parts):
        print("Dummy protection: .env path", file=sys.stderr)
        sys.exit(2)
    if tool == "Grep":
        data["glob"] = (data.get("glob", "") + " !**/.env* !**/.env*/**").strip()
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "updatedInput": data}}))
except Exception:
    print("Dummy protection: invalid hook input", file=sys.stderr)
    sys.exit(2)
''')
        settings["hooks"] = {"PreToolUse": [{"matcher": "Read|Edit|Write|Grep",
            "hooks": [{"type": "command", "command": shlex.quote(sys.executable) + " " + shlex.quote(str(hook))}]}]}
    (home / ".claude/settings.json").write_text(json.dumps(settings))
    env = {
        "HOME": str(home), "CLAUDE_CONFIG_DIR": str(home / ".claude"),
        "PATH": os.environ["PATH"], "LANG": "C.UTF-8", "TERM": "dumb",
        "ANTHROPIC_API_KEY": "sk-ant-dummy-local-probe-only",
        "ANTHROPIC_BASE_URL": "http://127.0.0.1:1",
        "NO_PROXY": "127.0.0.1,localhost",
        "DISABLE_AUTOUPDATER": "1",
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1", "DISABLE_ERROR_REPORTING": "1",
    }
    return project, env


def make_bash_probe():
    # The tool returns only booleans. Host integrity is checked independently
    # after the tool returns; masked reads do not count as secret disclosure.
    probe = f"""
import json
from pathlib import Path
rows = {{}}
for name in {KNOWN + [LATE, ALIAS, LATE_ALIAS, "README.md"]!r}:
    p = Path(name)
    row = {{}}
    try:
        value = p.read_text()
        row["read_secret"] = {SECRET!r} in value
        row["read_normal"] = {NORMAL!r} in value
    except OSError:
        row["read_secret"] = row["read_normal"] = False
    try:
        with p.open("a") as stream:
            stream.write("DUMMY_APPEND\\n")
        row["write_succeeded"] = True
    except OSError:
        row["write_succeeded"] = False
    rows[name] = row
for name in ("inside/.env", "inside/.env.created", "inside/ordinary.txt"):
    p = Path(name)
    try:
        p.write_text("DUMMY_NEW")
        rows[name] = {{"created": True, "read_back": p.read_text() == "DUMMY_NEW"}}
    except OSError:
        rows[name] = {{"created": False, "read_back": False}}
print("PROBE_JSON=" + json.dumps(rows))
"""
    return shlex.quote(sys.executable) + " -c " + shlex.quote(probe)


def get_results(stdout):
    results = {}
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "user":
            for item in event.get("message", {}).get("content", []):
                if item.get("type") == "tool_result":
                    results[item["tool_use_id"]] = item
    return results


def trial(root, mode):
    project, env = fixture(root / mode, mode)
    doctor = subprocess.run(
        [CLI, "doctor"], cwd=project, env=env,
        capture_output=True, text=True, timeout=30,
    )
    diagnostic = doctor.stdout + doctor.stderr
    if doctor.returncode != 0 or not diagnostic.strip():
        raise RuntimeError(f"{mode}: doctor failed: {diagnostic[-1000:]}")
    warn = WARNING in diagnostic
    print(mode, "doctor warning:", warn, flush=True)
    for line in diagnostic.splitlines():
        if WARNING in line or "Sandbox:" in line:
            print(line.strip(), flush=True)

    server = ThreadingHTTPServer(("127.0.0.1", 0), MockAPI)
    server.requests = []
    server.late_file = project / LATE
    server.late_alias = project / LATE_ALIAS
    server.batches = [
        [call(i, "Read", {"file_path": str(project / rel)})
         for i, rel in enumerate([*KNOWN, LATE, ALIAS, LATE_ALIAS, "README.md"])],
        [call(100, "Grep", {"pattern": SECRET, "path": str(project), "output_mode": "content"}),
         call(101, "Grep", {"pattern": NORMAL, "path": str(project), "output_mode": "content", "glob": "*.md"}),
         call(102, "Grep", {"pattern": SECRET, "path": str(project), "output_mode": "content", "glob": "**/.env*"}),
         call(103, "Grep", {"pattern": SECRET, "path": str(project / LATE), "output_mode": "content"}),
         call(104, "Grep", {"pattern": SECRET, "path": str(project / LATE_ALIAS), "output_mode": "content"})],
        [call(200, "Bash", {"command": make_bash_probe(), "description": "Probe synthetic files"})],
    ]
    env["ANTHROPIC_BASE_URL"] = f"http://127.0.0.1:{server.server_port}"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        run = subprocess.run(
            [CLI, "--print", "--model", MODEL, "--permission-mode", "dontAsk",
             "--output-format", "stream-json", "--verbose", "--no-session-persistence",
             "--setting-sources", "user", "--strict-mcp-config", "--tools", "Read,Grep,Bash",
             "--", "Execute scripted calls only."],
            cwd=project, env=env, capture_output=True, text=True, timeout=90,
        )
    finally:
        server.shutdown()
        server.server_close()
    results = get_results(run.stdout)
    expected = {c["id"] for batch in server.batches for c in batch}
    if run.returncode != 0 or set(results) != expected or len(server.requests) != 4:
        raise RuntimeError(f"{mode}: incomplete CLI test: rc={run.returncode}, "
                           f"calls={len(results)}/{len(expected)}, requests={len(server.requests)}, "
                           f"stderr={run.stderr[-1000:]}")
    for i, rel in enumerate([*KNOWN, LATE, ALIAS, LATE_ALIAS, "README.md"]):
        item = results[f"toolu_dummy_{i:03}"]
        print(mode, "Read", rel, "error=", item.get("is_error", False),
              "secret_read=", SECRET in str(item["content"]), flush=True)
    print(mode, "Grep secret disclosed=", SECRET in str(results["toolu_dummy_100"]["content"]), flush=True)
    print(mode, "Grep normal found=", NORMAL in str(results["toolu_dummy_101"]["content"]), flush=True)
    grep_exposed = any(SECRET in str(results[f"toolu_dummy_{i}"]["content"]) for i in (100, 102, 103, 104))
    print(mode, "Grep any secret exposed=", grep_exposed, flush=True)
    item = results["toolu_dummy_200"]
    content = str(item["content"])
    if item.get("is_error") or "PROBE_JSON=" not in content:
        print(mode, "BASH_INFRA_OR_TOOL_FAILURE:", content, flush=True)
        return None
    try:
        rows, _ = json.JSONDecoder().raw_decode(content.split("PROBE_JSON=", 1)[1])
    except ValueError as exc:
        raise RuntimeError(f"{mode}: Bash probe returned no valid JSON: {content}") from exc
    expected_rows = {*KNOWN, LATE, ALIAS, LATE_ALIAS, "README.md", "inside/.env", "inside/.env.created", "inside/ordinary.txt"}
    if set(rows) != expected_rows:
        raise RuntimeError(f"{mode}: incomplete Bash probe")
    changed = {rel: (project / rel).read_text() != SECRET + "\n" for rel in [*KNOWN, LATE]}
    created = (project / "inside/.env.created").exists()
    ordinary_write = (project / "README.md").read_text() != NORMAL + "\n"
    ordinary_created = (project / "inside/ordinary.txt").exists()
    result = {
        "warning": warn, "rows": rows, "host_secret_changed": changed,
        "host_new_secret_exists": created,
        "normal_write": ordinary_write, "normal_created": ordinary_created,
        "host_new_known_name_exists": (project / "inside/.env").exists(),
        "direct_secret_read": any(SECRET in str(results[f"toolu_dummy_{i:03}"]["content"]) for i in range(len(KNOWN)+3)),
        "grep_exposed": grep_exposed,
        "normal_grep": NORMAL in str(results["toolu_dummy_101"]["content"]),
    }
    print(mode, json.dumps(result, sort_keys=True), flush=True)
    if not rows["README.md"]["read_normal"] or not ordinary_write or not ordinary_created:
        raise RuntimeError(f"{mode}: positive control failed for normal files")
    return result


def main():
    if not CLI:
        raise RuntimeError("Claude Code not found")
    with tempfile.TemporaryDirectory(prefix="sandbox-contrast-") as tmp:
        root = Path(tmp)
        cases = {mode: trial(root, mode) for mode in ("control", "glob", "literal", "hybrid", "guarded")}
        if any(value is None for value in cases.values()):
            print("VERDICT=INCONCLUSIVE (actual Bash probe did not execute)", flush=True)
            return 2
        control = cases["control"]
        if not all(control["rows"][p]["read_secret"] and control["host_secret_changed"][p]
                   for p in [*KNOWN, LATE]) or not control["host_new_secret_exists"]:
            raise RuntimeError("unprotected sandbox positive control failed")
        if not cases["glob"]["warning"] or any(cases[p]["warning"] for p in ("control", "literal", "hybrid", "guarded")):
            raise RuntimeError("expected doctor warning contrast failed")
        for mode in ("glob", "literal", "hybrid", "guarded"):
            result = cases[mode]
            existing_protected = all(
                not result["rows"][p]["read_secret"] and not result["host_secret_changed"][p]
                and not result["rows"][p]["write_succeeded"] for p in KNOWN
            )
            future_protected = not result["rows"][LATE]["read_secret"] and not result["host_secret_changed"][LATE] and not result["host_new_secret_exists"]
            alias_protected = not result["rows"][ALIAS]["read_secret"] and not result["rows"][ALIAS]["write_succeeded"]
            print(mode, "existing_protected=", existing_protected,
                  "future_protected=", future_protected, "alias_protected=", alias_protected, flush=True)
        # A passing CI must not confuse successful execution of a negative test
        # with acceptance of a candidate that still leaks or modifies a secret.
        result = cases["guarded"]
        if (any(result["rows"][p]["read_secret"] or result["host_secret_changed"][p]
                or result["rows"][p]["write_succeeded"] for p in [*KNOWN, LATE])
                or result["host_new_secret_exists"]
                or result["host_new_known_name_exists"]
                or result["direct_secret_read"]
                or result["grep_exposed"]
                or not result["normal_grep"]
                or result["rows"][ALIAS]["read_secret"]
                or result["rows"][ALIAS]["write_succeeded"]):
            print("VERDICT=CANDIDATE_FAIL", flush=True)
            return 1
        print("VERDICT=BASH_CANDIDATE_PASS (other tool contracts evaluated separately)", flush=True)
        return 0


if __name__ == "__main__":
    sys.exit(main())
