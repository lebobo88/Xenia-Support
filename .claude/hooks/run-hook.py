#!/usr/bin/env python3
"""Cross-platform launcher: python .claude/hooks/run-hook.py <stage>

Scoping comes first. The plugin is enabled in every session, so a stage does
nothing (exit 0, no output, no writes) when the hook input positively shows
that the activity is not Xenia work. Input that cannot be read is not such
proof: the stage then runs and keeps its own posture.

In scope, the launcher runs exactly one script (Windows: <stage>.ps1 through
pwsh, else powershell; otherwise <stage>.sh through bash, else sh; the head
checks are head_checks.py everywhere), forwards stdin byte for byte, relays
stdout and stderr, and propagates the exit code.

When the script cannot be run (unknown stage, missing script or interpreter),
a fail-closed stage exits 2 and a fail-open stage exits 0. An unknown stage
has no posture and exits 2.
"""
import json
import os
import re
import shutil
import subprocess
import sys

BLOCK, ALLOW = 2, 0
STAGES = {
    "pre-tool-privilege": BLOCK,
    "pre-response-redaction": BLOCK,
    "hermes-approval-check": BLOCK,
    "pre-dispatch-budget": ALLOW,
    "post-output-sla-stamp": ALLOW,
    "subagent-stop-check": ALLOW,
    "session-banner": ALLOW,
}
PYTHON_STAGES = ("hermes-approval-check", "subagent-stop-check")
BANNER = "Xenia hearth -- 10 heads + Echo loaded (Xun converts Kan into Dui)"
HOOKS = os.path.dirname(os.path.abspath(__file__))
PACK = os.path.dirname(os.path.dirname(HOOKS))  # .claude/hooks -> pack root
# Written by tools/package_plugin.py: the checkout an installed package came from.
ROOT_RECORD = os.path.join(PACK, "xenia-root.txt")

# Any one MCP prefix may precede the server. The hook scripts stay the authority
# on which tools of the server are capability tools.
TICKET_TOOL = re.compile(r"mcp__(?:.*_)?xenia[-_]tickets__.", re.DOTALL)
OUTPUT_WRITE = re.compile(r"mcp__.*xenia.*output_write\Z", re.DOTALL)


def _recorded_root():
    try:
        with open(ROOT_RECORD, encoding="utf-8") as handle:
            recorded = handle.read().strip()
    except (OSError, ValueError):
        return ""
    return recorded if os.path.isdir(recorded) else ""


def data_root():
    """HYDRA_XENIA_ROOT, XENIA_ROOT, the packaged checkout, then this pack."""
    return (os.environ.get("HYDRA_XENIA_ROOT") or os.environ.get("XENIA_ROOT")
            or _recorded_root() or PACK)


def _under(path, cwd, base):
    """True when path is base or inside it. Unresolvable counts as inside."""
    try:
        path = path.replace("\\", "/")
        if path.startswith("//?/"):
            path = path[4:]
        if not os.path.isabs(path):
            if not isinstance(cwd, str) or not cwd:
                return True
            path = os.path.join(cwd, path)
        # casefold everywhere: a wider scope is the safe side.
        path, base = (os.path.realpath(p).casefold() for p in (path, base))
        return path == base or path.startswith(os.path.join(base, ""))
    except (OSError, ValueError):
        return True


def heads():
    names = set()
    for _folder, _dirs, files in os.walk(os.path.join(PACK, ".claude", "agents")):
        names.update(name[:-3] for name in files if name.endswith(".md"))
    return names


def xenia_head(name, cwd):
    """The head's bare name when `name` means a Xenia head, else None.

    'xenia:<head>' always does. A bare head name does only inside the data root.
    """
    if not isinstance(name, str):
        return None
    if name.startswith("xenia:"):
        bare = name[len("xenia:"):]
        return bare if bare in heads() else None
    if name in heads() and isinstance(cwd, str) and cwd and _under(cwd, cwd, data_root()):
        return name
    return None


