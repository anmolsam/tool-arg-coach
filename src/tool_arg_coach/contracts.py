"""Load a strictly checked subset of JSON Schema for named tools."""

from os import PathLike
from pathlib import Path
from typing import Any

from ._json import InputError, equality_key, json_copy, loads_json, pointer

Schema = dict[str, Any]
Contracts = dict[str, Schema]


class ContractError(InputError):
    """A contract is invalid at the JSON Pointer in `path`."""


_COMMON = {"type", "enum", "title", "description", "default"}
_KEYWORDS = {
    "object": {"properties", "required", "additionalProperties"},
    "array": {"items", "minItems", "maxItems"},
    "string": {"minLength", "maxLength"},
    "integer": {"minimum", "maximum"},
    "number": {"minimum", "maximum"},
    "boolean": set(),
    "null": set(),
}
_SUPPORTED = _COMMON.union(*_KEYWORDS.values())
_BOUNDS = (
    ("minimum", "maximum"),
    ("minLength", "maxLength"),
    ("minItems", "maxItems"),
)


def _object(value: object, path: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ContractError(path, "expected an object")
    return value


def _name(value: object, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ContractError(path, "expected a non-empty tool name")
    return value


def _check_bounds(schema: Schema, path: str) -> None:
    for lower, upper in _BOUNDS:
        for keyword in (lower, upper):
            if keyword not in schema:
                continue
            bound = schema[keyword]
            if lower == "minimum":
                if isinstance(bound, bool) or not isinstance(bound, (int, float)):
                    raise ContractError(pointer(path, keyword), "expected a number")
            elif type(bound) is not int or bound < 0:
                raise ContractError(
                    pointer(path, keyword), "expected a non-negative integer"
                )
        if lower in schema and upper in schema and schema[lower] > schema[upper]:
            raise ContractError(pointer(path, upper), f"must be at least {lower}")


def _check_properties(schema: Schema, path: str) -> None:
    properties_path = pointer(path, "properties")
    properties = _object(schema.get("properties", {}), properties_path)
    for field, subschema in properties.items():
        _schema(subschema, pointer(properties_path, field))

    allow_extra = schema.get("additionalProperties", True)
    if not isinstance(allow_extra, bool):
        raise ContractError(pointer(path, "additionalProperties"), "expected a boolean")
    required = schema.get("required", [])
    required_path = pointer(path, "required")
    if not isinstance(required, list):
        raise ContractError(required_path, "expected an array of property names")
    seen: set[str] = set()
    for index, name in enumerate(required):
        location = pointer(required_path, index)
        if not isinstance(name, str):
            raise ContractError(location, "expected a string")
        if name in seen:
            raise ContractError(location, "duplicate required property")
        if not allow_extra and name not in properties:
            raise ContractError(location, "required property is forbidden by schema")
        seen.add(name)


def _schema(value: object, path: str, *, root: bool = False) -> Schema:
    schema = _object(value, path)
    for keyword in schema:
        if keyword not in _SUPPORTED:
            raise ContractError(pointer(path, keyword), "unsupported schema keyword")

    kind = schema.get("type")
    if root and kind != "object":
        raise ContractError(pointer(path, "type"), "tool root must have type object")
    if "type" in schema:
        if not isinstance(kind, str) or kind not in _KEYWORDS:
            raise ContractError(pointer(path, "type"), "unsupported schema type")
        for keyword in schema:
            if keyword not in _COMMON and keyword not in _KEYWORDS[kind]:
                raise ContractError(pointer(path, keyword), f"cannot apply to {kind}")

    for key in ("title", "description"):
        if key in schema and not isinstance(schema[key], str):
            raise ContractError(pointer(path, key), "expected a string")
    if "enum" in schema:
        options = schema["enum"]
        enum_path = pointer(path, "enum")
        if not isinstance(options, list) or not options:
            raise ContractError(enum_path, "expected a non-empty array")
        seen = set()
        for index, option in enumerate(options):
            key_value = equality_key(option)
            if key_value in seen:
                raise ContractError(pointer(enum_path, index), "duplicate enum choice")
            seen.add(key_value)

    _check_bounds(schema, path)
    _check_properties(schema, path)
    if "items" in schema:
        _schema(schema["items"], pointer(path, "items"))
    return schema


def _root_schema(value: object, path: str) -> Schema:
    try:
        return _schema(value, path, root=True)
    except RecursionError:
        raise ContractError(path, "schema nesting too deep") from None


def _copy_contract_input(value: object) -> object:
    try:
        return json_copy(value)
    except InputError as exc:
        raise ContractError(exc.path, exc.reason) from None


def _contract_map(value: object) -> Contracts:
    result: Contracts = {}
    for name, schema in _object(value, "").items():
        path = pointer("", name)
        _name(name, path)
        result[name] = _root_schema(schema, path)
    return result


def validate_contracts(contracts: object) -> Contracts:
    """Return a checked, independent copy of an in-memory contract map."""
    return _contract_map(_copy_contract_input(contracts))


def normalize_contract(contract: object) -> Schema:
    """Check a single root schema with paths relative to that schema."""
    return _root_schema(_copy_contract_input(contract), "")


def loads_contracts(text: str | bytes) -> Contracts:
    """Load strict JSON text, preserving duplicate keys until they are checked."""
    try:
        value = loads_json(text)
    except InputError as exc:
        raise ContractError(exc.path, exc.reason) from None
    return _contract_map(value)


def load_contracts(source: str | PathLike[str] | Contracts) -> Contracts:
    """Load a UTF-8 contract file or validate an in-memory dictionary."""
    if isinstance(source, (str, PathLike)):
        return loads_contracts(Path(source).read_bytes())
    return validate_contracts(source)


def _extract(definitions: object, schema_key: str) -> Contracts:
    data = _copy_contract_input(definitions)
    entries = enumerate(data) if isinstance(data, list) else [(None, data)]
    result: Contracts = {}
    for index, entry in entries:
        path = "" if index is None else pointer("", index)
        definition = _object(entry, path)
        if schema_key == "parameters":
            if definition.get("type", "function") != "function":
                raise ContractError(pointer(path, "type"), "expected a function")
            if "function" in definition:
                path = pointer(path, "function")
                definition = _object(definition["function"], path)
        name_path = pointer(path, "name")
        name = _name(definition.get("name"), name_path)
        if name in result:
            raise ContractError(name_path, "duplicate tool name")
        result[name] = _root_schema(
            definition.get(schema_key), pointer(path, schema_key)
        )
    return result


def from_function_definitions(definitions: object) -> Contracts:
    """Extract named parameters from direct or wrapped function definitions."""
    return _extract(definitions, "parameters")


def from_mcp_tools(definitions: object) -> Contracts:
    """Extract inputSchema from one MCP tool definition or an array of them."""
    return _extract(definitions, "inputSchema")
