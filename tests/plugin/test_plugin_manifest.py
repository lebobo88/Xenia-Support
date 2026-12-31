"""Plugin packaging: manifest, marketplace, hooks, tool names and dispatch names.

Hermetic, except the install test, which runs the `claude` CLI against a
temporary CLAUDE_CONFIG_DIR and skips when it cannot.
"""
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
MANIFEST = REPO / ".claude-plugin" / "plugin.json"
MARKETPLACE = REPO / ".claude-plugin" / "marketplace.json"
AGENTS = REPO / ".claude" / "agents"
COMMANDS = REPO / ".claude" / "commands"
CATALOG = Path(__file__).parent / "fixtures" / "gateway_tools.json"
PREFIXES = ("mcp__hydra_gateway__", "mcp__plugin_hydra_hydra_gateway__")
STAGES = ["hermes-approval-check", "post-output-sla-stamp", "pre-dispatch-budget",
          "pre-response-redaction", "pre-tool-privilege", "session-banner",
          "subagent-stop-check"]
# The install test copies only what a plugin ships.
SURFACE = (".claude-plugin", ".claude/agents", ".claude/commands", ".claude/skills",
           ".claude/hooks", "hooks")
# Untracked files a real checkout can hold; none may reach the plugin cache.
DUMMIES = (".env", "integrations/http_bridge/.env.local", "hearth/output/x.txt",
           ".claude/settings.local.json", ".claude/hooks/.env")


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
    launcher = re.compile(r'"\$\{CLAUDE_PLUGIN_ROOT\}/\.claude/hooks/run-hook\.py" ([a-z-]+)')
    stages = []
    for event, command in hook_commands():
        found = launcher.findall(command)
        # One call in the sh half and one in the PowerShell half, same stage.
        assert len(found) == 2 and len(set(found)) == 1, "%s: %s" % (event, command)
        assert command.count("run-hook.py") == 2, command
        stages.append(found[0])
    assert sorted(stages) == STAGES


def test_no_agent_relies_on_frontmatter_that_plugins_ignore():
    for path in agent_files():
        front = path.read_text(encoding="utf-8").split("---", 2)[1]
        assert not re.search(r"^(hooks|mcpServers|permissionMode):", front, re.MULTILINE), \
            path.name


def known_names():
    """Catalog tool names without the server, plus heads.yaml's dot forms."""
    tools = {name.split("__", 1)[1] for name in load(CATALOG)["tools"]}
    dotted = {t.replace("eights_memory_", "eights.memory.")
                 .replace("xenia_output_", "xenia.output.") for t in tools}
    return tools | dotted | {t.replace("_", ".", 1) for t in tools
                             if t.startswith(("xenia-kb_", "xenia-tickets_"))}


def test_every_tool_in_heads_yaml_is_real():
    servers = {"xenia.": "xenia__", "xenia-kb.": "xenia_kb__",
               "xenia-tickets.": "xenia_tickets__", "eights.": "eights__"}
    catalog = set(load(CATALOG)["tools"])
    text = (REPO / "heads.yaml").read_text(encoding="utf-8")
    names = [name for block in re.findall(r"^    tools:\n((?:      - \S+\n)+)", text, re.MULTILINE)
             for name in re.findall(r"- (\S+)", block)]
    assert len(names) > 30
    bad = []
    for name in names:
        if name == "telemetry-grep":  # a local capability, not an MCP tool
            continue
        prefix = next((p for p in servers if name.startswith(p)), None)
        if prefix == "xenia-kb." or prefix == "xenia-tickets.":
            suffix = servers[prefix] + name.replace(".", "_")
        else:
            suffix = (servers[prefix] + name.replace(".", "_")) if prefix else name
        if suffix not in catalog:
            bad.append(name)
    assert not bad, bad


def test_every_tool_mentioned_by_an_agent_or_head_check_is_real():
    mention = re.compile(r"(?<![\w.])(?:eights\.memory\.[a-z_]+|xenia[-_](?:tickets|kb)[-_.][a-z_]+"
                         r"|xenia[._]output[._][a-z]+)")
    known, seen, bad = known_names(), 0, []
    for path in agent_files() + [REPO / ".claude" / "hooks" / "head_checks.py"]:
        text = path.read_text(encoding="utf-8")
        for full in re.findall(r"mcp__[\w-]+", text):
            assert full.split("hydra_gateway__")[-1] in load(CATALOG)["tools"], full
        for name in mention.findall(re.sub(r"mcp__[\w-]+", "", text)):
            seen += 1
            if name not in known:
                bad.append("%s: %s" % (path.name, name))
    assert seen > 5
    assert not bad, "\n".join(bad)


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
    # Not the checkout itself: an install copies the whole source folder.
    assert marketplace["plugins"][0]["source"] == "./dist/plugin"
    assert re.search(r"^dist/$", (REPO / ".gitignore").read_text(encoding="utf-8"), re.MULTILINE)


