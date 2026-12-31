"""JSON handling shared by contract files, proposed calls and diagnostics."""

import json
import math


def encode(value: object) -> str:
    try:
        return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    except RecursionError:
        raise InputError("", "JSON nesting too deep") from None


def pointer(parent: str, token: str | int) -> str:
    escaped = str(token).replace("~", "~0").replace("/", "~1")
    return f"{parent}/{escaped}"


class InputError(ValueError):
    def __init__(self, path: str, reason: str) -> None:
        self.path = path
        self.reason = reason
        super().__init__(f"{encode(path)} - {reason}")


class _Pairs(list[tuple[str, object]]):
    """Keep object members until their full pointer is known."""


class _IntegerToken(str):
    """Defer integer conversion so digit-limit errors have an exact path."""


def _copy(value: object, path: str, parents: set[int]) -> object:
    if isinstance(value, float) and not math.isfinite(value):
        raise InputError(path, "expected a finite number")
    try:
        if isinstance(value, _IntegerToken):
            return int(value)
        if isinstance(value, int):
            # In-process integers must also fit in JSON output.
            str(value)
    except ValueError:
        raise InputError(path, "integer exceeds the runtime digit limit") from None
    if value is None or isinstance(value, (str, int, float)):
        return value
    if not isinstance(value, (dict, list)):
        raise InputError(path, "expected a JSON value")
    if id(value) in parents:
        raise InputError(path, "circular reference")
    parents.add(id(value))
    try:
        if isinstance(value, (dict, _Pairs)):
            result: dict[str, object] = {}
            for key, child in value.items() if isinstance(value, dict) else value:
                if not isinstance(key, str):
                    raise InputError(path, "object keys must be strings")
                location = pointer(path, key)
                if key in result:
                    raise InputError(location, "duplicate object key")
                result[key] = _copy(child, location, parents)
            return result
        return [_copy(v, pointer(path, i), parents) for i, v in enumerate(value)]
    finally:
        parents.remove(id(value))


def json_copy(value: object) -> object:
    """Enforce the same JSON data model on decoded and in-process inputs."""
    try:
        return _copy(value, "", set())
    except RecursionError:
        raise InputError("", "JSON nesting too deep") from None


def loads_json(text: str | bytes) -> object:
    """Decode UTF-8 JSON without losing duplicate keys or accepting infinities."""
    try:
        if isinstance(text, bytes):
            text = text.decode("utf-8")
        value = json.loads(text, object_pairs_hook=_Pairs, parse_int=_IntegerToken)
    except UnicodeDecodeError:
        raise InputError("", "expected UTF-8") from None
    except json.JSONDecodeError as exc:
        raise InputError(
            "", f"invalid JSON at line {exc.lineno}, column {exc.colno}"
        ) from None
    except RecursionError:
        raise InputError("", "JSON nesting too deep") from None
    return json_copy(value)


def equality_key(value: object) -> tuple[object, ...]:
    """Flatten JSON for enum equality without recursive container comparisons."""
    parts: list[object] = []
    pending = [value]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            parts.append((dict, len(node)))
            for key in sorted(node, reverse=True):
                pending.extend((node[key], key))
        elif isinstance(node, list):
            parts.append((list, len(node)))
            pending.extend(reversed(node))
        elif isinstance(node, bool):
            parts.append((bool, node))
        else:
            parts.append(node)
    return tuple(parts)
