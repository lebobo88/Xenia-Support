"""Plugin packaging: manifest, marketplace, hooks, tool names and dispatch names.

Hermetic, except the install test, which runs the `claude` CLI against a
temporary CLAUDE_CONFIG_DIR and skips when it cannot.
"""
import json
import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / ".claude-plugin" / "plugin.json"
MARKETPLACE = REPO / ".claude-plugin" / "marketplace.json"
AGENTS = REPO / ".claude" / "agents"
COMMANDS = REPO / ".claude" / "commands"
CATALOG = Path(__file__).parent / "fixtures" / "gateway_tools.json"
PREFIXES = ("mcp__hydra_gateway__", "mcp__plugin_hydra_hydra_gateway__")
STAGES = ["post-output-sla-stamp", "pre-dispatch-budget", "pre-response-redaction",
          "pre-tool-privilege"]
# The install test copies only what a plugin ships.
SURFACE = (".claude-plugin", ".claude/agents", ".claude/commands", ".claude/skills",
           ".claude/hooks", "hooks")


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def relative(paths, base=REPO):
    return sorted(path.relative_to(base).as_posix() for path in paths)


def agent_files():
    return sorted(AGENTS.rglob("*.md"))


def declared(value):
    return value if isinstance(value, list) else [value]


def test_manifest_identity_and_paths_exist():
    manifest = load(MANIFEST)
    version = re.search(r"^version:\s*(\S+)",
                        (REPO / "squad.yaml").read_text(encoding="utf-8"), re.MULTILINE)
    assert manifest["name"] == "xenia"
    assert manifest["version"] == version.group(1)
    assert manifest["description"]
    assert manifest["author"] == {"name": "lebobo88"}
    for key in ("agents", "commands", "skills", "hooks"):
        for entry in declared(manifest[key]):
            assert entry.startswith("./"), entry
            assert (REPO / entry).exists(), "%s: %s does not exist" % (key, entry)


def test_every_agent_is_listed_and_every_listing_exists():
    listed = sorted(entry[2:] for entry in load(MANIFEST)["agents"])
    assert agent_files(), "no agent files found"
    assert listed == relative(agent_files())


def hook_commands():
    hooks = load(REPO / "hooks" / "hooks.json")["hooks"]
    return [(event, hook["command"]) for event, groups in hooks.items()
            for group in groups for hook in group["hooks"]]


def test_hook_commands_use_the_launcher_once_per_stage():
    assert not (REPO / "hooks.json").exists(), "the root hooks.json must be gone"
    launcher = re.compile(r'python "\$\{CLAUDE_PLUGIN_ROOT\}/\.claude/hooks/run-hook\.py" ([a-z-]+)')
    stages = []
    for event, command in hook_commands():
        if event == "SessionStart" and command.startswith("echo "):
            continue
        match = launcher.fullmatch(command)
        assert match, "%s: not a launcher command: %s" % (event, command)
        stages.append(match.group(1))
    assert sorted(stages) == STAGES


def test_hook_commands_hold_no_machine_or_relative_path():
    for event, command in hook_commands():
        assert not re.search(r"(?<![A-Za-z])[A-Za-z]:[\\/]", command), "drive letter: " + command
        assert not re.search(r"""(^|[\s"'=])(/|\\\\|~)""", command), "absolute path: " + command
        assert not re.search(r"""(^|[\s"'=])(\.[\\/])?\.claude[\\/]""", command), \
            "relative .claude path: " + command


def frontmatter_tools(path):
    """MCP names in the `tools:` and `disallowedTools:` lists of one agent."""
    front = path.read_text(encoding="utf-8").split("---", 2)[1]
    lists, current = {"tools": [], "disallowedTools": []}, None
    for line in front.splitlines():
        if line and not line[0].isspace():
            key, _, rest = line.partition(":")
            current = lists.get(key)
            assert current is None or not rest.strip(), "inline list is not supported: " + line
        elif current is not None and line.strip().startswith("- "):
            current.append(line.strip()[2:].strip().strip("\"'"))
    assert lists["tools"], "no tools list in %s" % path.name
    return {key: [n for n in names if n.startswith("mcp__")] for key, names in lists.items()}