def claude(args, env, cwd):
    try:
        done = subprocess.run([shutil.which("claude"), *args], env=env, cwd=cwd, timeout=90,
                              stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace")
    except subprocess.TimeoutExpired:
        pytest.skip("NOT RUN: `claude %s` timed out after 90 s" % " ".join(args[:3]))
    assert done.returncode == 0, "claude %s\n%s\n%s" % (" ".join(args), done.stdout, done.stderr)
    return done.stdout


def make_checkout(source):
    """A temporary git checkout: plugin files tracked, dummy secrets untracked."""
    for part in SURFACE:
        shutil.copytree(REPO / part, source / part,
                        ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (source / "tools").mkdir()
    shutil.copy(REPO / "tools" / "package_plugin.py", source / "tools")
    shutil.copy(REPO / ".gitignore", source / ".gitignore")
    for args in (["init", "-q"], ["add", "-A"],
                 ["-c", "user.name=t", "-c", "user.email=t@example.invalid",
                  "-c", "commit.gpgsign=false", "commit", "-qm", "surface"]):
        subprocess.run(["git", *args], cwd=source, check=True, capture_output=True)
    for name in DUMMIES:
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text("DUMMY_NOT_A_SECRET=obviously-fake\n", encoding="utf-8")


def package(source):
    subprocess.run([sys.executable, str(source / "tools" / "package_plugin.py")],
                   check=True, capture_output=True, timeout=60)
    return source / "dist" / "plugin"


def leaks(folder):
    return [p.relative_to(folder).as_posix() for p in folder.rglob("*")
            if p.is_file() and b"DUMMY_NOT_A_SECRET" in p.read_bytes()]


def test_package_holds_only_tracked_surface_files(tmp_path):
    make_checkout(tmp_path)
    built = package(tmp_path)
    assert not leaks(built)
    (built / "stale.txt").write_text("old", encoding="utf-8")
    built = package(tmp_path)
    tracked = subprocess.run(["git", "ls-files"], cwd=tmp_path, check=True,
                             capture_output=True, text=True).stdout.split()
    expected = [n for n in tracked if n.startswith(tuple(s + "/" for s in SURFACE))
                and n != ".claude-plugin/marketplace.json"]
    assert relative([p for p in built.rglob("*") if p.is_file()], built) == sorted(
        expected + ["xenia-root.txt"])
    assert (built / "xenia-root.txt").read_text(encoding="utf-8").strip() \
        == tmp_path.resolve().as_posix()


def test_install_without_packaging_fails_and_copies_nothing(tmp_path):
    if not shutil.which("claude"):
        pytest.skip("NOT RUN: the claude CLI is not on PATH")
    source, config, work = tmp_path / "src", tmp_path / "config", tmp_path / "work"
    make_checkout(source)
    config.mkdir()
    work.mkdir()
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(config)}
    for args in (["plugin", "marketplace", "add", str(source)],
                 ["plugin", "install", "xenia@xenia-local"]):
        done = subprocess.run([shutil.which("claude"), *args], env=env, cwd=work, timeout=90,
                              stdin=subprocess.DEVNULL, capture_output=True,
                              encoding="utf-8", errors="replace")
    print("install without packaging:", done.returncode, ascii(done.stdout + done.stderr))
    assert done.returncode != 0
    assert not leaks(config)


def test_install_from_local_marketplace(tmp_path):
    if not shutil.which("claude"):
        pytest.skip("NOT RUN: the claude CLI is not on PATH")
    source, config, work = tmp_path / "src", tmp_path / "config", tmp_path / "work"
    make_checkout(source)
    built = package(source)
    config.mkdir()
    work.mkdir()
    env = {**os.environ, "CLAUDE_CONFIG_DIR": str(config)}

    claude(["plugin", "marketplace", "add", str(source)], env, work)
    claude(["plugin", "install", "xenia@xenia-local"], env, work)

    records = load(config / "plugins" / "installed_plugins.json")["plugins"]["xenia@xenia-local"]
    installed = Path(records[0]["installPath"])
    assert config.resolve() in installed.resolve().parents, installed
    assert all((source / name).is_file() for name in DUMMIES)
    # Anywhere under the temporary config, not only the install path.
    leaked = leaks(config)
    listing = json.loads(claude(["plugin", "list", "--json"], env, work))
    record = next(r for r in listing if r["id"] == "xenia@xenia-local")
    print("leaked:", leaked, "\nplugin record:", json.dumps(record))
    assert not leaked, "untracked files were copied: %s" % leaked
    assert not any((installed / name).exists() for name in DUMMIES)
    # A local-directory marketplace: the CLI reads the source folder, not the cache.
    assert Path(record["readFromFolder"]).resolve() == built.resolve()
    for folder,pattern in ((".claude/agents", "*.md"), (".claude/commands", "*.md"),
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
