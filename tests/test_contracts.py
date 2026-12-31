import json
import unittest
from pathlib import Path

from tool_arg_coach import (
    ContractError,
    Schema,
    from_function_definitions,
    from_mcp_tools,
    load_contracts,
    loads_contracts,
    validate,
    validate_contracts,
)

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class ContractTests(unittest.TestCase):
    def assert_bad(self, value: object, path: str) -> None:
        with self.assertRaises(ContractError) as failure:
            validate_contracts(value)
        self.assertEqual(failure.exception.path, path)
        self.assertIn(json.dumps(path), str(failure.exception))

    def test_file_text_and_dictionary_agree(self) -> None:
        source = EXAMPLES / "tools.json"
        tools = load_contracts(source)
        self.assertEqual(tools, load_contracts(str(source)))
        self.assertEqual(tools, loads_contracts(source.read_text(encoding="utf-8")))
        self.assertEqual(tools, load_contracts(tools))
        self.assertEqual(set(tools), {"search", "read"})
        self.assertEqual(loads_contracts("{}"), {})

    def test_annotations_are_preserved_without_filling_defaults(self) -> None:
        field = {
            "type": "string",
            "title": "Name",
            "description": "A label.",
            "default": {"pattern": ["annotation", None]},
        }
        original: Schema = {
            "type": "object",
            "properties": {"label": field},
            "required": ["label"],
        }
        tools = validate_contracts({"tag": original})
        self.assertEqual(tools["tag"], original)
        field["title"] = "Changed"
        self.assertEqual(tools["tag"]["properties"]["label"]["title"], "Name")
        self.assertFalse(validate(tools["tag"], {})["valid"])

    def test_map_and_object_roots(self) -> None:
        cases: list[tuple[object, str]] = [
            ([], ""),
            (None, ""),
            ({"": {}}, "/"),
            ({"   ": {}}, "/   "),
            ({1: {"type": "object"}}, ""),
            ({"a": True}, "/a"),
            ({"a": {}}, "/a/type"),
            ({"a": {"type": "array"}}, "/a/type"),
            ({"a": {"type": ["object"]}}, "/a/type"),
            ({"a": {"type": "object", "properties": []}}, "/a/properties"),
            ({"a": {"type": "object", "items": {}}}, "/a/items"),
        ]
        for value, path in cases:
            with self.subTest(path=path, value=value):
                self.assert_bad(value, path)

    def test_bad_nested_keywords_and_values_have_exact_paths(self) -> None:
        cases: list[tuple[object, str]] = [
            (False, ""),
            ({"type": "float"}, "/type"),
            ({"type": None}, "/type"),
            ({"type": ["null", "string"]}, "/type"),
            ({"$ref": "#"}, "/$ref"),
            ({"anyOf": []}, "/anyOf"),
            ({"oneOf": []}, "/oneOf"),
            ({"format": "date"}, "/format"),
            ({"pattern": "x"}, "/pattern"),
            ({"multipleOf": 1}, "/multipleOf"),
            ({"uniqueItems": True}, "/uniqueItems"),
            ({"additionalProperties": {}}, "/additionalProperties"),
            ({"additionalProperties": 1}, "/additionalProperties"),
            ({"properties": {"a/b": 0}}, "/properties/a~1b"),
            ({"type": "array", "items": []}, "/items"),
            ({"type": "null", "minimum": 1}, "/minimum"),
            ({"type": "integer", "maxLength": 10}, "/maxLength"),
            ({"title": False}, "/title"),
            ({"description": None}, "/description"),
            ({"default": object()}, "/default"),
            ({"required": "field"}, "/required"),
            ({"required": [1]}, "/required/0"),
            ({"required": ["x", "x"]}, "/required/1"),
            ({"additionalProperties": False, "required": ["x"]}, "/required/0"),
            ({"enum": []}, "/enum"),
            ({"enum": "string"}, "/enum"),
            ({"enum": [1, 1.0]}, "/enum/1"),
            ({"enum": [{"a": 1, "b": []}, {"b": [], "a": 1}]}, "/enum/1"),
            ({"minimum": True}, "/minimum"),
            ({"maximum": "2"}, "/maximum"),
            ({"minLength": -1}, "/minLength"),
            ({"maxLength": 2.5}, "/maxLength"),
            ({"minItems": False}, "/minItems"),
            ({"maxItems": -2}, "/maxItems"),
            ({"minimum": 5, "maximum": 4}, "/maximum"),
            ({"minItems": 3, "maxItems": 1}, "/maxItems"),
            ({"minLength": 4, "maxLength": 0}, "/maxLength"),
        ]
        for bad, suffix in cases:
            with self.subTest(schema=bad):
                root = {
                    "type": "object",
                    "properties": {"x~/": {"type": "array", "items": bad}},
                }
                self.assert_bad(
                    {"do/~": root}, f"/do~1~0/properties/x~0~1/items{suffix}"
                )

    def test_duplicate_keys_at_any_depth(self) -> None:
        for source, path in (
            ('{"a":{},"a":{}}', "/a"),
            ('{"a":{"type":"object","type":"object"}}', "/a/type"),
            ('{"a":{"default":[{"~/":1,"~/":2}]}}', "/a/default/0/~0~1"),
            (r'{"a":{"type":"object","\u0074ype":"object"}}', "/a/type"),
        ):
            with self.subTest(path=path), self.assertRaises(ContractError) as failure:
                loads_contracts(source)
            self.assertEqual(failure.exception.path, path)
            self.assertIn("duplicate", str(failure.exception))

    def test_non_finite_and_malformed_json(self) -> None:
        for number in ("NaN", "Infinity", "-Infinity", "1e999", "-1e999"):
            with self.subTest(number=number), self.assertRaises(ContractError) as err:
                loads_contracts('{"a":{"type":"object","default":[' + number + "]}}")
            self.assertEqual(err.exception.path, "/a/default/0")
        for invalid in (b"\xff", "{", "{} {}", ""):
            with self.subTest(invalid=invalid), self.assertRaises(ContractError):
                loads_contracts(invalid)
        for number_value in (float("nan"), float("inf"), float("-inf")):
            self.assert_bad(
                {"a": {"type": "object", "enum": [{"x": number_value}]}},
                "/a/enum/0/x",
            )

    def test_single_schema_validation_is_also_strict(self) -> None:
        with self.assertRaises(ContractError) as error:
            validate({"type": "object", "patternProperties": {}}, {})
        self.assertEqual(error.exception.path, "/patternProperties")

    def test_integer_output_limit_checked_at_load_time(self) -> None:
        large = 10**5000
        schema = {"type": "object", "properties": {"x": {"minimum": large}}}
        raw = '{"a":{"type":"object","properties":{"x":{"minimum":1' + "0" * 5000
        raw += "}}}}"
        try:
            str(large)
        except ValueError:
            path = "/a/properties/x/minimum"
            self.assert_bad({"a": schema}, path)
            with self.assertRaises(ContractError) as failure:
                loads_contracts(raw)
            self.assertEqual(failure.exception.path, path)
        else:
            self.assertEqual(loads_contracts(raw), {"a": schema})


class AdapterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.parameters = load_contracts(EXAMPLES / "tools.json")["search"]

    def test_direct_and_wrapped_functions(self) -> None:
        direct = {"name": "search", "parameters": self.parameters, "strict": True}
        wrapped = {"type": "function", "function": direct}
        for item in (direct, wrapped, {"type": "function", **direct}):
            with self.subTest(item=item):
                self.assertEqual(
                    from_function_definitions(item), {"search": self.parameters}
                )
        tools = from_function_definitions(
            [wrapped, {"name": "ping", "parameters": {"type": "object"}}]
        )
        self.assertEqual(set(tools), {"search", "ping"})
        self.assertFalse(validate(tools["search"], {"query": 1})["valid"])

    def test_mcp_input_schema(self) -> None:
        item = {"name": "search", "description": "Find", "inputSchema": self.parameters}
        self.assertEqual(from_mcp_tools(item), {"search": self.parameters})
        self.assertEqual(from_mcp_tools([item]), from_mcp_tools(item))

    def test_adapter_errors_use_definition_paths(self) -> None:
        valid = {"name": "search", "parameters": self.parameters}
        wrapped = {"type": "function", "function": valid}
        for bad, path in (
            ({"type": "other"}, "/type"),
            ({"function": []}, "/function"),
            ({"name": "find"}, "/parameters"),
            ([{"name": ""}], "/0/name"),
            ([wrapped, wrapped], "/1/function/name"),
            (
                [{"function": {"name": "x", "parameters": {"type": "array"}}}],
                "/0/function/parameters/type",
            ),
        ):
            with self.subTest(bad=bad), self.assertRaises(ContractError) as error:
                from_function_definitions(bad)
            self.assertEqual(error.exception.path, path)

        item = {"name": "read", "inputSchema": self.parameters}
        with self.assertRaises(ContractError) as duplicate:
            from_mcp_tools([item, item])
        self.assertEqual(duplicate.exception.path, "/1/name")
        with self.assertRaises(ContractError) as invalid:
            from_mcp_tools([{"name": "read", "inputSchema": {"pattern": "x"}}])
        self.assertEqual(invalid.exception.path, "/0/inputSchema/pattern")
