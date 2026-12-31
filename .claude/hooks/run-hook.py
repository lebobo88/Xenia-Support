#!/usr/bin/env python3
"""Cross-platform launcher: python .claude/hooks/run-hook.py <stage>

Runs exactly one script for the platform (Windows: <stage>.ps1 through pwsh,
else powershell; otherwise <stage>.sh through bash, else sh), forwards stdin
byte for byte, relays stdout and stderr, and propagates the exit code.

When the script cannot be run (unknown stage, missing script or interpreter),
a fail-closed stage exits 2 and a fail-open stage exits 0. An unknown stage
has no posture and exits 2.
"""
import os
import shutil
import subprocess
import sys

BLOCK, ALLOW = 2, 0
STAGES = {
    "pre-tool-privilege": BLOCK,
    "pre-response-redaction": BLOCK,
    "pre-dispatch-budget": ALLOW,
    "post-output-sla-stamp": ALLOW,
}
HOOKS = os.path.dirname(os.path.abspath(__file__))


def _command(stage):
    """argv for the one script of this platform, or None when it cannot run."""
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


def _fail(code, reason):
    sys.stderr.write("run-hook: %s\n" % reason)
    return code


def main(argv):
    if len(argv) != 1 or argv[0] not in STAGES:
        return _fail(BLOCK, "unknown stage")
    stage = argv[0]
    command = _command(stage)
    if command is None:
        return _fail(STAGES[stage], "no script or interpreter for " + stage)
    try:
        done = subprocess.run(command, input=sys.stdin.buffer.read(), capture_output=True)
    except OSError:
        return _fail(STAGES[stage], "could not start " + stage)
    sys.stdout.buffer.write(done.stdout)
    sys.stderr.buffer.write(done.stderr)
    if done.returncode < 0:  # killed by a signal
        return _fail(STAGES[stage], stage + " was killed")
    return done.returncode


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
