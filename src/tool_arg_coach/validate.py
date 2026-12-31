"""Stateless validation and the JSON result shared by the library and CLI."""

from collections.abc import Iterable, Iterator
from operator import gt, lt
from typing import Literal, TypedDict

from . import hints
from ._json import InputError, encode, equality_key, json_copy, pointer
from .contracts import Schema, normalize_contract


class Issue(TypedDict):
    code: str
    path: str
    expected: object
    actual_type: str
    hint: str


class Result(TypedDict):
    tool: str | None
    chain_id: str | None
    valid: bool
    action: Literal["dispatch", "repair", "clarify"]
    consecutive_failures: int
    issues: list[Issue]
    feedback: str


def _kind(value: object) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "integer" if value.is_integer() else "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    return "object"


def _fields(schema: Schema, value: dict[str, object], path: str) -> Iterator[Issue]:
    properties: dict[str, Schema] = schema.get("properties", {})
    for name in schema.get("required", []):
        if name not in value:
            field = properties.get(name, {})
            yield Issue(
                code="missing_required",
                path=pointer(path, name),
                expected=field.get("type", "any"),
                actual_type="missing",
                hint=hints.missing(field),
            )

    for name, child in value.items():
        location = pointer(path, name)
        if name in properties:
            yield from _walk(properties[name], child, location)
        elif not schema.get("additionalProperties", True):
            yield Issue(
                code="unexpected_field",
                path=location,
                expected={"additionalProperties": False},
                actual_type=_kind(child),
                hint=hints.unexpected(name, (k for k in properties if k not in value)),
            )


def _walk(schema: Schema, value: object, path: str) -> Iterator[Issue]:
    actual = _kind(value)
    expected = schema.get("type")
    if expected and expected != actual and (expected, actual) != ("number", "integer"):
        yield Issue(
            code="type_mismatch",
            path=path,
            expected=expected,
            actual_type=actual,
            hint=f"Expected {expected}, got {actual}.",
        )
        return

    if "enum" in schema:
        choices = schema["enum"]
        key = equality_key(value)
        if all(key != equality_key(choice) for choice in choices):
            yield Issue(
                code="invalid_enum",
                path=path,
                expected=json_copy(choices),
                actual_type=actual,
                hint=f"Choose one of {encode(choices)}.",
            )

    measure: int | float
    if isinstance(value, dict):
        yield from _fields(schema, value, path)
        return
    if isinstance(value, list):
        if "items" in schema:
            for index, child in enumerate(value):
                yield from _walk(schema["items"], child, pointer(path, index))
        measure, lower, upper = len(value), "minItems", "maxItems"
    elif isinstance(value, str):
        measure, lower, upper = len(value), "minLength", "maxLength"
    elif isinstance(value, (int, float)) and not isinstance(value, bool):
        measure, lower, upper = value, "minimum", "maximum"
    else:
        return

    for keyword, violates in ((lower, lt), (upper, gt)):
        if keyword in schema and violates(measure, schema[keyword]):
            limit = schema[keyword]
            yield Issue(
                code=keyword,
                path=path,
                expected=limit,
                actual_type=actual,
                hint=hints.bound(keyword, limit),
            )


def collect(
    schema: Schema | None, arguments: object, tools: Iterable[str] = ()
) -> list[Issue]:
    value = json_copy(arguments)
    if schema is None:
        available = sorted(tools)
        return [
            Issue(
                code="unknown_tool",
                path="",
                expected=available,
                actual_type="string",
                hint=f"Unknown tool. Available tools {encode(available)}.",
            )
        ]
    try:
        return sorted(_walk(schema, value, ""), key=lambda i: (i["path"], i["code"]))
    except RecursionError:
        raise InputError("", "validation nesting too deep") from None


def result(
    issues: list[Issue],
    tool: str | None = None,
    chain_id: str | None = None,
    failures: int = 1,
    clarify: bool = False,
) -> Result:
    feedback = " ".join(
        f"{encode(i['path'])} - {i['hint']}" if i["path"] else i["hint"] for i in issues
    )
    if clarify:
        feedback = (
            f"Clarification needed. {feedback} "
            "Obtain missing information or consult the contract before retrying."
        )
    return Result(
        tool=tool,
        chain_id=chain_id,
        valid=not issues,
        action="clarify" if clarify else "repair" if issues else "dispatch",
        consecutive_failures=failures if issues else 0,
        issues=issues,
        feedback=feedback,
    )


def validate(contract: Schema, arguments: object) -> Result:
    """Validate against one schema without storing any retry state."""
    return result(collect(normalize_contract(contract), arguments))
