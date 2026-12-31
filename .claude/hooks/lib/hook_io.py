"""JSON core shared by hook_io.ps1 and hook_io.sh, so both flavours decide alike.

parse   : hook stdin -> NUL-terminated UTF-8 fields, in this order:
          tool_name, session_id, hook_event_name, identity, tool_input, ticket_id,
          monetary ("1" or "0")
text    : tool_input json -> NUL-terminated target path and body.
merge   : "<tool_input json>NUL<token json>" -> deep copy of tool_input with only
          capability_token replaced.
approve : argv[2] = approvals directory, stdin = tool_input json. Exit 0 only
          when every requested monetary action has a matching approval.
Any failure exits non-zero with nothing on stdout; callers block.
"""
import json
import os
import re
import sys
from datetime import datetime, timezone

PLUGIN_PREFIX = "xenia:"

# (approval `action` value, words that request it). Python re on str does not
# depend on the current culture or locale.
MONETARY_ACTIONS = tuple(
    (action, re.compile(r"\b(?:%s)\b" % words, re.IGNORECASE))
    for action, words in (
        ("refund", "refund"),
        ("credit", "credit"),
        ("chargeback", "chargeback"),
        ("plan-change", "plan[_ -]?change"),
        ("upgrade", "upgrade"),
        ("downgrade", "downgrade"),
        ("cancellation", "cancel(?:lation)?"),
        ("terminate", "terminate"),
        ("deletion", "delete|deletion"),
        ("purge", "purge"),
        ("entitlement", "entitlement"),
        ("compensation", "comp(?:ensate|ensation)"),
    ))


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
    """agent_type as sent, minus exactly one 'xenia:' prefix.

    No trimming or case-folding. Anything else stays in place, so the exact
    allow-list match rejects it.
    """
    name = _text(value)
    return name[len(PLUGIN_PREFIX):] if name.startswith(PLUGIN_PREFIX) else name


def _strings(value):
    """Every decoded string in value: nested values, and object keys."""
    stack = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            yield item
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)


def _requested_actions(tool_input):
    texts = list(_strings(tool_input))
    return {action for action, pattern in MONETARY_ACTIONS
            if any(pattern.search(text) for text in texts)}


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
        "1" if _requested_actions(tool_input) else "0",
    ]
    if not fields[0] or any("\0" in f for f in fields):
        raise ValueError("unusable field")
    return "".join(f + "\0" for f in fields).encode("utf-8")


def text(raw):
    """tool_input json -> NUL-terminated target path and body.

    The path is file_path, else path; the body is content, else body, else
    new_string. An absent key yields "". An empty tool_input, a value that is
    not a string, or an embedded NUL fails.
    """
    tool_input = _load_object(raw)
    if not tool_input:
        raise ValueError("empty tool_input")
    fields = []
    for keys in (("file_path", "path"), ("content", "body", "new_string")):
        value = next((tool_input[k] for k in keys if k in tool_input), "")
        if not isinstance(value, str) or "\0" in value:
            raise ValueError("unreadable field")
        fields.append(value)
    return "".join(f + "\0" for f in fields).encode("utf-8")


def merge(raw):
    input_raw, token_raw = raw.split(b"\0", 1)
    updated = _load_object(input_raw)
    updated["capability_token"] = _load_object(token_raw)
    return json.dumps(updated, allow_nan=False, separators=(",", ":")).encode("ascii")


def _unique_keys(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


# One flat `key: value` line. The key is bare or quoted; a quoted key or value
# holds no quote or backslash, so no YAML escape needs decoding.
_YAML_LINE = re.compile(
    r"""(?:"([A-Za-z_][\w-]*)"|'([A-Za-z_][\w-]*)'|([A-Za-z_][\w-]*)):"""
    r"""(?:[ \t]+(?:"([^"\\]*)"|'([^'\\]*)'|([^ \t].*?))??)??"""
    r"""(?:[ \t]+#.*|[ \t]*)""")
# A plain value may not open a collection, anchor, tag or block scalar, nor
# hold a nested mapping.
_YAML_UNSUPPORTED_PLAIN = re.compile(r"""^(?:[\[\]{}&*!|>'"%@`,]|[-?:](?:[ \t]|$))|:(?:[ \t]|$)""")


# Characters YAML 1.2 forbids in a stream: C0 controls but TAB/LF/CR, DEL, C1
# controls (NEL too: nothing here needs it), surrogates, U+FFFE/U+FFFF, and a
# BOM after the start (the utf-8-sig codec has already removed a leading one).
_FORBIDDEN_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff\ufeff\ufffe\uffff]")


def _reject_forbidden(text):
    if _FORBIDDEN_CHARS.search(text):
        raise ValueError("forbidden character")


def _flat_yaml(text):
    """Flat `key: value` lines, comments and blank lines. Anything else, or a
    repeated key in any quoting, rejects the whole file.
    """
    pairs = []
    for line in text.split("\n"):
        if not line.strip(" \t") or line.lstrip(" \t").startswith("#"):
            continue
        match = _YAML_LINE.fullmatch(line)
        if not match:
            raise ValueError("unsupported YAML line")
        double, single, bare, in_double, in_single, plain = match.groups()
        if plain and plain.startswith("#"):
            plain = ""
        if plain and _YAML_UNSUPPORTED_PLAIN.search(plain):
            raise ValueError("unsupported YAML value")
        pairs.append((double or single or bare, in_double or in_single or plain or ""))
    return _unique_keys(pairs)


def _unexpired(approval):
    if "expires_at" not in approval:
        return True
    try:
        expires = datetime.fromisoformat(approval["expires_at"].replace("Z", "+00:00"))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires > datetime.now(timezone.utc)
    except (AttributeError, TypeError, ValueError):
        return False


def _approved_action(path, ticket_id):
    """The action a readable, approved, unexpired artifact grants, else None."""
    try:
        with open(path, encoding="utf-8-sig") as handle:
            text = handle.read()
        _reject_forbidden(text)  # before parsing: keys, values, comments
        if path.endswith(".json"):
            approval = json.loads(text, object_pairs_hook=_unique_keys)
            for decoded in _strings(approval):  # escapes decode after the raw check
                _reject_forbidden(decoded)
        else:
            approval = _flat_yaml(text)
        if (approval.get("status") == "approved"
                and approval.get("ticket_id") == ticket_id
                and isinstance(approval.get("action"), str)
                and _unexpired(approval)):
            return approval["action"]
    except Exception:  # an unusable artifact approves nothing
        pass
    return None


def approve(raw, approvals_dir):
    """Exact, case-sensitive ticket_id and action; no fallback action.

    Discovery is APPROVAL-*.yaml and APPROVAL-*.json at the top level only.
    """
    tool_input = _load_object(raw)
    ticket_id = tool_input.get("ticket_id")
    wanted = _requested_actions(tool_input)
    if not wanted or not isinstance(ticket_id, str) or not ticket_id:
        raise ValueError("nothing that can be approved")
    with os.scandir(approvals_dir) as entries:
        paths = [e.path for e in entries
                 if e.name.startswith("APPROVAL-")
                 and e.name.endswith((".yaml", ".json")) and e.is_file()]
    if not wanted <= {_approved_action(path, ticket_id) for path in paths}:
        raise ValueError("no matching approval")
    return b""


if __name__ == "__main__":
    try:
        command = {"parse": parse, "text": text, "merge": merge, "approve": approve}[sys.argv[1]]
        out = command(sys.stdin.buffer.read(), *sys.argv[2:])
    except Exception:  # fail closed; never echo payload content
        sys.exit(1)
    sys.stdout.buffer.write(out)
