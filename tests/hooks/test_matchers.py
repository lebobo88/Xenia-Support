"""The anchored matchers documented in integrations/hooks.md."""
import json
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
NAMES = json.loads((Path(__file__).parent / "fixtures" / "capability_names.json")
                   .read_text(encoding="utf-8"))
DOC = (REPO / "integrations" / "hooks.md").read_text(encoding="utf-8")


def documented(marker):
    blocks = re.findall(r"<!-- %s -->\n```[a-z]*\n([^\n]+)\n```" % marker, DOC)
    assert len(blocks) == 1, "one fenced block after the %s marker" % marker
    assert blocks[0].startswith("^") and blocks[0].endswith("$")
    return re.compile(blocks[0])


@pytest.mark.parametrize("case", NAMES["positive"], ids=lambda c: c["name"])
def test_privilege_matches_positive(case):
    matcher = documented("privilege-matcher")
    assert matcher.fullmatch(case["name"])
    # A read tool on the same server carries no keyword, so only the server
    # alternatives can fire the caller allow-list for it.
    assert matcher.fullmatch(case["name"][:-len(case["op"])] + "get")


@pytest.mark.parametrize("name", NAMES["negative"])
def test_privilege_matches_negative(name):
    assert documented("privilege-matcher").fullmatch(name)


@pytest.mark.parametrize("name", NAMES["unrelated"])
def test_privilege_ignores_unrelated(name):
    assert not documented("privilege-matcher").search(name)


@pytest.mark.parametrize("name", [
    "Write",
    "mcp__hydra_gateway__xenia__xenia_output_write",
    "mcp__plugin_hydra_hydra_gateway__xenia__xenia_output_write",
    "mcp__plugin_acme-ops_bridge_hydra_gateway__xenia__xenia_output_write",
    "mcp__xenia__xenia_output_write",
])
def test_redaction_matches(name):
    assert documented("redaction-matcher").fullmatch(name)


@pytest.mark.parametrize("name", [
    "Read", "WriteX", "NotebookWrite", "mcp__other__output_write",
    "mcp__hydra_gateway__xenia__xenia_output_write_v2"])
def test_redaction_ignores_others(name):
    assert not documented("redaction-matcher").search(name)
