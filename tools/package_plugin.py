#!/usr/bin/env python3
"""Build the installable plugin in dist/plugin: python tools/package_plugin.py

`claude plugin install` copies the whole marketplace source folder, untracked
files included (.env, .env.local, hearth/output/). The marketplace therefore
points at this folder, which holds only git-tracked files of the plugin
surface. Run it again after changing the plugin.

xenia-root.txt records this checkout, so the hooks keep using its hearth/ when
neither HYDRA_XENIA_ROOT nor XENIA_ROOT is set.
"""
import os
import shutil
import subprocess
import sys
from pathlib import Path

SURFACE = (".claude-plugin/plugin.json", ".claude/agents", ".claude/commands",
           ".claude/skills", ".claude/hooks", "hooks")


def tracked(root):
    listed = subprocess.run(["git", "ls-files", "-z", "--", *SURFACE], cwd=root,
                            check=True, capture_output=True).stdout
    return [name for name in listed.decode("utf-8").split("\0") if name]


def build(root):
    root = Path(root).resolve()
    names = tracked(root)
    if ".claude-plugin/plugin.json" not in names:
        raise SystemExit("package_plugin: %s is not a git checkout of Xenia" % root)
    dist = root / "dist" / "plugin"
    # Never follow a link out of the checkout when clearing the old package.
    if dist.resolve() != dist:
        raise SystemExit("package_plugin: %s is a link; remove it first" % dist)
    if dist.exists():
        shutil.rmtree(dist)
    for name in names:
        source = root / name
        if os.path.islink(source):
            raise SystemExit("package_plugin: %s is a link" % name)
        if source.is_file():  # skips a tracked file deleted in the working tree
            (dist / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, dist / name)
            shutil.copymode(source, dist / name)
    (dist / "xenia-root.txt").write_text(root.as_posix() + "\n", encoding="utf-8")
    return dist


if __name__ == "__main__":
    print("packaged: %s" % build(Path(__file__).resolve().parents[1]))
    sys.exit(0)
