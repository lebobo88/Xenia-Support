"""JSON core shared by hook_io.ps1 and hook_io.sh, so both flavours parse alike.

parse : hook stdin -> NUL-terminated UTF-8 fields, in this order:
        tool_name, session_id, hook_event_name, identity, tool_input, ticket_id
merge : "<tool_input json>NUL<token json>" -> deep copy of tool_input with only
        capability_token replaced.
Any failure exits non-zero with nothing on stdout; callers block.
"""
import json
import sys

PLUGIN_PREFIX = "xenia:"


def _reject_constant(_value):
    raise ValueError("non-standard JSON constant")


def _load_object(raw):
    obj = json.loads(raw.decode("utf-8-sig"), parse_constant=_reject_constant)
    if not isinstance(obj, dict):
        raise ValueError("not a JSON object")
    return obj


def _text(value):
    return value if isinstance(value, str) else ""


def _identity(value):
    """agent_type, trimmed and lowercased, minus exactly one 'xenia:' prefix.

    Any other prefix stays in place, so the exact allow-list match rejects it.
    """
    name = _text(value).strip().lower()
    return name[len(PLUGIN_PREFIX):] if name.startswith(PLUGIN_PREFIX) else name


def parse(raw):
    event = _load_object(raw)
    tool_input = event.get("tool_input", {})
    if not isinstance(tool_input, dict):
        raise ValueError("tool_input is not an object")
    fields = [
        _text(event.get("tool_name")),
        _text(event.get("session_id")),
        _text(event.get("hook_event_name")),
        _identity(event.get("agent_type")),
        json.dumps(tool_input, ensure_ascii=False, allow_nan=False, separators=(",", ":")),
        _text(tool_input.get("ticket_id")).strip(),
    ]
    if not fields[0] or any("\0" in f for f in fields):
        raise ValueError("unusable field")
    return "".join(f + "\0" for f in fields).encode("utf-8")


def merge(raw):
    input_raw, token_raw = raw.split(b"\0", 1)
    updated = _load_object(input_raw)
    updated["capability_token"] = _load_object(token_raw)
    return json.dumps(updated, allow_nan=False, separators=(",", ":")).encode("ascii")


if __name__ == "__main__":
    try:
        out = {"parse": parse, "merge": merge}[sys.argv[1]](sys.stdin.buffer.read())
    except Exception:  # fail closed; never echo payload content
        sys.exit(1)
    sys.stdout.buffer.write(out)