def _event(raw):
    try:
        event = json.loads(raw.decode("utf-8-sig"))
    except (ValueError, RecursionError):
        return None
    return event if isinstance(event, dict) else None


def out_of_scope(stage, event):
    """True only when the event shows this is not Xenia work."""
    if event is None:
        return False
    cwd = event.get("cwd")
    if stage == "session-banner":
        return not (isinstance(cwd, str) and cwd and _under(cwd, cwd, data_root()))
    if stage == "subagent-stop-check":
        return xenia_head(event.get("agent_type"), cwd) is None
    tool, tool_input = event.get("tool_name"), event.get("tool_input", {})
    if not isinstance(tool, str) or not tool:
        return False
    if stage == "pre-tool-privilege":
        return not TICKET_TOOL.match(tool.lower())
    if stage == "hermes-approval-check" \
            and xenia_head(event.get("agent_type"), cwd) != "hermes":
        return True
    if not isinstance(tool_input, dict):
        return False
    if stage == "pre-dispatch-budget":
        return xenia_head(tool_input.get("subagent_type"), cwd) is None
    # The write stages: redaction, SLA stamp and the Hermes approval check.
    if tool != "Write":
        return not OUTPUT_WRITE.match(tool)
    path = tool_input.get("file_path", tool_input.get("path"))
    if not isinstance(path, str) or not path:
        return False
    hearth = os.path.join(data_root(), "hearth")
    if stage == "post-output-sla-stamp":
        hearth = os.path.join(hearth, "output")
    return not _under(path, cwd, hearth)


def _command(stage):
    """argv for the one script of this stage, or None when it cannot run."""
    if stage in PYTHON_STAGES:
        script = os.path.join(HOOKS, "head_checks.py")
        if not sys.executable or not os.path.isfile(script):
            return None
        return [sys.executable, "-I", script, stage, data_root()]
    windows = os.name == "nt"
    script = os.path.join(HOOKS, stage + (".ps1" if windows else ".sh"))
    names = ("pwsh", "powershell") if windows else ("bash", "sh")
    exe = next(filter(None, map(shutil.which, names)), None)
    if not exe or not os.path.isfile(script):
        return None
    if windows:
        # Without Bypass a restricted policy exits 1, which does not block.
        return [exe, "-NoProfile", "-NonInteractive",
                "-ExecutionPolicy", "Bypass", "-File", script]
    return [exe, script]


def _child_env():
    # The scripts call Python too: give them the interpreter that works here.
    env = {**os.environ, "XENIA_PYTHON": sys.executable.replace("\\", "/")}
    if not (env.get("HYDRA_XENIA_ROOT") or env.get("XENIA_ROOT")) and _recorded_root():
        env["XENIA_ROOT"] = _recorded_root()
    return env


def _fail(code, reason):
    sys.stderr.write("run-hook: %s\n" % reason)
    return code


def _run(stage):
    raw = sys.stdin.buffer.read()
    event = _event(raw)
    if out_of_scope(stage, event):
        return ALLOW
    if stage == "session-banner":
        if event is not None:
            print(BANNER)
        return ALLOW
    command = _command(stage)
    if command is None:
        return _fail(STAGES[stage], "no script or interpreter for " + stage)
    try:
        done = subprocess.run(command, input=raw, capture_output=True, env=_child_env())
    except OSError:
        return _fail(STAGES[stage], "could not start " + stage)
    sys.stdout.buffer.write(done.stdout)
    sys.stderr.buffer.write(done.stderr)
    if done.returncode < 0:  # killed by a signal
        return _fail(STAGES[stage], stage + " was killed")
    return done.returncode


def main(argv):
    if len(argv) != 1 or argv[0] not in STAGES:
        return _fail(BLOCK, "unknown stage")
    try:
        return _run(argv[0])
    except Exception:  # an unhandled error would exit 1, which does not block
        return _fail(STAGES[argv[0]], "internal error in " + argv[0])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