def test_every_gateway_tool_is_real_and_listed_under_both_prefixes():
    catalog = set(load(CATALOG)["tools"])
    problems, seen = [], 0
    for path in agent_files():
        for key, names in frontmatter_tools(path).items():
            suffixes = set()
            for name in names:
                prefix = next((p for p in PREFIXES if name.startswith(p)), None)
                if prefix is None:
                    problems.append("%s %s: not a gateway name: %s" % (path.name, key, name))
                    continue
                suffixes.add(name[len(prefix):])
            for suffix in sorted(suffixes):
                seen += 1
                if suffix not in catalog:
                    problems.append("%s %s: not in the catalog: %s" % (path.name, key, suffix))
                problems += ["%s %s: missing %s%s" % (path.name, key, p, suffix)
                             for p in PREFIXES if p + suffix not in names]
    assert seen, "no gateway tools found"
    assert not problems, "\n".join(problems)


def test_every_subagent_type_is_qualified():
    heads = {path.stem for path in agent_files()}
    found, bad = 0, []
    for path in sorted(COMMANDS.rglob("*.md")) + agent_files():
        text = path.read_text(encoding="utf-8")
        for value in re.findall(r"""subagent_type["']?\s*[:=]\s*["'`]?([\w:-]+)""", text):
            found += 1
            namespace, _, head = value.partition(":")
            if namespace != "xenia" or head not in heads:
                bad.append("%s: %s" % (path.name, value))
    assert found, "no subagent_type found"
    assert not bad, "\n".join(bad)


def test_squad_command_hint_is_namespaced_with_a_bare_fallback():
    text = (REPO / "squad.yaml").read_text(encoding="utf-8")
    assert re.search(r'^  command_hint: "/xenia:support-ticket"\s*$', text, re.MULTILINE)
    assert re.search(r"^    - /support-ticket\s*$", text, re.MULTILINE)


def test_marketplace_lists_this_repo():
    marketplace = load(MARKETPLACE)
    assert marketplace["name"] == "xenia-local"
    assert [plugin["name"] for plugin in marketplace["plugins"]] == ["xenia"]
    assert (REPO / marketplace["plugins"][0]["source"]).resolve() == REPO


def claude(args, env, cwd):
    try:
        done = subprocess.run([shutil.which("claude"), *args], env=env, cwd=cwd, timeout=90,
                              stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        pytest.skip("NOT RUN: `claude %s` timed out after 90 s" % " ".join(args[:3]))
    assert done.returncode == 0, "claude %s\n%s\n%s" % (" ".join(args), done.stdout, done.stderr)
    return done.stdout


def test_install_from_local_marketplace(tmp_path):
    if not shutil.which("claude"):
        pytest.skip("NOT RUN: the claude CLI is not on PATH")
    source, config, work = tmp_path / "src", tmp_path / "config", tmp_path / "work"
    for part in SURFACE:
        shutil.copytree(REPO / part, source / part,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    config.mkdir()
    work.mkdir()
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(config)}

    claude(["plugin", "marketplace", "add", str(source)], env, work)
    claude(["plugin", "install", "xenia@xenia-local"], env, work)

    records = load(config / "plugins" / "installed_plugins.json")["plugins"]["xenia@xenia-local"]
    installed = Path(records[0]["installPath"])
    assert config.resolve() in installed.resolve().parents, installed
    for folder, pattern in ((".claude/agents", "*.md"), (".claude/commands", "*.md"),
                            (".claude/skills", "SKILL.md")):
        expected = relative((source / folder).rglob(pattern), source)
        assert expected
        assert relative((installed / folder).rglob(pattern), installed) == expected
    assert (installed / "hooks" / "hooks.json").is_file()

    # What the CLI itself reads out of the plugin; it counts commands as skills.
    details = claude(["plugin", "details", "xenia@xenia-local"], env, work)
    skills = len(list((source / ".claude/skills").rglob("SKILL.md")))
    commands = len(list((source / ".claude/commands").rglob("*.md")))
    assert "Agents (%d)" % len(agent_files()) in details, details
    assert "Skills (%d)" % (skills + commands) in details, details
    assert "PreToolUse" in details and "PostToolUse" in details, details
