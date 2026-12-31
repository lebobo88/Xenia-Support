"""pre-dispatch-budget: per-session ceiling of 8, fail-open, both flavours."""
import json

STAGE = "pre-dispatch-budget"


def dispatch(stage, session="s1", **kwargs):
    return stage.run("Task", {"prompt": "go"}, session_id=session, **kwargs)


def counter(stage, run_id="s1"):
    path = stage.root / "hearth" / "progress" / (".budget-%s.json" % run_id)
    return json.loads(path.read_text(encoding="utf-8"))


def test_ninth_dispatch_blocks(stage):
    codes = [dispatch(stage).returncode for _ in range(8)]
    assert codes == [0] * 8
    ninth = dispatch(stage)
    assert (ninth.returncode, ninth.stdout) == (2, b""), ninth.stderr
    assert b"ceiling 8 reached" in ninth.stderr
    state = counter(stage)
    assert set(state) == {"run_id", "command", "ceiling", "count", "terminal", "last_ts"}
    assert (state["run_id"], state["command"], state["ceiling"], state["count"],
            state["terminal"]) == ("s1", "unknown", 8, 8, False)
    other = dispatch(stage, session="s2")
    assert (other.returncode, other.stdout) == (0, b""), other.stderr
    assert counter(stage, "s2")["count"] == 1


def test_terminal_state_blocks(stage):
    assert dispatch(stage).returncode == 0
    state = dict(counter(stage), terminal=True)
    (stage.root / "hearth" / "progress" / ".budget-s1.json").write_text(
        json.dumps(state), encoding="utf-8")
    result = dispatch(stage)
    assert result.returncode == 2, result.stderr
    assert b"terminal state" in result.stderr


def test_session_id_is_made_filename_safe(stage):
    assert dispatch(stage, session='../a b"c').returncode == 0
    assert counter(stage, ".._a_b_c")["run_id"] == ".._a_b_c"


def test_env_cannot_choose_run_or_ceiling(stage):
    env = {"CLAUDE_HOOK_RUN_ID": "other", "CLAUDE_HOOK_COMMAND": "triage-queue"}
    assert dispatch(stage, env=env).returncode == 0
    assert (counter(stage)["command"], counter(stage)["ceiling"]) == ("unknown", 8)


def test_unwritable_progress_dir_fails_open(stage):
    (stage.root / "hearth").mkdir()
    (stage.root / "hearth" / "progress").write_text("a file, not a directory", encoding="utf-8")
    result = dispatch(stage)
    assert (result.returncode, result.stdout) == (0, b""), result.stderr


def test_malformed_stdin_fails_open(stage):
    result = stage.run_raw("{not json")
    assert (result.returncode, result.stdout) == (0, b""), result.stderr
    assert not (stage.root / "hearth").exists()
